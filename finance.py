"""Local financial controls. Monetary storage and calculations in CHF cents."""

import json, re, sqlite3, secrets, hashlib
from collections import defaultdict
from datetime import date, timedelta, datetime, timezone
from statistics import median
from flask import request, session, redirect, abort, render_template, flash, Response
from imports import cents, day
from planning import snapshot, project, EXCLUDED, retirement_entries
from accounts import registry, excluded, reserve_accounts, locked_accounts
from investment_plans import read_plans, save_plans, monthly_transfers, projected_month, detect_weekly_viac

SCHEMA = """
create table if not exists rules(merchant text,sign integer,kind text,primary key(merchant,sign));
create table if not exists entries(id integer primary key,label text,kind text,amount integer,first text,last text,step integer);
create table if not exists overrides(m text,kind text,amount integer,primary key(m,kind));
create table if not exists mortgages(ac text primary key,rate integer,until text,next_rate integer,amort integer);
create table if not exists audit(id integer primary key,stamp text,ip text,route text,method text,status integer,action text);
create index if not exists tx_date on tx(d);
"""
NAV = {
    "steering": "Dashboard",
    "transactions": "Transaktionen",
    "review": "Review",
    "budget": "Budget",
    "forecast": "Forecast",
    "mortgage": "Hypothek",
    "planung": "Vermögen & Pension",
    "viac": "VIAC",
    "imports": "Import",
    "logs": "Logs",
    "reports": "Reports",
    "export": "Export",
}
EXPENSES = ["Lebensunterhalt", "Fixkosten", "Steuern", "Ferien", "Sonstige Ausgaben"]
INCOMES = ["Einkommen", "Sonstige Gutschrift"]
KINDS = EXPENSES + INCOMES
RESTRICTED_KIND = "Zweckgebundene Einzahlung"
LOCKED_KIND = "Gebundene Vorsorgeeinzahlung"
PLAN_KINDS = KINDS + [RESTRICTED_KIND, LOCKED_KIND]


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
    return re.split(r"\s+\d{2}\.\d{2}\.\d{4}| · |, KURS:|\s+[A-Z]{3}\s+[\d.,'’]+,\s*UMRECHNUNGSKURS", v)[0].strip() or t


def suggest(t):
    if "SWISSCARD" in t and "EINKAUF" not in t:
        return "Kartenabrechnung"
    if re.search(r"VORSORGEKONTO|VIAC|AMORTISATION|WERTSCHRIFTENKAUF|ETF.KAUF",t):
        return "Anlage"
    if re.search(r"STEUERAMT|STEUER(N|ZAHLUNG|RECHNUNG)?\b|GEMEINDE.*STEUER",t):
        return "Steuern"
    if re.search(r"HELSANA|LEASING|VERSICHERUNG|MIETZINS|SWISSCOM|SUNRISE|KRANKENKASSE|SERAFE|AXA|MOBILIAR|ALLIANZ|\bSTWEG\b|ELEKTRIZITÄTSWERK|ELEKTRIZITAETSWERK|TELEBOY|GENERALI|HELVETIA",t):
        return "Fixkosten"
    if re.search(r"MIGROS|LIDL|ALDI|DENNER|COOP|TANKSTELLE",t):
        return "Lebensunterhalt"
    if re.search(r"KONTOÜBERTRAG|KONTOUEBERTRAG|EIGENÜBERTRAG|EIGENUEBERTRAG|INTERNER ÜBERTRAG",t):
        return "Übertrag"
    return "Offen"

def auto_kind(bank,text,v):
    t=text.upper()
    if bank=="Swisscard":
        return ("Lebensunterhalt","") # refunds reduce card spending
    k=suggest(t)
    if k in ("Übertrag","Kartenabrechnung","Anlage"): return k,""
    if v>0:
        if re.search(r"\b(AHV|IV-RENTE|ALTERSRENTE|PENSIONSKASSE|PENSIONSRENTE|LOHN|SALÄR|SALÄREINGANG|SALARY|RENTEN|RENTENZAHLUNG|AUSGLEICHSKASSE)\b",t) and not re.search(r"KAPITAL|AUSZAHLUNG FREIZÜGIGKEIT",t):
            return "Einkommen",""
        return "Sonstige Gutschrift","Gutschrift prüfen (Einkommen, Rückerstattung oder Kapital)"
    if k!="Offen": return k,""
    return "Sonstige Ausgaben","Kategorie prüfen"

