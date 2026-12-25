"""Local financial controls. Monetary storage and calculations in CHF cents."""

import json, re, sqlite3, secrets
from collections import defaultdict
from datetime import date, timedelta, datetime, timezone
from statistics import median
from flask import request, session, redirect, abort, render_template, flash, Response
from imports import cents, day
from planning import snapshot, project, EXCLUDED

SCHEMA = """
create table if not exists rules(merchant text,sign integer,kind text,primary key(merchant,sign));
create table if not exists entries(id integer primary key,label text,kind text,amount integer,first text,last text,step integer);
create table if not exists overrides(m text,kind text,amount integer,primary key(m,kind));
create table if not exists mortgages(ac text primary key,rate integer,until text,next_rate integer,amort integer);
create table if not exists audit(id integer primary key,stamp text,ip text,route text,method text,status integer,action text);
create index if not exists tx_date on tx(d);
"""
NAV = {
    "steering": "Steering",
    "transactions": "Transaktionen",
    "review": "Review",
    "budget": "Budget",
    "forecast": "Forecast",
    "mortgage": "Hypothek",
    "planung": "Vermögen & Pension",
    "viac": "VIAC",
    "imports": "Import",
    "logs": "Logs",
    "export": "Export",
}
KINDS = ["Lebensunterhalt", "Fixkosten", "Steuern", "Ferien", "Einkommen"]


def ym(s):
    if (
        not re.fullmatch(r"\d{4}-\d{2}", s)
        or not 1900 <= date.fromisoformat(s + "-01").year <= 9900
    ):
        raise ValueError
    return s


def index(m):
    return int(m[:4]) * 12 + int(m[5:7]) - 1


def shift(m, n):
    y, i = divmod(index(m) + n, 12)
    return f"{y:04}-{i+1:02}"


def merchant(t):
    v = re.sub(r"\s+", " ", t.upper()).strip()
    v = re.sub(r"^(ONLINE EINKAUF|EINKAUF|LSV|DAUERAUFTRAG|ZAHLUNG|GUTSCHRIFT) ", "", v)
    return re.split(r"\s+\d{2}\.\d{2}\.\d{4}| · |, KURS:", v)[0].strip() or t


def suggest(t):
    if "SWISSCARD" in t and "EINKAUF" not in t:
        return "Kartenabrechnung"
    if re.search("VORSORGEKONTO|VIAC|AMORTISATION", t):
        return "Anlage"
    if re.search("STEUERAMT|STEUERN", t):
        return "Steuern"
    if re.search("HELSANA|LEASING|VERSICHERUNG|MIETZINS", t):
        return "Fixkosten"
    if re.search("MIGROS|LIDL|ALDI|DENNER|COOP |TANKSTELLE", t):
        return "Lebensunterhalt"
    if re.search("ÜBERTRAG|KONTOÜBERTRAG", t):
        return "Übertrag"
    return "Offen"


def rows(db):
    result = []
    groups = defaultdict(list)
    for x in db.execute("select rowid as id,* from tx order by d desc,rowid desc"):
        x = dict(x)
        x["key"] = merchant(x["t"])
        x["hint"] = suggest(x["t"].upper())
        x["pair"] = None
        if (
            x["kind"] == "Offen"
            and x["v"]
            and not x["ac"].startswith("Swisscard")
            and x["ac"] not in EXCLUDED
        ):
            groups[x["v"]].append(x)
        result.append(x)
    for group in list(groups.values()):
        for x in group:
            match = [
                y
                for y in groups.get(-x["v"], [])
                if y["ac"] != x["ac"]
                and abs((date.fromisoformat(y["d"]) - date.fromisoformat(x["d"])).days)
                <= 3
            ]
            if len(match) == 1:
                x["pair"] = match[0]["id"]
    byid = {x["id"]: x for x in result}
    for x in result:
        other = byid.get(x["pair"])
        if other and other["pair"] == x["id"]:
            x["counter"] = other["ac"] + " · " + other["d"]
        else:
            x["pair"] = None
    return result


