"""Household balance sheet in cents and monthly nominal projections."""
import json
import sqlite3
from datetime import date,timedelta
from flask import request,session,abort,redirect,render_template,flash
from imports import cents,day,csv_meta,decode
from accounts import registry,excluded,reserve_accounts,locked_accounts
from investment_plans import SCHEMA as INVESTMENT_SCHEMA, read_plans, monthly_transfers

EXCLUDED={'Raiffeisen Kind 1','Raiffeisen Kind 2','UBS Spar CA'}
OTHER=['Bargeld','Weitere Anlagen','Säule 3a A','Säule 3a B','Immobilie','Hypothek A','Hypothek B','Weitere Schulden']
DEBT=set(OTHER[-3:])
LOCKED=set(OTHER[2:5])
SCHEMA="""
create table if not exists positions(ac text,d text,v integer,source text,primary key(ac,d));
create table if not exists settings(id integer primary key, payload text);
""" + INVESTMENT_SCHEMA

def capture(db,ac,rows,data,bank):
    by_day={}
    for r in rows:
        if r[-1] is not None: by_day.setdefault(r[0],[]).append(r)
    saved=False
    for d,group in by_day.items():
        def valid(rs):
            return all(a[-1]+b[1]==b[-1] for a,b in zip(rs,rs[1:]))
        ends={seq[-1][-1] for seq in (group,group[::-1]) if valid(seq)}
        if len(ends)==1:
            db.execute("insert into positions values(?,?,?,'Import') on conflict(ac,d) do update set v=excluded.v where positions.source='Import'",(ac,d,ends.pop()))
            saved=True
    if bank=='UBS':
        meta=csv_meta(decode(data))
        if meta.get('Schlusssaldo') and meta.get('Bis'):
            db.execute("insert into positions values(?,?,?,'Import') on conflict(ac,d) do update set v=excluded.v where positions.source='Import'",(ac,day(meta['Bis']),cents(meta['Schlusssaldo'])))
            saved=True
        if meta.get('Anfangssaldo') and meta.get('Von'):
            d=(date.fromisoformat(day(meta['Von']))-timedelta(days=1)).isoformat()
            db.execute("insert or ignore into positions values(?,?,?,'Import')",(ac,d,cents(meta['Anfangssaldo'])))
    return saved

def position_category(ac, separate, reserves=(), locked=()):
    if ac in separate: return 'excluded'
    if ac in reserves: return 'reserve'
    if ac in DEBT: return 'debt'
    if ac=='Immobilie': return 'property'
    if ac in LOCKED or ac in locked: return 'locked'
    if ac in ('VIAC A','VIAC B','Weitere Anlagen'): return 'invest'
    return 'cash'

def snapshot(db,asof):
    current={}
    for ac,d,v,source in db.execute("""select * from positions where d<=?
            union all select 'VIAC '||p,d,v,'Depot' from vi where d<=? order by 2""",(asof,asof)):
        current[ac]=(d,v,source)
    reg=registry(db) if db.execute("select 1 from sqlite_master where name='account_registry'").fetchone() else {}
    # Credit-card statements are cash flows, not bank balances.
    current={ac:v for ac,v in current.items() if reg.get(ac,{}).get('bank')!='Swisscard'}
    separate=excluded(db); reserves=reserve_accounts(db); locked=locked_accounts(db)
    totals=dict(cash=0,invest=0,locked=0,property=0,debt=0,excluded=0,reserve=0)
    for ac,(_,v,_) in current.items():
        totals[position_category(ac,separate,reserves,locked)]+=v
    # Household-only amounts remain the basis for budgeting and pension scenarios.
    totals['free']=totals['cash']+totals['invest']
    totals['net']=totals['free']+totals['reserve']+totals['locked']+totals['property']-totals['debt']
    # Reporting perimeter includes separately held bank balances (e.g. Christon).
    # Mortgage reserve, property and debt are not part of the financial-asset total.
    totals['report_free']=totals['free']+totals['excluded']
    totals['financial_total']=totals['report_free']+totals['locked']
    return current,totals