def rows(db):
    result=[]; groups=defaultdict(list)
    reg=registry(db); sep=excluded(db); reserves=reserve_accounts(db); locked=locked_accounts(db)
    cursor=db.cursor(); cursor.row_factory=sqlite3.Row
    for item in cursor.execute("""select t.rowid as id,t.*,f.reason,f.uid as auto_uid
                from tx t left join tx_flags f on f.ac=t.ac and f.uid=t.uid order by t.d desc,t.rowid desc"""):
        x=dict(item)
        x.update(key=merchant(x["t"]),hint=suggest(x["t"].upper()),pair=None,
                 label=reg.get(x["ac"],{}).get("label",x["ac"]),excluded=x["ac"] in sep,
                 earmarked=reg.get(x["ac"],{}).get("role")=="earmarked")
        # Dedicated reserve: actual mortgage interest remains a cost, funding is internal.
        # Keep raw imported categories intact so changing the role reverses the classification.
        if x["ac"] in reserves:
            t=x["t"].upper()
            if x["v"]<0 and "ZINS" in t and "HYPOTH" in t:
                x.update(kind="Fixkosten",reason="",key="Hypothekarzinsen")
            elif x["v"]>0 and (x["kind"]=="Übertrag" or re.search(r"GUTSCHRIFT|DAUERAUFTRAG|ÜBERTRAG|UEBERTRAG",t)) and not re.search(r"ZINS|VERZINS|RÜCKERSTATT|RUECKERSTATT",t):
                x.update(kind="Übertrag",reason="")
                x["reserve_funding"]=True
        # A movement within locked pillar-3a savings is not spendable household cashflow.
        if x["ac"] in locked: x.update(kind="Anlage",reason="")
        if x["v"] and (x["kind"]=="Offen" or x["auto_uid"] is not None or x.get("reserve_funding")) and not x["ac"].startswith("Swisscard") and x["kind"] not in ("Kartenabrechnung","Anlage"):
            groups[x["v"]].append(x)
        result.append(x)
    for group in list(groups.values()):
        for x in group:
            match=[y for y in groups.get(-x["v"],[]) if y["ac"]!=x["ac"] and abs((date.fromisoformat(y["d"])-date.fromisoformat(x["d"])).days)<=3]
            if len(match)==1: x["pair"]=match[0]["id"]
    byid={x["id"]:x for x in result}
    for x in result:
        other=byid.get(x["pair"])
        if other and other["pair"]==x["id"] and (x.get("reserve_funding") or other.get("reserve_funding")):
            if not x["excluded"] and not other["excluded"] and (x["ac"] in reserves) != (other["ac"] in reserves):
                x.update(kind="Übertrag",reason="",reserve_pair=True)
    for x in result:
        other=byid.get(x["pair"])
        if x.get("reserve_pair"):
            x["pair"]=None
        elif other and other["pair"]==x["id"] and not (x["kind"]==other["kind"]=="Übertrag"):
            x["counter"]=other["label"]+" · "+other["d"]
            x["reason"]=x.get("reason") or "Möglicher interner Übertrag"
        else: x["pair"]=None
    return result

