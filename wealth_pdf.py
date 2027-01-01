"""Read-only, dated household balance report; all money stored in cents."""
from calendar import monthrange
from datetime import date
from io import BytesIO
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Flowable, PageBreak

from planning import snapshot, position_category as category
from accounts import registry, excluded, reserve_accounts, locked_accounts

NAVY = colors.HexColor("#142C43")
TEAL = colors.HexColor("#147B77")
MUTED = colors.HexColor("#637587")
PALE = colors.HexColor("#EFF5F7")
WHITE = colors.white

def month_end(today, delta):
    y, m = divmod(today.year * 12 + today.month - 1 + delta, 12)
    return min(today, date(y, m + 1, monthrange(y, m + 1)[1]))

def report_data(db, today):
    reg, separate = registry(db), excluded(db)
    reserves=reserve_accounts(db); locked=locked_accounts(db)
    months = [month_end(today, i) for i in range(-5, 1)]
    points = []
    for cutoff in months:
        pos, totals = snapshot(db, cutoff.isoformat())
        categories = {a:category(a,separate,reserves,locked) for a in pos}
        scope = {a for a,k in categories.items() if k not in ('excluded',)}
        points.append(dict(cutoff=cutoff, pos=pos, totals=totals, scope=scope,
                           categories=categories,reserves=reserves,locked=locked))
    keys = set().union(*(p["pos"] for p in points[1:]))
    keys.update(a for a,r in reg.items() if r["bank"]!="Swisscard")
    groups = [(k,label,sorted((a for a in keys if category(a,separate,reserves,locked)==k),
                key=lambda a:(reg.get(a,{}).get("label",a).casefold(),a)))
              for k,label in [("cash","Bankkonten und Bargeld"),("invest","Freie Anlagen"),
                  ("reserve","Hypothekenreserve · zweckgebunden"),("locked","Gebundene Vorsorge"),("property","Immobilien"),
                  ("debt","Schulden (Abzug)"),("excluded","Separate Bankguthaben")]]
    return points, groups, {a:r["label"] for a,r in reg.items()}

def money(v, signed=False):
    """Swiss CHF presentation, exact integer cents, neutral zero."""
    if v is None: return "–"
    francs, cents = divmod(abs(v),100)
    sign = "-" if v < 0 else "+" if signed and v > 0 else ""
    return sign + format(francs,",d").replace(",", "’") + f".{cents:02d}"

def investment_history(db, today):
    """VIAC Invest cash flows, not historical market prices. Account scope is explicit."""
    reg, separate = registry(db), excluded(db)
    flows=[]
    if db.execute("select 1 from sqlite_master where type='table' and name='tx'").fetchone():
        for ac,d,v,t in db.execute("select ac,d,v,t from tx where d<=? and upper(t) like '%VIAC%'", (today.isoformat(),)):
            if ac not in separate and reg.get(ac,{}).get("bank") in ("UBS","Raiffeisen","ZKB") and re.search(r"\bVIAC\s+INVEST\s+AG\b",t,re.I):
                flows.append((date.fromisoformat(d),-v))
    records=[]
    for partner,d,v,g in db.execute("select p,d,v,g from vi where d<=? order by d",(today.isoformat(),)):
        if "VIAC "+partner not in separate:
            records.append((partner,date.fromisoformat(d),v,g))
    partners={r[0] for r in records}
    first=min([r[0] for r in flows]+[r[1] for r in records],default=today)
    start=max(month_end(today,-11).replace(day=1),min(month_end(today,-4).replace(day=1),first.replace(day=1)))
    months=[]
    for i in range(-11,1):
        cutoff=month_end(today,i)
        if cutoff<start:continue
        items=[v for d,v in flows if d<=cutoff]
        monthly=[v for d,v in flows if d.year==cutoff.year and d.month==cutoff.month and d<=cutoff]
        vals={}
        for partner,d,v,g in records:
            if d<=cutoff and d.year==cutoff.year and d.month==cutoff.month:
                vals[partner]=(v,g)
        complete=bool(partners) and set(vals)==partners
        months.append(dict(cutoff=cutoff, deposits=sum(items) if items else None,
                           monthly=sum(monthly) if monthly else None,
                           portfolio=sum(v for v,g in vals.values()) if complete else None,
                           gain=sum(g for v,g in vals.values()) if complete and all(g is not None for v,g in vals.values()) else None))
    return months