GROUPS=[
 ('Zeitraum und Annahmen',[('years','Planjahre',35),('delay','Monate bis PK-Beginn B',0),('rate','Nettorendite Anlagen % p.a.',0),('infl','Teuerung % p.a.',0),('reserve','Mindestreserve CHF',0)]),
 ('Einnahmen pro Monat in CHF',[('income','Laufende Renten und übrige Einnahmen',None),('wage','Zusätzlich bis PK-Beginn B',0),('after','Zusätzlich ab PK-Beginn B ohne PK',0)]),
 ('Kosten in CHF',[('living','Lebensunterhalt / Monat',None),('fixed','Fixkosten inkl. Zinsen / Monat',None),('tax','Steuern / Monat',None),('holiday','Ferien / Jahr',0),('extra','Weitere Kosten / Jahr',0)]),
 ('Pensionskasse B · drei Alternativen',[('annuity','Monatsrente CHF',None),('ahv13_base','Teil der zusätzlichen Rente B, der 13. AHV berechtigt (monatlich CHF, Schätzung)',0),('capital','Kapital nach Bezugssteuer CHF',None)])]

def parse_plan(r):
    p={}
    for _,items in GROUPS:
        for key,label,_ in items:
            v=int(r[key]) if key in ('years','delay') else cents(r.get(key,'0') if key=='ahv13_base' else r[key])
            low,high={'years':(1,60),'delay':(0,719),'rate':(-5000,3000),'infl':(0,2000)}.get(key,(0,10**13))
            if not low<=v<=high:raise ValueError(label)
            p[key]=v
    if p['delay']>=p['years']*12:raise ValueError('PK-Beginn ausserhalb der Projektion')
    p['start']=day(r['start']+'-01')
    p['sync_forecast']=bool(r.get('sync_forecast'))
    if p['ahv13_base']>p['after']:raise ValueError('13. AHV Basis über Zusatzrente')
    return p

def month(start,i):
    y,m=divmod(start.year*12+start.month-1+i,12)
    return f'{m+1:02d}.{y}'

def extra_ahv(p,i):
    if i<p['delay']:return 0
    start=date.fromisoformat(p['start']); now=month(start,i)
    if now[:2]!='12':return 0
    # Estimated December supplement: eligible monthly AHV for months of entitlement.
    # Round to full CHF; other retirement benefits are not included in the basis.
    months=min(12,i-p['delay']+1)
    return (p.get('ahv13_base',0)*months+600)//1200*100

def retirement_entries(p):
    """Generated, read-only pension income for the selected annuity case."""
    if not p or not p.get('sync_forecast'): return []
    first=month(date.fromisoformat(p['start']),p['delay'])
    first=first[3:]+'-'+first[:2]
    rows=[dict(id=-i,label=label,kind='Einkommen',amount=p[key],first=first,
                 last='9900-12',step=1,source='retirement')
            for i,(key,label) in enumerate([('after','Partner B · AHV / weitere Rente gemäss Pensionsplanung'),
                ('annuity','Partner B · Pensionskassenrente gemäss Pensionsplanung')],1) if p[key]>0]
    if p.get('ahv13_base',0)>0:
        i=p['delay']+12-int(first[5:7]); year=int(first[:4]); first_dec=f'{year}-12'
        for j,(a,b,v) in enumerate([(first_dec,first_dec,extra_ahv(p,i)),(f'{year+1}-12','9900-12',extra_ahv(p,i+12))],3):
            if v>0: rows.append(dict(id=-j,label='Partner B · 13. AHV (Schätzung)',kind='Einkommen',amount=v,first=a,last=b,step=12,source='retirement'))
    return rows

def project(p,t,capital=False,investment_schedule=None,budget=None):
    share=float(capital)
    if share not in (0,0.5,1):raise ValueError('Unbekannter Kapitalanteil')
    start=date.fromisoformat(p['start'])
    cash,invest=t['cash'],t['invest']
    rate=(1+p['rate']/10000)**(1/12)-1
    costs=p['living']+p['fixed']+p['tax']+(p['holiday']+p['extra'])/12
    points=[cash+invest]
    gap=reserve=None
    for i in range(p['years']*12):
        retired=i>=p['delay']
        if share and i==p['delay']:cash+=round(p['capital']*share)
        key=month(start,i)
        mm=key[3:]+'-'+key[:2]
        # When linked, use the same month-specific base budget as the Forecast.
        # The scenario adds only B's appropriate post-retirement benefit.
        b=(budget or {}).get(mm)
        if b is None:
            income=p['income']+(p['wage'] if not retired else 0)
            monthly_costs,repay=costs,0
        else:
            income,monthly_costs,repay=b['plan_income'],b['costs'],b['repay']
        if retired: income+=p['after']+round(p['annuity']*(1-share))+extra_ahv(p,i)
        flow=income-round(monthly_costs*(1+p['infl']/10000)**(i/12))-repay-(b or {}).get('locked_contribution',0)
        if i==p['delay']: first=flow
        cash+=flow
        invest+=round(invest*rate)
        # Apply planned transfers after the household cashflow, without borrowing
        # or reinvesting money drawn to cover a spending deficit.
        requested=sum((investment_schedule or {}).get(mm,{}).values())
        transfer=min(max(0,cash),requested)
        cash-=transfer
        invest+=transfer
        if cash<0:
            draw=min(invest,-cash)
            cash+=draw
            invest-=draw
        if cash+invest<p['reserve'] and reserve is None:reserve=month(start,i)
        if cash<0 and gap is None:gap=month(start,i)
        if (i+1)%12==0:points.append(cash+invest)
    return dict(points=points,gap=gap,reserve=reserve,flow=first,end=points[-1],label={0:'Rente',1:'Kapital',0.5:'50/50'}[share])

