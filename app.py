import finance
import os, sqlite3, secrets, hmac
import planning
from datetime import date, timedelta
from flask import Flask, request, render_template, redirect, flash, abort, session
from imports import read, keyed, day, cents

app = Flask(__name__)
password = os.environ["APP_PASSWORD"]
if len(password) < 16:
    raise RuntimeError("APP_PASSWORD braucht mindestens 16 Zeichen")
app.config.update(
    SECRET_KEY=secrets.token_hex(32),
    MAX_CONTENT_LENGTH=24 * 1024**2,
    SESSION_COOKIE_SAMESITE="Strict",
)
path = os.getenv("DB_PATH", "/data/retirement.db")
accounts = [
    "UBS Privat A",
    "UBS Privat B",
    "UBS Spar A",
    "UBS Spar B",
    "UBS Spar CA",
    "Raiffeisen Privat B",
    "Raiffeisen Spar",
    "Raiffeisen Kind 1",
    "Raiffeisen Kind 2",
    "ZKB Privat A",
    "ZKB Privat B",
    "ZKB Spar A",
    "ZKB Spar B",
    "Swisscard Haushalt",
]
types = [
    "Offen",
    "Lebensunterhalt",
    "Fixkosten",
    "Steuern",
    "Ferien",
    "Einkommen",
    "Übertrag",
    "Kartenabrechnung",
    "Anlage",
]
with sqlite3.connect(path) as db:
    db.executescript("""
    create table if not exists tx(ac,uid,d,v integer,t,card,kind,primary key(ac,uid));
    create table if not exists batch(ac,fmt,a,b,n integer,stamp default current_timestamp);
    create table if not exists vi(p,d,v integer,g integer,perf,primary key(p,d));
    create table if not exists mapping(ac primary key,iban unique);
    """)

planning.register(app, path, accounts)


@app.template_filter("chf")
def chf(v):
    return f"{v/100:,.2f}".replace(",", "’")


@app.after_request
def headers(r):
    r.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
        }
    )
    return r


@app.get("/health")
def health():
    return "ok"


def coverage(db, ac):
    periods = db.execute(
        "select a,b from batch where ac=? and a is not null order by a", (ac,)
    ).fetchall()
    last = db.execute("select max(d) from tx where ac=?", (ac,)).fetchone()[0]
    fmt = db.execute(
        "select fmt from batch where ac=? order by rowid desc limit 1", (ac,)
    ).fetchone()
    end = None
    gap = False
    for a, b in periods:
        if end and date.fromisoformat(a) > end + timedelta(days=1):
            gap = True
            break
        end = max(end or date.min, date.fromisoformat(b))
    return (
        ac,
        fmt[0] if fmt else "–",
        last or "–",
        end or "–",
        end + timedelta(days=1) if end else "offen",
        gap,
    )


def upload(db, f, ac):
    data = f.read()
    bank, fmt, rows, periods, iban = read(data)
    if bank != ac.split()[0]:
        raise ValueError("Bank und Konto passen nicht zusammen.")
    if iban:
        db.execute("insert or ignore into mapping values(?,?)", (ac, iban))
        if not db.execute(
            "select 1 from mapping where ac=? and iban=?", (ac, iban)
        ).fetchone():
            raise ValueError("IBAN bereits anders zugeordnet.")
    if not periods and (request.form.get("start") or request.form.get("end")):
        periods = [(day(request.form["start"]), day(request.form["end"]))]
        if any(not periods[0][0] <= r[0] <= periods[0][1] for r in rows):
            raise ValueError("Zeitraum passt nicht zu den Buchungen.")
    if len(rows) >= 1000 and bank in ("UBS", "ZKB"):
        raise ValueError("Bitte Export aufteilen, mögliche Kürzung.")
    n = 0
    for uid, d, v, t, c in keyed(rows):
        kind = "Lebensunterhalt" if bank == "Swisscard" else "Offen"
        if bank != "Swisscard" and "SWISSCARD" in t.upper() and v < 0:
            kind = "Kartenabrechnung"
        rule = db.execute(
            "select kind from rules where merchant=? and sign=?",
            (finance.merchant(t), int(v > 0)),
        ).fetchone()
        if rule:
            kind = rule[0]
        old = db.execute(
            "select d,v from tx where ac=? and uid=?", (ac, uid)
        ).fetchone()
        if old and old != (d, v):
            raise ValueError("Widersprüchliche Referenz")
        n += db.execute(
            "insert or ignore into tx values(?,?,?,?,?,?,?)",
            (ac, uid, d, v, t, c, kind),
        ).rowcount
    for a, b in periods or [(None, None)]:
        db.execute(
            "insert into batch(ac,fmt,a,b,n) values(?,?,?,?,?)", (ac, fmt, a, b, n)
        )
    if bank != "Swisscard" and not planning.capture(db, ac, rows, data, bank):
        flash("Kein eindeutiger Schlusssaldo für " + ac + " – bitte manuell ergänzen.")
    return f"{fmt} · {n} neu, {len(rows)-n} bereits vorhanden"


finance.register(app, path, accounts, types, coverage)


@app.route("/", methods=["GET", "POST"])
def home():
    token = session.setdefault("csrf", secrets.token_hex(24))
    if request.method == "POST" and request.form.get("csrf") != token:
        abort(403)
    action = request.form.get("action")
    if action == "logout":
        session.clear()
        return redirect("/")
    if not session.get("ok"):
        if action == "login":
            if hmac.compare_digest(
                request.form.get("password", "").encode(), password.encode()
            ):
                session.clear()
                session["ok"] = True
                session["csrf"] = secrets.token_hex(24)
                return redirect("/steering")
            flash("Passwort prüfen")
        return render_template("page.html", token=token)
    with sqlite3.connect(path, timeout=10) as db:
        if request.method == "POST":
            r = request.form
            try:
                if action == "import":
                    ac = r["account"]
                    if ac not in accounts:
                        abort(400)
                    results = [
                        upload(db, f, ac) for f in request.files.getlist("files")
                    ]
                    flash(" / ".join(results))
                elif action == "viac":
                    if r["partner"] not in ["A", "B"] or cents(r["value"]) < 0:
                        abort(400)
                    db.execute(
                        "insert or replace into vi values(?,?,?,?,?)",
                        (
                            r["partner"],
                            day(r["date"]),
                            cents(r["value"]),
                            cents(r["gain"]),
                            r["perf"][:16],
                        ),
                    )
                    flash("Depotstand gespeichert")
                elif action == "category" and r["kind"] in types:
                    db.execute(
                        "update tx set kind=? where rowid=?", (r["kind"], int(r["id"]))
                    )
                else:
                    abort(400)
            except Exception as exc:
                db.rollback()
                flash(
                    "Keine Änderung übernommen. "
                    + (
                        str(exc)[:120]
                        if type(exc) == ValueError
                        else "Datei, Kontozuordnung und Felder prüfen."
                    )
                )
            return redirect(
                {"import": "/imports", "viac": "/viac"}.get(action, "/transactions")
            )
        return redirect("/steering")