def reconcile(db):
    data=rows(db); byid={x["id"]:x for x in data}; reg=registry(db)
    for x in data:
        y=byid.get(x["pair"])
        if not y or not x["auto_uid"] or not y["auto_uid"]: continue
        # Only auto-accept pairs supported by an account identifier or explicit transfer description.
        def links(a,b):
            identity=reg.get(b["ac"],{}).get("identity")
            return bool(identity and len(identity)>=10 and identity in re.sub(r'[^A-Z0-9]','',a["t"].upper()))
        if links(x,y) or links(y,x) or x["kind"]=="Übertrag" or y["kind"]=="Übertrag":
            for z in (x,y):
                db.execute("update tx set kind='Übertrag' where rowid=?",(z["id"],))
                db.execute("update tx_flags set reason='' where ac=? and uid=?",(z["ac"],z["uid"]))

def rows_for_actual(db):
    return [x for x in rows(db) if not x["excluded"] and x["v"] and x["kind"] in KINDS]

def recurring(data):
    groups=defaultdict(list)
    for x in data:
        if x.get("excluded",x["ac"] in EXCLUDED) or x.get("pair") or not x["v"] or x["kind"] not in KINDS+["Offen"]:
            continue
        if x["v"]<0 and x["kind"] in ("Lebensunterhalt","Ferien"): continue
        groups[x["ac"],x["key"],x["v"]>0].append(x)
    found=[]
    for (ac,label,positive),group in groups.items():
        group=sorted(group,key=lambda x:x["d"])
        # one occurrence per month, no frequent discretionary spending
        months={x["d"][:7] for x in group}
        if len(months)<2 or len(group)!=len(months): continue
        recent=group[-min(len(group),6):]
        amount=round(median(abs(x["v"]) for x in recent))
        if amount<=0 or any(abs(abs(x["v"])-amount)>max(500,amount*.15) for x in recent):continue
        dates=[date.fromisoformat(x["d"]) for x in group]
        gaps=[(b-a).days for a,b in zip(dates,dates[1:])]
        for step in [1,3,6,12]:
            # two recent monthly/quarterly dates are enough for a suggestion, never automatic planning
            if sum(abs(d-30.44*step)<=9 for d in gaps)<max(1,.7*len(gaps)):continue
            x=group[-1]
            k="Einkommen" if positive else (x["kind"] if x["kind"] in EXPENSES else "Fixkosten")
            if k=="Sonstige Ausgaben": k="Fixkosten"
            next_month=shift(x["d"][:7],step)
            current=date.today().strftime("%Y-%m")
            stale=next_month<shift(current,-step)
            while next_month<current: next_month=shift(next_month,step)
            key=hashlib.sha256(repr((ac,label,positive,step)).encode()).hexdigest()
            found.append(dict(key=key,account=x.get("label",ac),label=label,amount=amount,step=step,
                first=next_month,last=x["d"],count=len(dates),kind=k,next=next_month,stale=stale))
            break
    return sorted(found,key=lambda p:(p["kind"]!="Einkommen",-p["amount"],p["label"]))


def active_entries(entries,m):
    return [e for e in entries if e['first']<=m<=e['last'] and (index(m)-index(e['first']))%e['step']==0]

def schedule(entries, m):
    totals = dict.fromkeys(KINDS, 0)
    for e in active_entries(entries,m):
        if e['kind'] in totals:
            totals[e["kind"]] += e["amount"]
    return totals

def entry_rows(db):
    c=db.cursor(); c.row_factory=sqlite3.Row
    return [dict(x) for x in c.execute('select * from entries order by first,label')]

def retirement_settings(db):
    saved=db.execute('select payload from settings where id=1').fetchone()
    return json.loads(saved[0]) if saved else {}