def build_pdf(db, today):
    return render_report(*report_data(db, today), today, investment_history(db,today))


def render_report(points, groups, labels, today, history=None):
    """Render the five-month report from already resolved dated snapshots."""
    visible = points[1:]
    latest = visible[-1]
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), leftMargin=31, rightMargin=31,
                            topMargin=40, bottomMargin=34, title="AJ Pension – Vermögensübersicht",
                            author="AJ Pension", allowSplitting=1)
    ink = colors.HexColor("#172D3C")
    grey = colors.HexColor("#526575")
    line = colors.HexColor("#CDD8DF")
    mint = colors.HexColor("#E5EFED")
    positive = colors.HexColor("#256649")
    negative = colors.HexColor("#A13D38")
    current_bg = colors.HexColor("#EFF5F8")
    gold = colors.HexColor("#B99B61")
    title = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=23, leading=28, textColor=ink)
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12, textColor=grey)
    small = ParagraphStyle("small", fontName="Helvetica", fontSize=9.3, leading=11, textColor=ink)
    cell = ParagraphStyle("cell", parent=small, alignment=TA_RIGHT)
    white = ParagraphStyle("white", parent=small, textColor=WHITE, fontName="Helvetica-Bold")
    group_style = ParagraphStyle("group", parent=small, textColor=TEAL, fontName="Helvetica-Bold")
    strong = ParagraphStyle("strong", parent=small, fontName="Helvetica-Bold")
    def p(txt, style=body): return Paragraph(str(txt), style)
    def e(txt): return escape(str(txt))
    def fmt(d): return d.strftime("%d.%m.%Y")
    def asset_scope(k,x):
        buckets={'financial_total':{'cash','invest','excluded','locked'},
                 'report_free':{'cash','invest','excluded'},
                 'free':{'cash','invest'},
                 'net':{'cash','invest','locked','reserve','property','debt'}}
        return {a for a,c in x["categories"].items() if c in buckets.get(k,{k})}
    def known(k,x):
        return bool(asset_scope(k,x))
    def value(k,x=latest):
        return x["totals"][k] if known(k,x) else None
    def amount_cell(v, signed=False, bold=False):
        col = negative if v is not None and v < 0 else positive if signed and v is not None and v > 0 else grey if v is None else ink
        return p(f'<font color="{col.hexval()}">{("<b>" if bold else "")+e(money(v,signed))+("</b>" if bold else "")}</font>',cell)
    def shown(k,v):
        return -v if k=="debt" and v is not None else v
    def balance(v, cutoff, k="cash", bold=False):
        if v is None: return p("–",cell)
        d,amount,_=v
        old=(cutoff-date.fromisoformat(d)).days>62
        note=fmt(date.fromisoformat(d)) + (" *" if old else "")
        value=shown(k,amount)
        color="#A13D38" if value<0 else "#172D3C"
        date_color="#946A30" if old else "#526575"
        val=e(money(value))
        if bold:val="<b>"+val+"</b>"
        return p(f"<font color='{color}'>{val}</font><br/><font color='{date_color}' size='7.5'>{note}</font>",cell)
    width=doc.width-12
    widths=[185]+[(width-185)/5]*5
    headers=[p("Position | CHF",white)]+[p(fmt(x["cutoff"]),ParagraphStyle("datehead",parent=white,alignment=TA_RIGHT)) for x in visible]
    def table(rows, compact=False, group_rows=(), emphasis=(), subtotal=(), col_widths=None, current_col=-1):
        t=Table(rows,colWidths=col_widths or widths,repeatRows=1,hAlign="LEFT")
        cmds=[("VALIGN",(0,0),(-1,-1),"MIDDLE"),
              ("TOPPADDING",(0,0),(-1,-1),1.0 if compact else 3),
              ("BOTTOMPADDING",(0,0),(-1,-1),1.0 if compact else 3),
              ("LEFTPADDING",(0,0),(-1,-1),8),("RIGHTPADDING",(0,0),(-1,-1),8),
              ("LINEBELOW",(0,0),(-1,-1),.35,line),
              ("ROWBACKGROUNDS",(0,1),(-1,-1),[WHITE,colors.HexColor("#F7F9FA")]),
              ("BACKGROUND",(current_col,1),(current_col,-1),current_bg),
              ("BACKGROUND",(0,0),(-1,0),NAVY),
              ("BACKGROUND",(current_col,0),(current_col,0),TEAL),
              ("TOPPADDING",(0,0),(-1,0),6),("BOTTOMPADDING",(0,0),(-1,0),6)]
        for n in group_rows:
            cmds += [("BACKGROUND",(0,n),(-1,n),mint),("LINEABOVE",(0,n),(-1,n),.5,line),
                     ("TOPPADDING",(0,n),(-1,n),3 if compact else 4),("BOTTOMPADDING",(0,n),(-1,n),3 if compact else 4),
                     ("NOSPLIT",(0,n),(-1,n+1))]
        for n in subtotal:
            cmds += [("BACKGROUND",(0,n),(-1,n),colors.HexColor("#EAF0F4")),("LINEABOVE",(0,n),(-1,n),.6,line)]
        for n in emphasis:
            cmds += [("BACKGROUND",(0,n),(-1,n),mint),("LINEABOVE",(0,n),(-1,n),.85,TEAL),("LINEBELOW",(0,n),(-1,n),.65,TEAL)]
        t.setStyle(TableStyle(cmds)); return t

    class Overview(Flowable):
        def __init__(self):
            Flowable.__init__(self); self.width=width; self.height=215
        def draw(self):
            c=self.canv; w=self.width
            def txt(x,y,s,size=10,color=ink,bold=False,right=False):
                c.setFillColor(color); c.setFont("Helvetica-Bold" if bold else "Helvetica",size)
                (c.drawRightString if right else c.drawString)(x,y,str(s))
            def rounded(x,y,w,h,fill):
                c.setFillColor(fill); c.roundRect(x,y,w,h,8,fill=1,stroke=0)
            # Equally prominent financial wealth and free financial wealth.
            for i,(label,k,col) in enumerate([
                ("GESAMTVERMÖGEN","financial_total",NAVY),("FREIES VERMÖGEN","report_free",TEAL)]):
                x=i*(w/2+4)
                rounded(x,148,w/2-4,67,col)
                txt(x+15,198,label,10,WHITE,True)
                txt(x+15,174,"CHF "+money(value(k)),25,WHITE,True)
                txt(x+15,157,"Ohne Hypothekenreserve" if i==0 else "Inkl. separate Guthaben, ohne 3a",8,WHITE)
            # Two analytical cards.
            chart_w=w*.58-6; ax=chart_w+12; aw=w-ax
            rounded(0,0,chart_w,138,PALE); rounded(ax,0,aw,138,PALE)
            txt(13,120,"Freie Bankguthaben im Zeitverlauf",12,ink,True)
            txt(13,107,"Achse Tsd. CHF · Punktwerte in CHF",8,grey)
            vals=[value("cash",x) for x in visible]; present=[v/100000 for v in vals if v is not None]
            left=56; right=chart_w-26; bottom=24; top=86
            if present:
                lo=min(present); hi=max(present); pad=max((hi-lo)*.15,abs(hi)*.025,1)
                lo-=pad; hi+=pad
                for j in range(3):
                    y=bottom+j*(top-bottom)/2; amount=lo+(hi-lo)*j/2
                    c.setStrokeColor(line); c.setLineWidth(.5); c.line(left,y,right,y)
                    txt(left-5,y-3,f"{amount:,.0f}".replace(",","’"),8,grey,right=True)
                coords=[]
                for i,(x,v) in enumerate(zip(visible,vals)):
                    xx=left+(right-left)*i/max(len(vals)-1,1)
                    txt(xx-12,9,x["cutoff"].strftime("%m/%y"),8,grey)
                    coords.append(None if v is None else (xx,bottom+(v/100000-lo)/(hi-lo)*(top-bottom)))
                c.setLineWidth(2); c.setStrokeColor(TEAL)
                for a,b in zip(coords,coords[1:]):
                    if a and b:c.line(*a,*b)
                for xy,v in zip(coords,vals):
                    if xy:
                        xx,yy=xy; c.setFillColor(TEAL);c.circle(xx,yy,3,fill=1,stroke=0)
                        label=f"{v/100:,.0f}".replace(",","’")
                        tw=c.stringWidth(label,"Helvetica-Bold",8)
                        tx=min(chart_w-5-tw,max(5,xx-tw/2))
                        c.setFillColor(PALE);c.rect(tx-1,yy+5,tw+2,10,fill=1,stroke=0)
                        txt(tx,yy+7,label,8,TEAL,True)
            else: txt(15,60,"Keine erfassten Bankguthaben.",10,grey)
            txt(ax+13,120,"Vermögensaufteilung",12,ink,True)
            txt(ax+13,107,"Gesamtvermögen · ohne Hypothekenreserve",8,grey)
            parts=[("Bankguthaben","cash",NAVY),("Freie Anlagen","invest",TEAL),
                   ("Separate Guthaben","excluded",colors.HexColor("#809BAB")),("Gebundene Vorsorge","locked",gold)]
            parts=[(label,k,col,value(k)) for label,k,col in parts if value(k) is not None]
            denom=sum(v for _,_,_,v in parts if v>0)
            cursor=ax+13; bw=aw-26
            if denom:
                for _,_,col,v in parts:
                    if v<=0:continue
                    seg=bw*v/denom;c.setFillColor(col);c.rect(cursor,88,seg,10,fill=1,stroke=0);cursor+=seg
            for i,(label,k,col,v) in enumerate(parts):
                y=70-i*15; c.setFillColor(col);c.roundRect(ax+13,y-1,8,8,2,fill=1,stroke=0)
                txt(ax+27,y,label,9,ink)
                txt(ax+aw-63,y,money(v),9,ink,True,True)
                txt(ax+aw-13,y,f"{max(0,v)/denom*100:.2f} %" if denom else "–",8,grey,False,True)
            if not parts:txt(ax+13,62,"Keine erfassten Werte.",10,grey)

    story=[p("Vermögensübersicht",title),
           p(f"Berichtszeitraum {fmt(visible[0]['cutoff'])} – {fmt(today)}  |  Alle Beträge in CHF",body),
           Spacer(1,9),Overview(),Spacer(1,10),
           p("<b>Monatliche Vermögensbilanz</b>",ParagraphStyle("sec",parent=small,fontSize=12,leading=15)),Spacer(1,5)]
    summary=[headers]
    for k,l in [("cash","Bankkonten / Bargeld"),("invest","Freie Anlagen"),
                ("excluded","Separate Bankguthaben"),("report_free","Freies Vermögen"),
                ("locked","Gebundene Vorsorge"),("financial_total","Gesamtvermögen"),
                ("reserve","Hypothekenreserve (separat)"),("free","Davon frei für den Haushalt")]:
        summary.append([p(l,strong if k in ("report_free","financial_total") else small)]+[amount_cell(shown(k,value(k,x)),bold=k in ("report_free","financial_total") or x is latest) for x in visible])
    for k,label in [("financial_total","Δ Gesamtvermögen"),("report_free","Δ Freies Vermögen")]:
        changes=[]
        for prev,cur in zip(points,visible):
            before,after=asset_scope(k,prev),asset_scope(k,cur)
            changes.append(p("n. v. / Datenbasis",cell) if not before or before!=after else amount_cell(cur["totals"][k]-prev["totals"][k],signed=True,bold=cur is latest))
        summary.append([p(label,strong)]+changes)
    story += [table(summary,compact=True,subtotal=(4,),emphasis=(6,)),Spacer(1,5),
              p("Gesamtvermögen = freies Vermögen + gebundene Vorsorge. Freies Vermögen umfasst Bankguthaben und freie Anlagen inkl. separat geführter Guthaben (z. B. Christon). Hypothekenreserve, Immobilien und Schulden sind nicht Teil dieser Finanzvermögenskennzahlen. Haushaltsbudget und Pensionssimulation schliessen separate Guthaben weiterhin aus. – = fehlende Werte; Δ nur bei gleicher Positionsmenge. Der laufende Monat ist vorläufig.",body)]
    # Separate analytical page: recorded balances and invested cash flows are
    # deliberately different series, so deposits never masquerade as market gains.
    history=history or []
    by_month={x["cutoff"].strftime("%Y-%m"):x for x in history}
    def capital_basis(x):
        h=by_month.get(x["cutoff"].strftime("%Y-%m"),{})
        d=h.get("deposits")
        b=value("cash",x)
        return b+d if b is not None and d is not None else None
    # All series share a CHF axis and a common calendar. The VIAC detail uses
    # a separate proportional bar inside the graphic to make the small gain visible.
    def viac_breakdown(h):
        market=h.get("portfolio")
        reported=h.get("gain")
        paid=h.get("deposits")
        if market is not None and reported is not None:
            return market-reported,reported,True
        if market is not None and paid is not None:
            return paid,market-paid,False
        return None,None,False

    class Trends(Flowable):
        def __init__(self):
            Flowable.__init__(self);self.width=width;self.height=310
        def draw(self):
            c=self.canv; w=self.width
            def txt(x,y,s,size=9,color=ink,bold=False,align="left"):
                c.setFillColor(color);c.setFont("Helvetica-Bold" if bold else "Helvetica",size)
                {"left":c.drawString,"right":c.drawRightString,"center":c.drawCentredString}[align](x,y,str(s))
            c.setFillColor(PALE);c.roundRect(0,0,w,310,8,fill=1,stroke=0)
            txt(14,291,"Gesamtvermögen, Bankguthaben und freie Anlagen",13,ink,True)
            txt(14,276,"Achse Tsd. CHF · Punktwerte in CHF (gerundet) · identische Punkte gemeinsam",8,grey)
            dates=sorted(set(x["cutoff"] for x in visible)|set(x["cutoff"] for x in history))
            vp={x["cutoff"]:x for x in visible}
            hp={x["cutoff"]:x for x in history}
            cash_scopes=[{a for a in vp[d]["scope"] if category(a,set(),vp[d].get("reserves",()),vp[d].get("locked",()))=="cash"} if d in vp else None for d in dates]
            blue=colors.HexColor("#597F9D")
            orange=colors.HexColor("#BA7E31")
            series=[
               ("Gesamtvermögen",NAVY,[value("financial_total",vp[d]) if d in vp else None for d in dates],[asset_scope("financial_total",vp[d]) if d in vp else None for d in dates],False),
               ("Freies Vermögen",colors.HexColor("#895C9B"),[value("report_free",vp[d]) if d in vp else None for d in dates],[asset_scope("report_free",vp[d]) if d in vp else None for d in dates],False),
               ("Bank + VIAC-Nettozahlungen",blue,[capital_basis(vp[d]) if d in vp else None for d in dates],cash_scopes,True),
               ("Bankguthaben",grey,[value("cash",vp[d]) if d in vp else None for d in dates],cash_scopes,False),
               ("VIAC-Nettozahlungen kumuliert",TEAL,[hp.get(d,{}).get("deposits") for d in dates],None,False),
               ("VIAC-Depotwert erfasst",orange,[hp.get(d,{}).get("portfolio") for d in dates],None,False)]
            chart_w=w*.72
            left=44; right=chart_w-15; bottom=82; top=258
            vals=[v/100000 for _,_,vs,_,_ in series for v in vs if v is not None]
            if vals:
                lo=min(0,min(vals));hi=max(0,max(vals));hi+=max(hi-lo,1)*.08
                for j in range(5):
                    y=bottom+(top-bottom)*j/4
                    c.setStrokeColor(line);c.setLineWidth(.5);c.line(left,y,right,y)
                    txt(left-5,y-3,f"{lo+(hi-lo)*j/4:,.0f}".replace(",","’"),8,grey,align="right")
                xs=[left+(right-left)*i/max(len(dates)-1,1) for i in range(len(dates))]
                for xx,d in zip(xs,dates):txt(xx,bottom-15,d.strftime("%m/%y"),7.5,grey,align="center")
                point_labels=[{} for _ in dates]
                for name,col,vs,scopes,dashed in series:
                    coords=[None if v is None else (xx,bottom+(v/100000-lo)/(hi-lo)*(top-bottom)) for xx,v in zip(xs,vs)]
                    c.setStrokeColor(col);c.setLineWidth(1.9)
                    if dashed:c.setDash(4,3)
                    for i,(a,b) in enumerate(zip(coords,coords[1:])):
                        if a and b and (scopes is None or scopes[i]==scopes[i+1]):c.line(*a,*b)
                    c.setDash()
                    for i,(xy,v) in enumerate(zip(coords,vs)):
                        if xy:
                            c.setFillColor(col);c.circle(*xy,2.8,fill=1,stroke=0)
                            if v in point_labels[i]:
                                point_labels[i][v]=(xy,ink)
                            else:point_labels[i][v]=(xy,col)
                # Keep labels legible when series are close; use short leaders
                # and a shared label for coincident values.
                for bucket in point_labels:
                    ordered=sorted(bucket.items(),key=lambda item:item[1][0][1])
                    locations=[]
                    for v,((xx,yy),col) in ordered:
                        ly=max(bottom+5,yy+5,locations[-1][0]+10 if locations else bottom+5)
                        locations.append([ly,v,xx,yy,col])
                    ceiling=top+4
                    if locations and locations[-1][0]>ceiling:
                        for i in range(len(locations)-1,-1,-1):
                            locations[i][0]=min(locations[i][0],ceiling)
                            ceiling=locations[i][0]-10
                    for ly,v,xx,yy,col in locations:
                        label=f"{v/100:,.0f}".replace(",","’")
                        tw=c.stringWidth(label,"Helvetica-Bold",7)
                        tx=max(4,min(chart_w-4-tw,xx-tw/2))
                        if abs(ly-yy)>10:
                            c.setStrokeColor(col);c.setLineWidth(.55);c.line(xx,yy,tx+tw/2,ly-1)
                        c.setFillColor(PALE);c.rect(tx-1,ly-1,tw+2,9,fill=1,stroke=0)
                        txt(tx,ly,label,7,col,True)
            else:txt(18,170,"Keine Werte erfasst.",10,grey)
            for i,(name,col,vs,_,_) in enumerate(series):
                ly=57-i*9
                c.setFillColor(col);c.roundRect(14,ly-1,8,8,2,fill=1,stroke=0)
                txt(27,ly,name,8,ink)
                observed=[(d,v) for d,v in zip(dates,vs) if v is not None]
                if observed:
                    d,v=observed[-1];txt(chart_w-16,ly,money(v)+" ("+d.strftime("%m/%y")+")",8,ink,True,align="right")
                else:txt(chart_w-16,ly,"Keine Werte",8,grey,align="right")
            # Current investment breakdown. Only reported gains are labelled as gain.
            x=chart_w+2; aw=w-x-12
            c.setStrokeColor(line);c.line(x,15,x,260)
            x+=12;aw-=12
            h=history[-1] if history else {}
            basis,gain,reported=viac_breakdown(h);market=h.get("portfolio")
            txt(x,249,"VIAC aktuell",12,ink,True)
            txt(x,235,h.get("cutoff",today).strftime("%d.%m.%Y"),8,grey)
            txt(x,211,money(market),17,ink,True)
            txt(x,198,"Depotwert CHF",8,grey)
            if basis is not None and gain is not None:
                if basis>0 and market is not None:
                    # Positive gains extend capital; losses are marked separately.
                    denom=max(basis,market)
                    c.setFillColor(TEAL);c.roundRect(x,177,aw,10,3,fill=1,stroke=0)
                    if gain>=0 and denom>0:
                        c.setFillColor(colors.HexColor("#77AD87"));c.rect(x+aw*basis/denom,177,aw*gain/denom,10,fill=1,stroke=0)
                    elif gain<0:
                        c.setFillColor(colors.HexColor("#B96764"));c.rect(x+aw*max(0,market)/denom,177,aw*(1-max(0,market)/denom),10,fill=1,stroke=0)
                txt(x,159,"Investiertes Kapital" if reported else "Importierte Nettozahlungen",9,grey)
                txt(x,142,money(basis),14,TEAL,True)
                gaincol=colors.HexColor("#256E4B") if gain>=0 else colors.HexColor("#A44843")
                txt(x,120,"Gewinn / Verlust (VIAC)" if reported else "Differenz zum Depotwert",9,grey)
                txt(x,101,money(gain,True),14,gaincol,True)
                if basis>0:
                    pct=f"{gain/basis*100:+.2f} %" if gain else "0.00 %"
                    txt(x,83,pct,12,gaincol,True)
                    txt(x,69,"Gewinn / Kapital (einfach)" if reported else "Differenz / Nettozahlungen",8,grey)
                    txt(x,55,"Keine zeitgewichtete Rendite",7.5,grey)
            else:
                txt(x,162,"Keine vollständigen Daten",9,grey)
                txt(x,147,"für Kapital und Wertzuwachs.",8,grey)
    story += [PageBreak(),p("Vermögensentwicklung",title),
              p("Kapitalaufbau durch regelmässige Einzahlungen und tatsächlich erfasste Depotwerte.",body),Spacer(1,10),Trends(),Spacer(1,8)]
    # Avoid repeating the VIAC KPI inset: report the five monthly cash flows.
    monthly=[headers]
    monthly.append([p("VIAC-Nettozahlungen / Monat",strong)]+[amount_cell(by_month.get(x["cutoff"].strftime("%Y-%m"),{}).get("monthly"),signed=True,bold=x is latest) for x in visible])
    monthly.append([p("VIAC-Nettozahlungen kumuliert",strong)]+[amount_cell(by_month.get(x["cutoff"].strftime("%Y-%m"),{}).get("deposits"),bold=True) for x in visible])
    story += [table(monthly,compact=True,subtotal=(2,)),Spacer(1,7),
              p("<b>Lesart:</b> Bank + VIAC-Nettozahlungen ist eine Kapitalbasis aus importierten Zahlungen, kein historischer Marktwert und kein vollständiges Nettovermögen. Linien bei veränderter Positionsmenge unterbrochen. VIAC-Depotwerte nur bei erfassten Ständen aller bekannten Portfolios. Gewinn / Kapital ist eine einfache Quote, keine zeitgewichtete Rendite. Eine Differenz zu Nettozahlungen ist kein Renditenachweis.",body),
              Spacer(1,4),p("Nettozahlungen = Belastungen minus Gutschriften mit Buchungstext VIAC Invest AG auf einbezogenen Bankkonten. Andere Anlagen und Säule 3a sind hierin nicht enthalten. Fehlende Import- oder Depotdaten werden nicht geschätzt.",body)]
    story += [PageBreak(),p("Konten & Anlagen",title),
              p("Monatliche Salden je Position · unter jedem Betrag steht das tatsächliche Saldodatum.",body),Spacer(1,9)]
    detail_widths=[158]+[(width-158)/6]*6
    detail_headers=headers+[p("Δ Vormonat",ParagraphStyle("deltahead",parent=white,alignment=TA_RIGHT))]
    rows=[detail_headers]; group_rows=[]
    def group_value(k,keys,x):
        vals=[x["pos"][a][1] for a in keys if a in x["pos"]]
        return shown(k,sum(vals)) if vals else None
    def change(k,a):
        previous=visible[-2]["pos"].get(a);current=latest["pos"].get(a)
        if not previous or not current or previous[0]==current[0]:return None
        return shown(k,current[1])-shown(k,previous[1])
    for k,label,keys in groups:
        if not keys:continue
        prior={a for a in keys if a in visible[-2]["pos"]}
        now={a for a in keys if a in latest["pos"]}
        diffs=[change(k,a) for a in now]
        subtotal_delta=sum(diffs) if now and now==prior and all(d is not None for d in diffs) else None
        group_rows.append(len(rows))
        rows.append([p(e(label),group_style)]+[amount_cell(group_value(k,keys,x),bold=True) for x in visible]+[amount_cell(subtotal_delta,signed=True,bold=True)])
        for a in keys:
            rows.append([p(e(labels.get(a,a)),small)]+[balance(x["pos"].get(a),x["cutoff"],k,x is latest) for x in visible]+[amount_cell(change(k,a),signed=True)])
    story += [table(rows,compact=True,group_rows=group_rows,col_widths=detail_widths,current_col=-2),Spacer(1,7),
              p("* Saldodaten älter als 62 Tage. Δ = Veränderung zum Vormonat nur bei neuem Saldodatum; Gruppendifferenz nur bei durchgehend vergleichbaren Positionen. – = fehlende oder nicht vergleichbare Werte, nicht CHF 0.00. Separate Bankguthaben zählen zum ausgewiesenen freien Vermögen; Kreditkarten und Hypothekenreserve zählen nicht zu den beiden Vermögenstotals.",body)]
    def footer(canvas,doc):
        w,h=landscape(A4);canvas.setStrokeColor(TEAL);canvas.setLineWidth(1.2);canvas.line(31,h-29,w-31,h-29)
        canvas.setFillColor(ink);canvas.setFont("Helvetica-Bold",9);canvas.drawString(31,h-20,"AJ PENSION")
        canvas.setFillColor(grey);canvas.setFont("Helvetica",8);canvas.drawRightString(w-31,h-20,"PRIVATE WEALTH  |  STICHTAG  "+fmt(today)+"  |  CHF")
        canvas.setStrokeColor(line);canvas.line(31,28,w-31,28)
        canvas.drawString(31,16,"Vertraulich · Private Finanzübersicht");canvas.drawRightString(w-31,16,f"Seite {doc.page}")
    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return buffer.getvalue()
