"""Household balance sheet in cents and monthly nominal projections."""
import json
import sqlite3
from datetime import date,timedelta
from flask import request,session,abort,redirect,render_template,flash
from imports import cents,day

EXCLUDED={'Raiffeisen Kind 1','Raiffeisen Kind 2','UBS Spar CA'}
OTHER=['Bargeld','Weitere Anlagen','Säule 3a A','Säule 3a B','Immobilie','Hypothek A','Hypothek B','Weitere Schulden']
DEBT=set(OTHER[-3:])
LOCKED=set(OTHER[2:5])
SCHEMA="""
create table if not exists positions(ac text,d text,v integer,source text,primary key(ac,d));
create table if not exists settings(id integer primary key, payload text);
"""

def capture(db,ac,rows,data,bank):
    balances=[r for r in rows if r[-1] is not None]
    if bank=='UBS':
        import csv
        meta={}
        for line in data.decode('latin1').splitlines():
            if line.startswith('Abschlussdatum;'):break
            fields=next(csv.reader([line],delimiter=';'))
            if len(fields)>1:meta[fields[0].strip().rstrip(':')]=fields[1].strip()
        if meta.get('Schlusssaldo') and meta.get('Bis'):
            balances=[(day(meta['Bis']),cents(meta['Schlusssaldo']))]
    if not balances:return False
    latest=max(x[0] for x in balances)
    candidates=[x for x in balances if x[0]==latest]
    if len(candidates)>1:
        def valid(rs):
            return all(a[-1]+b[1]==b[-1] for a,b in zip(rs,rs[1:]))
        orders=[seq for seq in (candidates,candidates[::-1]) if valid(seq)]
        if len({seq[-1][-1] for seq in orders})!=1:return False
        candidates=orders[0]
    db.execute("insert into positions values(?,?,?,'Import') on conflict(ac,d) do update set v=excluded.v where positions.source='Import'",(ac,latest,candidates[-1][-1]))
    return True

def snapshot(db,asof):
    current={}
    for ac,d,v,source in db.execute("""select * from positions where d<=?
            union all select 'VIAC '||p,d,v,'Depot' from vi where d<=? order by 2""",(asof,asof)):
        current[ac]=(d,v,source)
    totals=dict(cash=0,invest=0,locked=0,property=0,debt=0,excluded=0)
    for ac,(_,v,_) in current.items():
        k=('excluded' if ac in EXCLUDED else 'debt' if ac in DEBT else
           'property' if ac=='Immobilie' else 'locked' if ac in LOCKED else
           'invest' if ac in ('VIAC A','VIAC B','Weitere Anlagen') else 'cash')
        totals[k]+=v
    totals['free']=totals['cash']+totals['invest']
    totals['net']=totals['free']+totals['locked']+totals['property']-totals['debt']
    return current,totals

GROUPS=[
 ('Zeitraum und Annahmen',[('years','Planjahre',35),('delay','Monate bis PK-Beginn B',0),('rate','Nettorendite Anlagen % p.a.',0),('infl','Teuerung % p.a.',0),('reserve','Mindestreserve CHF',0)]),
 ('Einnahmen pro Monat in CHF',[('income','Laufende Renten und übrige Einnahmen',None),('wage','Zusätzlich bis PK-Beginn B',0),('after','Zusätzlich ab PK-Beginn B ohne PK',0)]),
 ('Kosten in CHF',[('living','Lebensunterhalt / Monat',None),('fixed','Fixkosten inkl. Zinsen / Monat',None),('tax','Steuern / Monat',None),('holiday','Ferien / Jahr',0),('extra','Weitere Kosten / Jahr',0)]),
 ('Pensionskasse B · zwei Alternativen',[('annuity','Monatsrente CHF',None),('capital','Kapital nach Bezugssteuer CHF',None)])]

def parse_plan(r):
    p={}
    for _,items in GROUPS:
        for key,label,_ in items:
            v=int(r[key]) if key in ('years','delay') else cents(r[key])
            low,high={'years':(1,60),'delay':(0,719),'rate':(-5000,3000),'infl':(0,2000)}.get(key,(0,10**13))
            if not low<=v<=high:raise ValueError(label)
            p[key]=v
    if p['delay']>=p['years']*12:raise ValueError('PK-Beginn ausserhalb der Projektion')
    p['start']=day(r['start']+'-01')
    return p

def month(start,i):
    y,m=divmod(start.year*12+start.month-1+i,12)
    return f'{m+1:02d}.{y}'

def project(p,t,capital=False):
    start=date.fromisoformat(p['start'])
    cash,invest=t['cash'],t['invest']
    rate=(1+p['rate']/10000)**(1/12)-1
    costs=p['living']+p['fixed']+p['tax']+(p['holiday']+p['extra'])/12
    points=[cash+invest]
    gap=reserve=None
    for i in range(p['years']*12):
        retired=i>=p['delay']
        if capital and i==p['delay']:cash+=p['capital']
        income=p['income']+(p['after']+(0 if capital else p['annuity']) if retired else p['wage'])
        flow=income-round(costs*(1+p['infl']/10000)**(i/12))
        if i==p['delay']: first=flow
        cash+=flow
        invest+=round(invest*rate)
        if cash<0:
            draw=min(invest,-cash)
            cash+=draw
            invest-=draw
        if cash+invest<p['reserve'] and reserve is None:reserve=month(start,i)
        if cash<0 and gap is None:gap=month(start,i)
        if (i+1)%12==0:points.append(cash+invest)
    return dict(points=points,gap=gap,reserve=reserve,flow=first,end=points[-1],label='Kapital' if capital else 'Rente')

def register(app,path,accounts):
    with sqlite3.connect(path) as db:db.executescript(SCHEMA)
    choices=accounts[:-1]+OTHER
    @app.route('/planung',methods=['GET','POST'])
    def planning():
        if not session.get('ok'):return redirect('/')
        with sqlite3.connect(path) as db:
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
            results=[project(p,opening,c) for c in (False,True)] if p and base else []
            vals=[v for s in results for v in s['points']]+[0]
            lo,hi=min(vals),max(vals)
            def y(v):return round(192-174*(v-lo)/max(1,hi-lo),2)
            for s in results:
                s['line']=' '.join(f'{12+696*i/p["years"]:.2f},{y(v)}' for i,v in enumerate(s['points']))
            nextmonth=(today.replace(day=28)+timedelta(days=4)).strftime('%Y-%m')
            return render_template('planning.html',choices=choices,excluded=EXCLUDED,groups=GROUPS,
                stale=any((cutoff-date.fromisoformat(v[0])).days>62 for a,v in base.items() if a not in EXCLUDED|LOCKED|DEBT),today=today,data=data,tot=tot,p=p,results=results,opening=opening,cutoff=cutoff,base=base,
                start=p.get('start',nextmonth)[:7],zero=y(0),month=month,origin=start)