def recurring(data):
    groups = defaultdict(list)
    for x in data:
        if x["ac"] in EXCLUDED or x["v"] >= 0 or x["kind"] not in KINDS[:4] + ["Offen"]:
            continue
        groups[x["key"], -x["v"]].append(x)
    found = []
    for (label, v), group in groups.items():
        dates = sorted({date.fromisoformat(x["d"]) for x in group})
        if len(dates) < 3:
            continue
        gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
        for step in [1, 3, 6, 12]:
            if sum(abs(d - 30.44 * step) <= 7 for d in gaps) >= max(2, 0.7 * len(gaps)):
                x = group[0]
                k = x["kind"] if x["kind"] != "Offen" else x["hint"]
                found.append(
                    dict(
                        label=label,
                        amount=v,
                        step=step,
                        last=x["d"],
                        count=len(dates),
                        kind=k if k in KINDS[:4] else "Fixkosten",
                    )
                )
                break
    return found


def schedule(entries, m):
    totals = dict.fromkeys(KINDS, 0)
    for e in entries:
        if (
            e["first"] <= m <= e["last"]
            and (index(m) - index(e["first"])) % e["step"] == 0
        ):
            totals[e["kind"]] += e["amount"]
    return totals


def loans_at(positions, loans, m):
    result = []
    for loan in loans:
        a = loan["ac"]
        if a not in positions:
            continue
        d, v, _ = positions[a]
        if m < d[:7]:
            continue
        debt = max(0, v - (index(m) - index(d)) * loan["amort"])
        rate = loan["rate"] if m <= loan["until"] else loan["next_rate"]
        result.append(
            dict(
                **dict(loan),
                balance=debt,
                interest=round(debt * rate / 120000),
                repay=min(debt, loan["amort"]),
                active_rate=rate,
            )
        )
    return result


def calc(data, entries, positions, loans, m, overrides=None):
    plan = schedule(entries, m)
    plan.update((overrides or {}).get(m, {}))
    parts = loans_at(positions, loans, m)
    interest = sum(x["interest"] for x in parts)
    repay = sum(x["repay"] for x in parts)
    plan["Fixkosten"] += interest
    actual = dict.fromkeys(KINDS, 0)
    pending = 0
    n = 0
    for x in data:
        if x["d"][:7] != m or x["ac"] in EXCLUDED:
            continue
        n += 1
        k = x["kind"]
        if k == "Offen":
            pending += 1
        elif k in actual:
            actual[k] += x["v"] if k == "Einkommen" else -x["v"]

    def cost(group):
        return sum(group[k] for k in KINDS[:4])

    return dict(
        month=m,
        plan=plan,
        actual=actual,
        pending=pending,
        n=n,
        interest=interest,
        repay=repay,
        costs=cost(plan),
        spent=cost(actual),
        balance=actual["Einkommen"] - cost(actual),
        flow=plan["Einkommen"] - cost(plan) - repay,
    )


def change(db, r, data, types):
    action = r["action"]
    if action in ("classify", "pair"):
        x = next((x for x in data if x["id"] == int(r["id"])), None)
        if not x:
            raise ValueError
        if action == "pair":
            if not x["pair"] or x["pair"] != int(r["pair"]):
                raise ValueError
            db.execute(
                "update tx set kind='Übertrag' where rowid in (?,?)",
                (x["id"], x["pair"]),
            )
        else:
            k = r["kind"]
            if k not in types:
                raise ValueError
            db.execute("update tx set kind=? where rowid=?", (k, x["id"]))
            if r.get("learn") and k != "Offen":
                sign = int(x["v"] > 0)
                db.execute(
                    "insert or replace into rules values(?,?,?)", (x["key"], sign, k)
                )
                db.executemany(
                    "update tx set kind=? where rowid=? and kind='Offen'",
                    [
                        (k, y["id"])
                        for y in data
                        if y["key"] == x["key"] and (y["v"] > 0) == sign
                    ],
                )
    elif action == "forget":
        db.execute("delete from rules where rowid=?", (int(r["id"]),))
    elif action == "remove":
        db.execute("delete from entries where id=?", (int(r["id"]),))
    elif action == "entry":
        a = ym(r["first"])
        b = ym(r["last"] or a)
        step = int(r["step"])
        k = r["kind"]
        v = cents(r["amount"])
        label = r["label"].strip()
        if (
            not label
            or len(label) > 300
            or step not in (1, 3, 6, 12)
            or b < a
            or k not in KINDS
            or v <= 0
        ):
            raise ValueError
        vals = (label, k, v, a, b, step)
        if r.get("id"):
            db.execute(
                "update entries set label=?,kind=?,amount=?,first=?,last=?,step=? where id=?",
                (*vals, int(r["id"])),
            )
        else:
            if db.execute(
                "select 1 from entries where label=? and kind=? and amount=? and first=? and last=? and step=?",
                vals,
            ).fetchone():
                raise ValueError
            db.execute(
                "insert into entries(label,kind,amount,first,last,step) values(?,?,?,?,?,?)",
                vals,
            )
    elif action == "override":
        m = ym(r["month"])
        for k in KINDS:
            if not r[k]:
                db.execute("delete from overrides where m=? and kind=?", (m, k))
            else:
                amount = cents(r[k])
                if amount < 0:
                    raise ValueError
                db.execute(
                    "insert or replace into overrides values(?,?,?)", (m, k, amount)
                )
    elif action == "loan":
        a = r["ac"]
        d = day(r["date"])
        v = cents(r["amount"])
        rate = cents(r["rate"])
        after = cents(r["next_rate"])
        am = cents(r["amort"])
        if (
            a not in ("Hypothek A", "Hypothek B")
            or min(v, rate, after, am) < 0
            or max(rate, after) > 10000
            or d > date.today().isoformat()
            or ym(r["until"]) < d[:7]
        ):
            raise ValueError
        db.execute(
            "insert or replace into positions values(?,?,?,'Hypothek')", (a, d, v)
        )
        db.execute(
            "insert or replace into mortgages values(?,?,?,?,?)",
            (a, rate, r["until"], after, am),
        )
    elif action == "stoploan":
        db.execute("delete from mortgages where ac=?", (r["ac"],))
    else:
        abort(400)


