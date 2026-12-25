import finance
import os, sqlite3, secrets, hmac
import planning
import accounts as account_store
import hashlib
from datetime import date, timedelta
from flask import Flask, request, render_template, redirect, flash, abort, session
from imports import read, keyed, day, cents

app = Flask(__name__)
APP_VERSION = "0.5.4"
APP_REVISION = os.getenv("APP_REVISION", "local")
BUILD_ID = APP_REVISION[:12] if APP_REVISION != "local" else "local"

@app.context_processor
def release_context():
    return dict(app_version=APP_VERSION, app_revision=BUILD_ID,
                asset_version=f"{APP_VERSION}-{BUILD_ID}")

@app.get("/version")
def version():
    # Deployment diagnostic only; never expose configuration or household data.
    return {"version": APP_VERSION, "revision": APP_REVISION}

password = os.environ["APP_PASSWORD"]
if len(password) < 8:
    raise RuntimeError("APP_PASSWORD braucht mindestens 8 Zeichen")
app.config.update(
    SECRET_KEY=secrets.token_hex(32),
    MAX_CONTENT_LENGTH=24 * 1024**2,
    SESSION_COOKIE_SAMESITE="Strict",
)
path = os.getenv("DB_PATH", "/data/retirement.db")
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
    "Sonstige Ausgaben",
    "Sonstige Gutschrift",
]
with sqlite3.connect(path) as db:
    db.executescript("""
    create table if not exists tx(ac,uid,d,v integer,t,card,kind,primary key(ac,uid));
    create table if not exists batch(ac,fmt,a,b,n integer,stamp default current_timestamp);
    create table if not exists vi(p,d,v integer,g integer,perf,primary key(p,d));
    create table if not exists mapping(ac primary key,iban unique);
    """)

    account_store.init(db)

planning.register(app, path)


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


def upload(db, f, choice='', label=''):
    data = f.read()
    bank, fmt, rows, periods, identity = read(data)
    ac=account_store.resolve(db,bank,identity,rows,choice,label)
    digest=hashlib.sha256(data).hexdigest()
    # Coverage may be corrected even when the file itself was imported before.
    manual_period=False
    if not periods and (request.form.get("start") or request.form.get("end")):
        manual_period=True
        if not request.form.get("start") or not request.form.get("end"):
            raise ValueError("Exportzeitraum vollständig angeben.")
        periods=[(day(request.form["start"]),day(request.form["end"]))]
    for a,b in periods:
        if a>b or (manual_period and any(not a<=r[0]<=b for r in rows)):
            raise ValueError("Zeitraum passt nicht zu den Buchungen.")
    if len(rows)>=1000 and bank in ("UBS","ZKB"):
        raise ValueError("Bitte Export aufteilen, mögliche Kürzung.")
    before={x["d"][:7] for x in finance.rows_for_actual(db)}
    n=0
    for uid,d,v,t,c in keyed(rows):
        kind,reason=finance.auto_kind(bank,t,v)
        rule=db.execute("select kind from rules where merchant=? and sign=?",
                        (finance.merchant(t),int(v>0))).fetchone()
        if rule: kind,reason=rule[0],""
        old=db.execute("select d,v from tx where ac=? and uid=?",(ac,uid)).fetchone()
        if old and tuple(old)!=(d,v): raise ValueError("Widersprüchliche Referenz")
        inserted=db.execute("insert or ignore into tx values(?,?,?,?,?,?,?)",(ac,uid,d,v,t,c,kind)).rowcount
        n+=inserted
        if inserted:
            db.execute("insert into tx_flags values(?,?,?)",(ac,uid,reason))
    db.execute("insert or ignore into import_files values(?,?)",(ac,digest))
    for a,b in periods or [(None,None)]:
        if not db.execute("select 1 from batch where ac=? and fmt=? and a is ? and b is ?",(ac,fmt,a,b)).fetchone():
            db.execute("insert into batch(ac,fmt,a,b,n) values(?,?,?,?,?)",(ac,fmt,a,b,n))
    if bank!="Swisscard" and not planning.capture(db,ac,rows,data,bank):
        flash("Kein eindeutiger Schlusssaldo – bitte manuell ergänzen.")
    finance.reconcile(db)
    finance.freeze_months(db,before)
    return f'{account_store.registry(db)[ac]["label"]} · {fmt} · {n} neu, {len(rows)-n} bereits vorhanden'


finance.register(app, path, types, coverage)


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
                    files=request.files.getlist("files")
                    if not files or not files[0].filename: raise ValueError("Datei auswählen.")
                    choice=r.get("account","")
                    if choice=="new" and len(files)>1:
                        raise ValueError("Neue Konten ohne ID jeweils einzeln importieren.")
                    db.execute("begin immediate")
                    results=[upload(db,f,choice,r.get("label","")) for f in files]
                    flash(" / ".join(results))
                elif action == "reset_imports":
                    if r.get("confirm")!="IMPORT RESET": raise ValueError("Bestätigung fehlt.")
                    from datetime import datetime, timezone
                    backup=path+".before-import-reset-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
                    fd=os.open(backup,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
                    os.close(fd)
                    with sqlite3.connect(backup) as dest: db.backup(dest)
                    account_store.reset_imports(db)
                    flash("Importdaten zurückgesetzt. Sicherung auf dem NAS erstellt.")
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
                {"import": "/imports", "reset_imports":"/imports", "viac": "/viac"}.get(action, "/transactions")
            )
        return redirect("/steering")

@app.get("/export/wealth.pdf")
def wealth_report():
    if not session.get("ok"):
        return redirect("/")
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from flask import Response
    from wealth_pdf import build_pdf
    today = datetime.now(ZoneInfo("Europe/Zurich")).date()
    with sqlite3.connect(path, timeout=10) as db:
        db.execute("begin")
        payload = build_pdf(db, today)
    return Response(payload, mimetype="application/pdf", headers={
        "Content-Disposition": f"attachment; filename=AJ-Pension-Vermoegen-{today.isoformat()}.pdf"
    })