def linked_budget(db,p,positions):
    """Long-term scenario base, excluding generated B pensions and earmarked money."""
    if not p.get('sync_forecast'):return None
    entries=entry_rows(db)
    c=db.cursor(); c.row_factory=sqlite3.Row
    loans=list(c.execute('select * from mortgages'))
    overrides=defaultdict(dict)
    for m,k,v in db.execute('select * from overrides'):overrides[m][k]=v
    return {m:calc([],entries,positions,loans,m,overrides)
            for m in (shift(p['start'][:7],i) for i in range(p['years']*12))}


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
    # A category override replaces household positions, not linked pension B.
    entries=[dict(e) for e in entries]
    base=[e for e in entries if e.get('source')!='retirement']
    linked=[e for e in entries if e.get('source')=='retirement']
    plan = schedule(base, m)
    plan.update((overrides or {}).get(m, {}))
    plan['Einkommen']+=schedule(linked,m)['Einkommen']
    restricted_inflow=sum(e['amount'] for e in active_entries(base,m) if e['kind']==RESTRICTED_KIND)
    locked_contribution=sum(e['amount'] for e in active_entries(base,m) if e['kind']==LOCKED_KIND)
    restricted_actual=sum(x['v'] for x in data if x.get('earmarked') and x['d'][:7]==m)
    parts = loans_at(positions, loans, m)
    interest = sum(x["interest"] for x in parts)
    repay = sum(x["repay"] for x in parts)
    plan["Fixkosten"] += interest
    actual = dict.fromkeys(KINDS, 0)
    pending = 0
    n = 0
    for x in data:
        if x["d"][:7] != m or x.get("excluded",x["ac"] in EXCLUDED):
            continue
        k=x["kind"]
        if k=="Offen" or x.get("reason"): pending+=1
        if k in actual and x["v"]:
            n+=1
            actual[k]+=x["v"] if k in INCOMES else -x["v"]

    def cost(group):
        return sum(group[k] for k in EXPENSES)

    return dict(
        month=m,
        plan=plan,
        restricted_inflow=restricted_inflow,
        locked_contribution=locked_contribution,
        restricted_actual=restricted_actual,
        actual=actual,
        pending=pending,
        n=n,
        interest=interest,
        repay=repay,
        costs=cost(plan),
        spent=cost(actual),
        income=sum(actual[k] for k in INCOMES),
        plan_income=sum(plan[k] for k in INCOMES),
        balance=sum(actual[k] for k in INCOMES)-cost(actual),
        flow=sum(plan[k] for k in INCOMES)-cost(plan)-repay,
    )


def actual_breakdown(data):
    """Group booked household transactions by normalized merchant and category."""
    groups=defaultdict(lambda: [0,0])
    for x in data:
        if x.get("excluded",x["ac"] in EXCLUDED) or x["kind"] not in KINDS or not x["v"]:
            continue
        key=(x["kind"],x.get("key") or merchant(x["t"]))
        groups[key][0]+=x["v"] if x["kind"] in INCOMES else -x["v"]
        groups[key][1]+=1
    return [dict(kind=k,label=label,amount=v,count=n) for (k,label),(v,n) in
            sorted(groups.items(),key=lambda item:-abs(item[1][0]))]


def plan_breakdown(f, overrides):
    """Reconcile line items to effective category totals, including fixed overrides."""
    result=[]
    for k in KINDS:
        positions=[e for e in f["planned_positions"] if e["kind"]==k]
        if k in overrides and not f["frozen"]:
            result.append(dict(kind=k,label="Individueller Monatswert",amount=overrides[k]))
            linked=[e for e in positions if e.get('source')=='retirement']
            result.extend(dict(kind=k,label=e['label'],amount=e['amount']) for e in linked)
            subtotal=overrides[k]+sum(e['amount'] for e in linked)
        else:
            result.extend(dict(kind=k,label=e["label"],amount=e["amount"]) for e in positions)
            subtotal=sum(e["amount"] for e in positions)
        if k=="Fixkosten" and f["interest"]:
            result.append(dict(kind=k,label="Hypothekarzinsen",amount=f["interest"]))
            subtotal+=f["interest"]
        delta=f["plan"][k]-subtotal
        if delta:
            result.append(dict(kind=k,label="Monatskorrektur / gesicherter Sollwert",amount=delta))
    if f["repay"]:
        result.append(dict(kind="Amortisation",label="Hypothekaramortisation",amount=f["repay"]))
    return result