def register(app,path):
    with sqlite3.connect(path) as db:db.executescript(SCHEMA)
    @app.route('/planung',methods=['GET','POST'])
    def planning():
        if not session.get('ok'):return redirect('/')
        with sqlite3.connect(path) as db:
            reg=registry(db)
            choices=[a for a,r in reg.items() if r['bank']!='Swisscard']+OTHER
            sep=excluded(db); reserves=reserve_accounts(db); locked=locked_accounts(db)
            labels={a:r['label'] for a,r in reg.items()}
            if request.method=='POST':
                r=request.form
                if not session.get('csrf') or r.get('csrf')!=session['csrf']:abort(403)
                try:
                    if r['action']=='asset':
                        ac=r['account']
                        if ac not in choices:abort(400)
                        v=cents(r['amount'])
                        if v<0 and ac in OTHER:raise ValueError()
                        db.execute("insert or replace into positions values(?,?,?,'Manuell')",(ac,day(r['date']),v))
                        flash('Stichtagswert gespeichert.')
                    elif r['action']=='plan':
                        p=parse_plan(r)
                        db.execute('insert or replace into settings values(1,?)',(json.dumps(p),))
                        flash('Projektion aktualisiert.')
                    else:abort(400)
                except (ValueError,ArithmeticError,OverflowError):
                    flash('Eingaben prüfen. Die bisherige Planung bleibt erhalten.')
                return redirect('/planung'+('#vergleich' if r['action']=='plan' else ''))
            row=db.execute('select payload from settings where id=1').fetchone()
            p=json.loads(row[0]) if row else {}
            today=date.today()
            data,tot=snapshot(db,today.isoformat())
            start=date.fromisoformat(p['start']) if p else today.replace(day=1)
            cutoff=min(today,start-timedelta(days=1))
            base,opening=snapshot(db,cutoff.isoformat())
            investment_plans=read_plans(db)
            investment_schedule=monthly_transfers(investment_plans)
            from finance import linked_budget
            budget=linked_budget(db,p,data) if p and p.get('sync_forecast') else None
            results=[project(p,opening,c,investment_schedule,budget) for c in (False,True,0.5)] if p and base else []
            vals=[v for s in results for v in s['points']]+[0]
            lo,hi=min(vals),max(vals)
            def y(v):return round(192-174*(v-lo)/max(1,hi-lo),2)
            for s in results:
                s['color']={'Rente':'var(--green)','Kapital':'var(--orange)','50/50':'#5979BA'}[s['label']]
                s['dash']={'Rente':'none','Kapital':'10 6','50/50':'3 5'}[s['label']]
                s['line']=' '.join(f'{12+696*i/p["years"]:.2f},{y(v)}' for i,v in enumerate(s['points']))
            nextmonth=(today.replace(day=28)+timedelta(days=4)).strftime('%Y-%m')
            return render_template('planning.html',choices=choices,excluded=sep,reserves=reserves,locked_accounts=locked,labels=labels,groups=GROUPS,
                stale=any((cutoff-date.fromisoformat(v[0])).days>62 for a,v in base.items() if a not in sep|reserves|LOCKED|DEBT|locked),today=today,data=data,tot=tot,p=p,results=results,opening=opening,cutoff=cutoff,base=base,
                start=p.get('start',nextmonth)[:7],zero=y(0),month=month,origin=start,investment_plans=investment_plans)
