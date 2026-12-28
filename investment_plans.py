"""Weekly VIAC transfers: planned movements of assets, never household expenses."""
from collections import defaultdict
from datetime import date, timedelta
from statistics import median
from imports import cents

SCHEMA = """
create table if not exists investment_plans(
    partner text primary key check(partner in ('A','B')),
    first text not null, weeks integer not null check(weeks between 1 and 520),
    amount integer not null check(amount>0)
);
"""

def read_plans(db):
    return {p: dict(partner=p, first=first, weeks=weeks, amount=amount,
                    last=(date.fromisoformat(first)+timedelta(weeks=weeks-1)).isoformat(),
                    total=weeks*amount)
            for p,first,weeks,amount in db.execute(
                "select partner,first,weeks,amount from investment_plans order by partner")}

def save_plans(db, form):
    """Replace both schedules atomically, only after validating all fields."""
    updates=[]
    for p in ("A","B"):
        amount=cents(form["amount_"+p])
        if not 0<=amount<=10**10: raise ValueError("Anlagebetrag prüfen")
        if amount==0: continue
        first=date.fromisoformat(form["first_"+p])
        weeks=int(form["weeks_"+p])
        if not 1900<=first.year<=9900 or not 1<=weeks<=520:
            raise ValueError("Anlagezeitraum prüfen")
        updates.append((p,first.isoformat(),weeks,amount))
    db.execute("delete from investment_plans")
    db.executemany("insert into investment_plans values(?,?,?,?)",updates)

def monthly_transfers(plans):
    """Count actual weekly dates, including five-payment months."""
    result=defaultdict(lambda: {"A":0,"B":0})
    for p,plan in plans.items():
        first=date.fromisoformat(plan["first"])
        for i in range(plan["weeks"]):
            d=first+timedelta(weeks=i)
            result[d.strftime("%Y-%m")][p]+=plan["amount"]
    return dict(result)

def projected_month(cash, invested, household_flow, requested):
    """Apply the full planned cash transfer; negative cash is a funding warning."""
    opening=cash
    cash_flow=household_flow-sum(requested.values())
    cash+=cash_flow
    invested=invested+sum(requested.values())
    return dict(opening=opening,cash=cash,invest=invested,wealth=cash+invested,
                transfers=dict(requested),investment=sum(requested.values()),
                liquidity_flow=cash_flow)

def detect_weekly_viac(data, today):
    """Read-only suggestion based on complete recent weeks, no partner inference.

    Match explicit VIAC Invest entries only (not pillar 3a or refunds). Sum all
    payments in a calendar week, including repeated same-date payments.
    """
    current=today-timedelta(days=today.weekday())
    totals=defaultdict(int)
    counts=defaultdict(int)
    for x in data:
        if x.get("excluded") or x["kind"]!="Anlage" or x["v"]>=0:
            continue
        text=x.get("t","").upper()
        if "VIAC INVEST" not in text or "3A" in text: continue
        d=date.fromisoformat(x["d"])
        week=d-timedelta(days=d.weekday())
        if current-timedelta(weeks=8)<=week<current:
            totals[week]+=-x["v"]; counts[week]+=1
    if len(totals)<4: return None
    recent=[totals[w] for w in sorted(totals)]
    typical=round(median(recent))
    if typical<=0 or sum(abs(v-typical)<=typical*.2 for v in recent)<max(3,len(recent)*.6):
        return None
    return dict(amount=typical,weeks=len(totals),payments=sum(counts.values()),
                last=max(totals).isoformat())