def freeze_months(db,before):
    c=db.cursor(); c.row_factory=sqlite3.Row
    entries=entry_rows(db)+retirement_entries(retirement_settings(db))
    loans=list(c.execute("select * from mortgages"))
    overrides=defaultdict(dict)
    for m,k,v in c.execute("select * from overrides"): overrides[m][k]=v
    for m in {x["d"][:7] for x in rows_for_actual(db)}-before:
        active=any(e["first"]<=m<=e["last"] and (index(m)-index(e["first"]))%e["step"]==0 for e in entries)
        if active or overrides.get(m) or loans:
            positions,_=snapshot(db,date.today().isoformat())
            f=calc([],entries,positions,loans,m,overrides)
            db.execute("insert or ignore into month_baseline values(?,?)",(m,json.dumps(dict(plan=f["plan"],costs=f["costs"],plan_income=f["plan_income"],flow=f["flow"],interest=f["interest"],repay=f["repay"],restricted_inflow=f['restricted_inflow'],locked_contribution=f['locked_contribution'],planned_positions=active_entries(entries,m)))))

def change(db, r, data, types):
    action = r["action"]
    if action in ("classify", "pair"):
        x = next((x for x in data if x["id"] == int(r["id"])), None)
        if not x:
            raise ValueError
        if action == "pair":
            if not x["pair"] or x["pair"] != int(r["pair"]):
                raise ValueError
            db.execute("update tx set kind='Übertrag' where rowid in (?,?)",(x["id"],x["pair"]))
            db.execute("delete from tx_flags where (ac,uid) in (select ac,uid from tx where rowid in (?,?))",(x["id"],x["pair"]))
        else:
            k = r["kind"]
            if k not in types:
                raise ValueError
            db.execute("update tx set kind=? where rowid=?", (k, x["id"]))
            db.execute("delete from tx_flags where ac=? and uid=?",(x["ac"],x["uid"]))
            if r.get("learn") and k != "Offen":
                sign = int(x["v"] > 0)
                db.execute(
                    "insert or replace into rules values(?,?,?)", (x["key"], sign, k)
                )
                db.executemany(
                    "update tx set kind=? where rowid=? and (kind='Offen' or exists(select 1 from tx_flags f where f.ac=tx.ac and f.uid=tx.uid))",
                    [
                        (k, y["id"])
                        for y in data
                        if y["key"] == x["key"] and (y["v"] > 0) == sign
                    ],
                )
                db.executemany("delete from tx_flags where ac=? and uid=?",
                    [(y["ac"],y["uid"]) for y in data if y["key"]==x["key"] and (y["v"]>0)==sign])
    elif action == "investment_plan":
        save_plans(db,r)
    elif action == "account":
        a=r["ac"]; label=r["label"].strip()
        if a not in registry(db) or not label or len(label)>100: raise ValueError()
        role=r.get("role",registry(db)[a]["role"])
        if role not in ("ordinary","mortgage_reserve","earmarked","pension_locked") or (role!="ordinary" and registry(db)[a]["bank"]=="Swisscard"): raise ValueError()
        db.execute("update account_registry set label=?,included=? where ac=?",(label,int(role!="earmarked" and (bool(r.get("included")) or role in ("mortgage_reserve","pension_locked"))),a))
        if role=="ordinary": db.execute("delete from account_role where ac=?",(a,))
        else: db.execute("insert or replace into account_role values(?,?)",(a,role))
    elif action == "dismiss":
        if r["key"] not in {x["key"] for x in recurring(data)}: raise ValueError()
        db.execute("insert or replace into recurring_reviews values(?,'dismissed',null)",(r["key"],))
    elif action == "restore":
        db.execute("delete from recurring_reviews where key=? and status='dismissed'",(r["key"],))
    elif action == "forget":
        db.execute("delete from rules where rowid=?", (int(r["id"]),))
    elif action == "remove":
        db.execute("delete from recurring_reviews where entry_id=?",(int(r["id"]),))
        db.execute("delete from entries where id=?", (int(r["id"]),))
    elif action == "entry":
        a = ym(r["first"])
        b = "9900-12" if r.get("ongoing") else ym(r["last"] or a)
        step = int(r["step"])
        k = r["kind"]
        v = cents(r["amount"])
        label = r["label"].strip()
        if (
            not label
            or len(label) > 300
            or step not in (1, 3, 6, 12)
            or b < a
            or k not in PLAN_KINDS
            or v <= 0
        ):
            raise ValueError
        vals = (label, k, v, a, b, step)
        key=r.get("pattern")
        if key and (key not in {x["key"] for x in recurring(data)} or db.execute("select 1 from recurring_reviews where key=?",(key,)).fetchone()):
            raise ValueError()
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
            cursor=db.execute("insert into entries(label,kind,amount,first,last,step) values(?,?,?,?,?,?)",vals)
            if key: db.execute("insert into recurring_reviews values(?,'active',?)",(key,cursor.lastrowid))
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