def register(app, path, accounts, types, coverage):
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)

    @app.context_processor
    def nav():
        return dict(nav=NAV)

    @app.after_request
    def audit(response):
        if request.endpoint in ("home", "planning", "finance") and (
            session.get("ok") or request.method == "POST"
        ):
            action = (
                request.form.get("action", "")
                if request.method == "POST" and response.status_code < 400
                else ""
            )
            if action == "login":
                action = "Login OK" if session.get("ok") else "Login abgelehnt"
            elif action not in (
                "override",
                "import",
                "viac",
                "logout",
                "entry",
                "loan",
                "asset",
                "plan",
                "pair",
                "classify",
                "remove",
                "forget",
                "stoploan",
                "category",
            ):
                action = ""
            try:
                with sqlite3.connect(path, timeout=2) as db:
                    db.execute(
                        "insert into audit(stamp,ip,route,method,status,action) values(?,?,?,?,?,?)",
                        (
                            datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            request.remote_addr,
                            request.path[:70],
                            request.method,
                            response.status_code,
                            action,
                        ),
                    )
                    db.execute(
                        "delete from audit where id<=(select max(id)-2000 from audit)"
                    )
            except sqlite3.Error:
                app.logger.warning("Zugriffsprotokoll nicht verfügbar")
        return response

    @app.route("/<area>", methods=["GET", "POST"])
    def finance(area):
        if area not in NAV:
            abort(404)
        if not session.get("ok"):
            return redirect("/")
        session.setdefault("csrf", secrets.token_hex(24))
        with sqlite3.connect(path, timeout=10) as db:
            db.row_factory = sqlite3.Row
            data = rows(db)
            if request.method == "POST":
                if request.form.get("csrf") != session["csrf"]:
                    abort(403)
                try:
                    db.execute("begin immediate")
                    change(db, request.form, rows(db), types)
                    flash("Gespeichert.")
                except (ValueError, ArithmeticError, OverflowError):
                    db.rollback()
                    flash(
                        "Nicht gespeichert. Eingaben oder doppelte Planposition prüfen."
                    )
                return redirect(request.full_path.rstrip("?"))
            today = date.today().isoformat()
            args = request.args
            try:
                m = ym(
                    args.get("month")
                    or (
                        data[0]["d"][:7]
                        if data and area in ("steering", "budget")
                        else today[:7]
                    )
                )
                horizon = int(args.get("months", "36"))
                if horizon not in [12, 36, 60]:
                    raise ValueError
            except ValueError:
                abort(400)

            def table(q):
                return [dict(x) for x in db.execute(q)]

            entries = table("select * from entries order by first,label")
            loans = table("select * from mortgages order by ac")
            positions, total = snapshot(db, today)
            overrides = defaultdict(dict)
            for x in db.execute("select * from overrides"):
                overrides[x["m"]][x["kind"]] = x["amount"]
            monthly = defaultdict(list)
            for x in data:
                monthly[x["d"][:7]].append(x)

            def period(s):
                return calc(monthly.get(s, []), entries, positions, loans, s, overrides)

            cur = period(m)
            patterns = (
                recurring(data) if area in ("forecast", "review", "export") else []
            )
            future = []
            cash = total["cash"]
            if area in ("forecast", "export", "steering"):
                start = m if area == "forecast" else shift(today[:7], 1)
                for i in range(horizon):
                    f = period(shift(start, i))
                    cash += f["flow"]
                    future.append(dict(**f, cash=cash))
            if area == "export":
                saved = db.execute("select payload from settings where id=1").fetchone()
                p = json.loads(saved[0]) if saved else {}
                scenarios = []
                if p:
                    base, opening = snapshot(
                        db,
                        min(
                            today,
                            (
                                date.fromisoformat(p["start"]) - timedelta(days=1)
                            ).isoformat(),
                        ),
                    )
                    if base:
                        scenarios = [project(p, opening, b) for b in (False, True)]
                payload = dict(
                    version=1,
                    as_of=today,
                    units="CHF cents; rate, next_rate, active_rate, infl in basis points; VIAC perf as entered (%)",
                    position_fields=["date", "value_cents", "source"],
                    positions=positions,
                    totals=total,
                    viac=table("select * from vi order by d"),
                    mortgages=loans,
                    entries=entries,
                    monthly_overrides=overrides,
                    coverage=[
                        dict(account=a, format=b, last=c, through=d, next=e, gap=g)
                        for a, b, c, d, e, g in [coverage(db, ac) for ac in accounts]
                    ],
                    history=[period(s) for s in sorted(set(x["d"][:7] for x in data))],
                    forecast=future,
                    retirement=p,
                    scenarios=scenarios,
                    notes="Open entries excluded. Missing data is not zero. Separate short-term and retirement models. Negative projection values are shortfalls.",
                )
                return Response(
                    json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                    mimetype="application/json",
                    headers={
                        "Content-Disposition": f"attachment; filename=pension-{today}.json"
                    },
                )
            filtered = []
            page = 1
            if area in ("transactions", "review"):
                try:
                    page = max(1, int(args.get("page", 1)))
                    minimum = cents(args["min"]) if args.get("min") else 0
                    maximum = cents(args["max"]) if args.get("max") else 10**15
                except (ValueError, ArithmeticError):
                    abort(400)
                filtered = [
                    x
                    for x in data
                    if (area != "review" or x["kind"] == "Offen")
                    and (not args.get("ac") or x["ac"] == args["ac"])
                    and (not args.get("kind") or x["kind"] == args["kind"])
                    and args.get("q", "").casefold()
                    in (x["t"] + " " + x["card"]).casefold()
                    and minimum <= abs(x["v"]) <= maximum
                    and (args.get("from") or "") <= x["d"] <= (args.get("to") or "9999")
                ]
                page = min(page, max(1, (len(filtered) + 49) // 50))
            selected = [
                x for x in filtered if x["ac"] not in EXCLUDED and x["kind"] in KINDS
            ]
            return render_template(
                "finance.html",
                search_total=sum(x["v"] for x in selected),
                endday=(
                    date.fromisoformat(shift(m, 1) + "-01") - timedelta(days=1)
                ).isoformat(),
                area=area,
                title=NAV[area],
                m=m,
                types=types,
                kinds=KINDS,
                accounts=accounts,
                total=total,
                cur=cur,
                custom=overrides.get(m, {}),
                standard=schedule(entries, m),
                oldest=min(
                    (v[0] for a, v in positions.items() if a not in EXCLUDED),
                    default=None,
                ),
                stale_before=(date.today() - timedelta(days=62)).isoformat(),
                future=future,
                entries=entries,
                patterns=patterns,
                today=today,
                shift=shift,
                horizon=horizon,
                loans={x["ac"]: x for x in loans},
                positions=positions,
                parts=loans_at(positions, loans, m),
                logs=(
                    table("select * from audit order by id desc limit 250")
                    if area == "logs"
                    else []
                ),
                rules=(
                    table("select rowid as id,* from rules") if area == "review" else []
                ),
                found=len(filtered),
                page=page,
                items=filtered[(page - 1) * 50 : page * 50],
                query={
                    k: v
                    for k, v in args.items()
                    if k in ("q", "ac", "from", "to", "kind", "min", "max")
                },
                missing=sum(x["kind"] == "Offen" for x in data),
                coverage=[coverage(db, a) for a in accounts],
                vi=db.execute("select * from vi order by d desc").fetchall(),
            )