def register(app, path, types, coverage):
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
                "category","account","dismiss","restore","reset_imports","investment_plan",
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
            reg=registry(db)
            accounts=list(reg)
            labels={a:r["label"] for a,r in reg.items()}
            separate=excluded(db)
            if request.method == "POST":
                if request.form.get("csrf") != session["csrf"]:
                    abort(403)
                try:
                    db.execute("begin immediate")
                    change(db, request.form, rows(db), types)
                    flash("Gespeichert.")
                except (ValueError, ArithmeticError, OverflowError):
                    db.rollback()
                    flash("Nicht gespeichert. Eingaben oder doppelte Planposition prüfen.")
                return redirect(request.full_path.rstrip("?"))
            today = date.today().isoformat()
            args = request.args
            try:
                m = ym(
                    args.get("month")
                    or (
                        today[:7]
                    )
                )
                horizon = int(args.get("months", "36"))
                if horizon not in [12, 36, 60]:
                    raise ValueError
            except ValueError:
                abort(400)

            def table(q):
                return [dict(x) for x in db.execute(q)]

            saved_entries=entry_rows(db)
            retirement=retirement_settings(db)
            linked_entries=retirement_entries(retirement)
            entries=saved_entries+linked_entries
            loans = table("select * from mortgages order by ac")
            positions, total = snapshot(db, today)
            earmarked_accounts={a for a,r in reg.items() if r['role']=='earmarked'}
            restricted_balance=sum(positions[a][1] for a in earmarked_accounts if a in positions)
            stale_before=(date.today()-timedelta(days=62)).isoformat()
            stale_accounts=[dict(label=labels.get(a,a),date=v[0],amount=v[1]) for a,v in positions.items()
                            if a not in separate and v[0]<stale_before and (a in reg or a in ('VIAC A','VIAC B','Weitere Anlagen'))]
            investment_plans=read_plans(db)
            investment_schedule=monthly_transfers(investment_plans)
            investment_suggestion=detect_weekly_viac(data,date.fromisoformat(today)) if area in ("forecast","review","viac") else None
            overrides = defaultdict(dict)
            for x in db.execute("select * from overrides"):
                overrides[x["m"]][x["kind"]] = x["amount"]
            monthly = defaultdict(list)
            for x in data:
                monthly[x["d"][:7]].append(x)

            baselines={x["m"]:json.loads(x["payload"]) for x in db.execute("select * from month_baseline")}
            actual_months={x["d"][:7] for x in data if not x["excluded"] and x["v"] and x["kind"] in KINDS}
            latest_actual=max(actual_months,default=None)
            start_forecast=max(today[:7],shift(latest_actual,1)) if latest_actual else today[:7]
            def period(s):
                # Use balances dated at or before each historic month end, not today's balances.
                cutoff=min(today,(date.fromisoformat(shift(s,1)+"-01")-timedelta(days=1)).isoformat())
                pos,_=snapshot(db,cutoff)
                f=calc(monthly.get(s,[]),entries,pos,loans,s,overrides)
                if s in baselines and s in actual_months: f.update(baselines[s])
                f["frozen"]=s in baselines and s in actual_months
                f["status"]="Actual" if s in actual_months else ("Keine Daten" if s<today[:7] else "Forecast")
                f["partial"]=s==today[:7] and f["status"]=="Actual"
                f.setdefault("planned_positions",[e for e in entries if e["first"]<=s<=e["last"] and (index(s)-index(e["first"]))%e["step"]==0])
                return f
            cur=period(m)
            reviewed={x["key"]:x["status"] for x in db.execute("select * from recurring_reviews")}
            suggestions=recurring(data) if area in ("forecast","review","export") else []
            patterns=[p for p in suggestions if p["key"] not in reviewed]
            dismissed=[p for p in suggestions if reviewed.get(p["key"])=="dismissed"]
            cash=total["cash"]
            invested=total["invest"]
            projected_locked=total["locked"]
            future=[]
            # Always anchor projection to the first month after actuals (not the selected history month).
            for i in range(max(horizon,min(720,max(0,index(m)-index(start_forecast))+1)) if area in ("forecast","steering","export","budget") else 0):
                f=period(shift(start_forecast,i))
                projection=projected_month(cash,invested,f["flow"]-f["locked_contribution"],investment_schedule.get(f["month"],{"A":0,"B":0}))
                cash,invested=projection["cash"],projection["invest"]
                restricted_balance+=f['restricted_inflow']
                projected_locked+=f['locked_contribution']
                future.append(dict(f,**projection,restricted_balance=restricted_balance,locked_balance=projected_locked))
            history=[]
            for i in range(12):
                h=shift(today[:7],i-11)
                f=period(h)
                cutoff=min(today,(date.fromisoformat(shift(h,1)+"-01")-timedelta(days=1)).isoformat())
                pos,t=snapshot(db,cutoff)
                f["cash"]=t["cash"]
                f["has_cash"]=any(a in pos and r["included"] and r["role"]=="ordinary" and r["bank"]!="Swisscard" for a,r in reg.items()) or "Bargeld" in pos
                f["wealth"]=t["free"] if f["has_cash"] or any(a in pos for a in ("VIAC A","VIAC B","Weitere Anlagen")) else None
                history.append(f)
            account_cutoff=min(today,(date.fromisoformat(shift(m,1)+"-01")-timedelta(days=1)).isoformat())
            selected_positions,_=snapshot(db,account_cutoff)
            has_cash=any(a in positions and r["included"] and r["role"]=="ordinary" and r["bank"]!="Swisscard" for a,r in reg.items()) or "Bargeld" in positions
            month_forecast=next((x for x in future if x["month"]==m),None)
            # The steering timeline has a fixed rolling window like AJ Finance.
            # Missing Actuals are deliberately null, not zero.
            steering=[]
            by_month={f["month"]:f for f in future}
            by_history={f["month"]:f for f in history}
            for i in range(-3,9):
                month=shift(today[:7],i)
                h=by_history.get(month)
                f=by_month.get(month)
                actual=h if h and h["n"] else None
                steering.append(dict(month=month,actual=actual,plan=f or h or period(month),
                    forecast=f,wealth=(f["wealth"] if has_cash else None) if f else h["wealth"] if h else None))
            cur_actual=actual_breakdown(monthly.get(m,[]))
            cur_plan=plan_breakdown(cur,overrides.get(m,{}))
            nextp=future[0] if future else None
            horizon_future=future[:horizon]
            low=min(horizon_future,key=lambda f:f["cash"],default=None)
            first_negative=next((f["month"] for f in horizon_future if f["cash"]<0),None)
            _,selected_total=snapshot(db,account_cutoff)
            selected_has_cash=any(a in selected_positions and r["included"] and r["role"]=="ordinary" and r["bank"]!="Swisscard" for a,r in reg.items()) or "Bargeld" in selected_positions
            # A selectable month has a direct URL, so chart and table drilldowns can share it.
            month_options=sorted(set([m]+list(actual_months)+[f["month"] for f in history]+[f["month"] for f in future[:horizon]]))
            if area == "export":
                p = retirement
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
                        budget=linked_budget(db,p,positions)
                        scenarios = [project(p, opening, b, investment_schedule,budget) for b in (False, True, 0.5)]
                payload = dict(
                    version=1,
                    as_of=today,
                    units="CHF cents; rate, next_rate, active_rate, infl in basis points; VIAC perf as entered (%)",
                    position_fields=["date", "value_cents", "source"],
                    positions=positions,
                    account_labels=labels,
                    totals=total,
                    viac=table("select * from vi order by d"),
                    mortgages=loans,
                    entries=saved_entries,
                    linked_retirement_entries=linked_entries,
                    earmarked_accounts=sorted(earmarked_accounts),
                    locked_accounts=sorted(locked_accounts(db)),
                    stale_accounts=stale_accounts,
                    investment_plans=investment_plans,
                    monthly_overrides=overrides,
                    coverage=[
                        dict(account=a, format=b, last=c, through=d, next=e, gap=g)
                        for a, b, c, d, e, g in [coverage(db, ac) for ac in accounts]
                    ],
                    history=[period(s) for s in sorted(set(x["d"][:7] for x in data))],
                    forecast=[dict(f,cash=f["cash"] if has_cash else None) for f in future],
                    retirement=p,
                    scenarios=scenarios,
                    notes="Open legacy entries excluded. Auto categories may need review; possible unconfirmed transfers can affect gross totals. Missing data is not zero. Historical plans only frozen when present at first import. Earmarked deposits are separate from household flow. Linked retirement uses monthly positions as the base and adds scenario-dependent B pensions; long-term inflation and returns apply only there.",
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
                    if (area != "review" or x["kind"] == "Offen" or x.get("reason"))
                    and (not args.get("ac") or x["ac"] == args["ac"])
                    and (not args.get("kind") or x["kind"] == args["kind"])
                    and args.get("q", "").casefold()
                    in (x["t"] + " " + x["card"]).casefold()
                    and minimum <= abs(x["v"]) <= maximum
                    and (args.get("from") or "") <= x["d"] <= (args.get("to") or "9999")
                ]
                page = min(page, max(1, (len(filtered) + 49) // 50))
            selected = [
                x for x in filtered if not x["excluded"] and x["kind"] in KINDS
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
                plan_kinds=PLAN_KINDS,
                accounts=accounts,registry=reg,labels=labels,separate=separate,
                selected_positions=selected_positions,account_cutoff=account_cutoff,
                history=history,start_forecast=start_forecast,month_forecast=month_forecast,dismissed=dismissed,has_cash=has_cash,income_kinds=INCOMES,
                total=total,has_wealth=bool(positions),
                steering=steering,cur_actual=cur_actual,cur_plan=cur_plan,nextp=nextp,low=low,
                first_negative=first_negative,selected_total=selected_total,selected_has_cash=selected_has_cash,
                month_options=month_options,horizon_future=horizon_future,
                actual_as_of=max((x["d"] for x in data if not x["excluded"]),default=None),
                cur=cur,
                custom=overrides.get(m, {}),
                standard=schedule(saved_entries, m),
                oldest=min(
                    (v[0] for a, v in positions.items() if a not in separate),
                    default=None,
                ),
                stale_before=(date.today() - timedelta(days=62)).isoformat(),
                future=future,
                entries=saved_entries,linked_entries=linked_entries,retirement=retirement,
                stale_accounts=stale_accounts,earmarked_accounts=earmarked_accounts,
                earmarked_value=sum(positions[a][1] for a in earmarked_accounts if a in positions),
                selected_earmarked_value=sum(selected_positions[a][1] for a in earmarked_accounts if a in selected_positions),
                investment_plans=investment_plans,investment_suggestion=investment_suggestion,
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
                missing=sum(x["kind"] == "Offen" or bool(x.get("reason")) for x in data),
                coverage=[coverage(db, a) for a in accounts],
                vi=db.execute("select * from vi order by d desc").fetchall(),
            )
