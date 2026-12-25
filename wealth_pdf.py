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

from planning import snapshot, DEBT, LOCKED
from accounts import registry, excluded

NAVY = colors.HexColor("#142C43")
TEAL = colors.HexColor("#147B77")
MUTED = colors.HexColor("#637587")
PALE = colors.HexColor("#EFF5F7")
WHITE = colors.white

def month_end(today, delta):
    y, m = divmod(today.year * 12 + today.month - 1 + delta, 12)
    return min(today, date(y, m + 1, monthrange(y, m + 1)[1]))

def category(ac, separate):
    if ac in separate: return "excluded"
    if ac in DEBT: return "debt"
    if ac == "Immobilie": return "property"
    if ac in LOCKED: return "locked"
    if ac in ("VIAC A", "VIAC B", "Weitere Anlagen"): return "invest"
    return "cash"

def report_data(db, today):
    reg, separate = registry(db), excluded(db)
    months = [month_end(today, i) for i in range(-5, 1)]
    points = []
    for cutoff in months:
        pos, totals = snapshot(db, cutoff.isoformat())
        # Credit cards are liabilities only if explicitly entered as debt; no bank balance.
        pos = {a:v for a,v in pos.items() if reg.get(a, {}).get("bank") != "Swisscard"}
        scope = {a for a in pos if a not in separate}
        totals = {k:sum(v[1] for a,v in pos.items() if category(a,separate)==k)
                  for k in ("cash","invest","locked","property","debt","excluded")}
        totals["free"] = totals["cash"] + totals["invest"]
        totals["net"] = totals["free"] + totals["locked"] + totals["property"] - totals["debt"]
        points.append(dict(cutoff=cutoff, pos=pos, totals=totals, scope=scope))
    keys = set().union(*(p["pos"] for p in points[1:]))
    keys.update(a for a,r in reg.items() if r["bank"]!="Swisscard")
    groups = [(k,label,sorted((a for a in keys if category(a,separate)==k),
                key=lambda a:(reg.get(a,{}).get("label",a).casefold(),a)))
              for k,label in [("cash","Bankkonten und Bargeld"),("invest","Freie Anlagen"),
                  ("locked","Gebundene Vorsorge"),("property","Immobilien"),
                  ("debt","Schulden (Abzug)"),("excluded","Separat · nicht im Gesamtvermögen")]]
    return points, groups, {a:r["label"] for a,r in reg.items()}

def money(v, signed=False):
    if v is None: return "–"
    return f"{v/100:{'+' if signed else ''},.2f}".replace(",", "’")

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
    line = colors.HexColor("#DCE6E9")
    mint = colors.HexColor("#E6F3EF")
    gold = colors.HexColor("#B99B61")
    title = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=24, leading=28, textColor=ink)
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12, textColor=grey)
    small = ParagraphStyle("small", fontName="Helvetica", fontSize=9, leading=11, textColor=ink)
    cell = ParagraphStyle("cell", parent=small, alignment=TA_RIGHT)
    white = ParagraphStyle("white", parent=small, textColor=WHITE, fontName="Helvetica-Bold")
    group_style = ParagraphStyle("group", parent=small, textColor=TEAL, fontName="Helvetica-Bold")
    strong = ParagraphStyle("strong", parent=small, fontName="Helvetica-Bold")
    def p(txt, style=body): return Paragraph(str(txt), style)
    def e(txt): return escape(str(txt))
    def fmt(d): return d.strftime("%d.%m.%Y")
    def known(k,x):
        cats={category(a,set()) for a in x["scope"]}
        return bool(cats) if k=="net" else bool(cats & {"cash","invest"}) if k=="free" else k in cats
    def value(k,x=latest):
        return x["totals"][k] if known(k,x) else None
    def balance(v, cutoff):
        if v is None: return p("–",cell)
        d,amount,_=v
        old=(cutoff-date.fromisoformat(d)).days>62
        note=fmt(date.fromisoformat(d)) + (" *" if old else "")
        return p(f"{e(money(amount))}<br/><font color='#526575' size='7.5'>{note}</font>",cell)
    width=doc.width-12
    widths=[185]+[(width-185)/5]*5
    headers=[p("Position / CHF",white)]+[p(fmt(x["cutoff"]),ParagraphStyle("datehead",parent=white,alignment=TA_RIGHT)) for x in visible]
    def table(rows, compact=False, group_rows=(), emphasis=()):
        t=Table(rows,colWidths=widths,repeatRows=1,hAlign="LEFT")
        cmds=[("VALIGN",(0,0),(-1,-1),"MIDDLE"),
              ("TOPPADDING",(0,0),(-1,-1),1.6 if compact else 3),
              ("BOTTOMPADDING",(0,0),(-1,-1),1.6 if compact else 3),
              ("LEFTPADDING",(0,0),(-1,-1),8),("RIGHTPADDING",(0,0),(-1,-1),8),
              ("LINEBELOW",(0,0),(-1,-1),.35,line),
              ("ROWBACKGROUNDS",(0,1),(-1,-1),[WHITE,PALE]),
              ("BACKGROUND",(0,0),(-1,0),NAVY),
              ("TOPPADDING",(0,0),(-1,0),6),("BOTTOMPADDING",(0,0),(-1,0),6)]
        for n in group_rows:
            cmds += [("BACKGROUND",(0,n),(-1,n),mint),("SPAN",(0,n),(-1,n)),
                     ("TOPPADDING",(0,n),(-1,n),4),("BOTTOMPADDING",(0,n),(-1,n),4),
                     ("NOSPLIT",(0,n),(-1,n+1))]
        for n in emphasis:
            cmds += [("BACKGROUND",(0,n),(-1,n),mint),("LINEABOVE",(0,n),(-1,n),.6,TEAL)]
        t.setStyle(TableStyle(cmds)); return t

    class Overview(Flowable):
        def __init__(self):
            Flowable.__init__(self); self.width=width; self.height=221
        def draw(self):
            c=self.canv; w=self.width
            def txt(x,y,s,size=10,color=ink,bold=False,right=False):
                c.setFillColor(color); c.setFont("Helvetica-Bold" if bold else "Helvetica",size)
                (c.drawRightString if right else c.drawString)(x,y,str(s))
            def rounded(x,y,w,h,fill):
                c.setFillColor(fill); c.roundRect(x,y,w,h,8,fill=1,stroke=0)
            # Hero and accompanying KPIs.
            rounded(0,148,w,73,NAVY)
            txt(17,202,"ERFASSTES NETTOVERMÖGEN",9,colors.HexColor("#C5E3E0"),True)
            txt(17,169,"CHF "+money(value("net")),26,WHITE,True)
            cols=[("Frei verfügbar","free"),("Bankguthaben","cash"),("Freie Anlagen","invest")]
            for i,(label,k) in enumerate(cols):
                x=w*.43+i*w*.19
                c.setStrokeColor(colors.HexColor("#426074")); c.line(x-10,162,x-10,207)
                txt(x,195,label,9,colors.HexColor("#C5E3E0"))
                txt(x,174,money(value(k)),15,WHITE,True)
            # Two analytical cards.
            chart_w=w*.58-6; ax=chart_w+12; aw=w-ax
            rounded(0,0,chart_w,138,PALE); rounded(ax,0,aw,138,PALE)
            txt(13,120,"Bankguthaben im Zeitverlauf",12,ink,True)
            txt(13,107,"CHF in Tausend · zuletzt erfasste Stände",8,grey)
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
                        txt(xx-10 if xx>left else xx+3,yy+7,f"{v/100000:,.1f}".replace(",","’"),8,TEAL,True)
            else: txt(15,60,"Keine erfassten Bankguthaben.",10,grey)
            txt(ax+13,120,"Vermögensaufteilung",12,ink,True)
            txt(ax+13,107,"Positive erfasste Vermögenswerte · ohne Schulden",8,grey)
            parts=[("Bankguthaben","cash",NAVY),("Freie Anlagen","invest",TEAL),
                   ("Gebundene Vorsorge","locked",gold),("Immobilien","property",colors.HexColor("#809BAB"))]
            parts=[(label,k,col,value(k)) for label,k,col in parts if value(k) is not None]
            denom=sum(v for _,_,_,v in parts if v>0)
            cursor=ax+13; bw=aw-26
            if denom:
                for _,_,col,v in parts:
                    if v<=0:continue
                    seg=bw*v/denom;c.setFillColor(col);c.rect(cursor,88,seg,10,fill=1,stroke=0);cursor+=seg
            for i,(label,k,col,v) in enumerate(parts):
                y=70-i*17; c.setFillColor(col);c.roundRect(ax+13,y-1,8,8,2,fill=1,stroke=0)
                txt(ax+27,y,label,9,ink)
                txt(ax+aw-13,y,money(v),9,ink,True,True)
            if not parts:txt(ax+13,62,"Keine erfassten Werte.",10,grey)

    story=[p("Vermögensübersicht",title),
           p(f"Berichtszeitraum {fmt(visible[0]['cutoff'])} – {fmt(today)}  |  Alle Beträge in CHF",body),
           Spacer(1,9),Overview(),Spacer(1,10),
           p("<b>Monatliche Vermögensbilanz</b>",ParagraphStyle("sec",parent=small,fontSize=12,leading=15)),Spacer(1,5)]
    summary=[headers]
    for k,l in [("cash","Bankkonten / Bargeld"),("invest","Freie Anlagen"),("free","Frei verfügbar"),
                ("locked","Gebundene Vorsorge"),("property","Immobilien"),("debt","Schulden (Abzug)"),("net","Nettovermögen erfasst")]:
        summary.append([p(l,strong if k=="net" else small)]+[p(e(money(value(k,x))),cell) for x in visible])
    changes=[]
    for prev,cur in zip(points,visible):
        changes.append(p("n. v. / Datenbasis" if not prev["scope"] or prev["scope"]!=cur["scope"] else e(money(cur["totals"]["net"]-prev["totals"]["net"],True)),cell))
    summary.append([p("Veränderung zum Vormonat",strong)]+changes)
    story += [table(summary,compact=True,emphasis=(7,)),Spacer(1,5),
              p("Fehlende Positionen (–) sind keine Nullbeträge. Monatsveränderungen nur bei gleicher erfasster Positionsmenge; keine Renditeberechnung. Immobilien und Schulden nur soweit erfasst. Der laufende Monat ist vorläufig.",body)]
    # Separate analytical page: recorded balances and invested cash flows are
    # deliberately different series, so deposits never masquerade as market gains.
    history=history or []
    by_month={x["cutoff"].strftime("%Y-%m"):x for x in history}
    def capital_basis(x):
        h=by_month.get(x["cutoff"].strftime("%Y-%m"),{})
        d=h.get("deposits")
        b=value("cash",x)
        return b+d if b is not None and d is not None else None
    class Trends(Flowable):
        def __init__(self):
            Flowable.__init__(self);self.width=width;self.height=286
        def draw(self):
            c=self.canv; w=self.width
            def txt(x,y,s,size=9,color=ink,bold=False,align="left"):
                c.setFillColor(color);c.setFont("Helvetica-Bold" if bold else "Helvetica",size)
                {"left":c.drawString,"right":c.drawRightString,"center":c.drawCentredString}[align](x,y,str(s))
            def chart(x,y,cw,h,title,subtitle,months,series):
                c.setFillColor(PALE);c.roundRect(x,y,cw,h,8,fill=1,stroke=0)
                txt(x+14,y+h-19,title,12,ink,True)
                txt(x+14,y+h-33,subtitle,8,grey)
                allvals=[v/100000 for _,_,vals,_ in series for v in vals if v is not None]
                if not allvals:
                    txt(x+14,y+h/2,"Keine historischen Werte erfasst.",10,grey);return
                left=x+43;right=x+cw-21;bottom=y+60;top=y+h-52
                lo=min(0,min(allvals)); hi=max(allvals); span=max(hi-lo,1);hi+=span*.08
                for j in range(5):
                    yy=bottom+(top-bottom)*j/4
                    c.setStrokeColor(line);c.setLineWidth(.5);c.line(left,yy,right,yy)
                    txt(left-5,yy-3,f"{lo+(hi-lo)*j/4:,.0f}".replace(",","’"),8,grey,align="right")
                xs=[left+(right-left)*i/max(len(months)-1,1) for i in range(len(months))]
                for i,(xx,m) in enumerate(zip(xs,months)):
                    if len(months)<=8 or i%2==0 or i==len(months)-1:txt(xx,bottom-15,m.strftime("%m/%y"),7.5,grey,align="center")
                for li,(name,col,vals,scopes) in enumerate(series):
                    xy=[None if v is None else (xx,bottom+(v/100000-lo)/(hi-lo)*(top-bottom)) for xx,v in zip(xs,vals)]
                    c.setStrokeColor(col);c.setLineWidth(1.7)
                    if li: c.setDash(3,2)
                    for i,(a,b) in enumerate(zip(xy,xy[1:])):
                        if a and b and (scopes is None or scopes[i]==scopes[i+1]):c.line(*a,*b)
                    c.setDash()
                    for pair in xy:
                        if pair:
                            c.setFillColor(col);c.circle(*pair,2.7,fill=1,stroke=0)
                    # Legend, including the last observed value and its month.
                    observed=[(m,v) for m,v in zip(months,vals) if v is not None]
                    ly=y+22-li*12
                    c.setFillColor(col);c.roundRect(x+14,ly-1,8,8,2,fill=1,stroke=0)
                    txt(x+28,ly,name,8,ink)
                    if observed:
                        m,v=observed[-1];txt(x+cw-13,ly,money(v)+" ("+m.strftime("%m/%y")+")",8,ink,True,align="right")
                    else:txt(x+cw-13,ly,"Keine Werte",8,grey,align="right")
            cw=(w-12)/2
            chart(0,0,cw,286,"Gesamtvermögen","CHF in Tausend · getrennte Datenreihen",
                  [x["cutoff"] for x in visible],[
                    ("Nettovermögen erfasst",NAVY,[value("net",x) for x in visible],[x["scope"] for x in visible]),
                    ("Bank + VIAC-Nettozahlungen",TEAL,[capital_basis(x) for x in visible],
                        [{a for a in x["scope"] if category(a,set())=="cash"} for x in visible])])
            dep=[x.get("deposits") for x in history]
            inv=[x.get("portfolio") for x in history]
            chart(cw+12,0,cw,286,"Freie Anlagen · VIAC","CHF in Tausend · erste erfasste Einzahlung (max. 12 Monate)",
                  [x["cutoff"] for x in history],[
                      ("Kumulierte Nettozahlungen",TEAL,dep,None),
                      ("Erfasster VIAC-Depotwert",NAVY,inv,None)])
    story += [PageBreak(),p("Vermögensentwicklung",title),
              p("Kapitalaufbau durch regelmässige Einzahlungen und tatsächlich erfasste Depotwerte.",body),Spacer(1,10),Trends(),Spacer(1,10)]
    # Latest matched cash-flow series and VIAC reported gain are separate.
    h=history[-1] if history else {}
    kpi=[
        ("Nettozahlungen an VIAC",h.get("deposits")),
        ("VIAC-Depotwert",h.get("portfolio")),
        ("VIAC-Gewinn / Verlust (gemeldet)",h["gain"]) if h.get("gain") is not None else ("Depotwert minus Nettozahlungen",h["portfolio"]-h["deposits"] if h.get("portfolio") is not None and h.get("deposits") is not None else None)]
    cells=[p(f"<font color='#526575' size='8'>{e(label)}</font><br/><font size='15'><b>{e(money(v))}</b></font>",
             ParagraphStyle("trendkpi",parent=small,leading=19)) for label,v in kpi]
    t=Table([cells],colWidths=[width/3]*3,hAlign="LEFT")
    t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),mint),("TOPPADDING",(0,0),(-1,-1),7),("BOTTOMPADDING",(0,0),(-1,-1),7)]))
    story += [t,Spacer(1,8),
              p("<b>Lesart:</b> Bank + VIAC-Nettozahlungen ist eine Kapitalbasis aus den importierten Zahlungen, kein historischer Marktwert und kein vollständiges Nettovermögen. Linien im Gesamtvermögen werden bei veränderter Positionsmenge unterbrochen. VIAC-Depotwerte werden nur in Monaten mit erfasstem Stand aller bekannten VIAC-Portfolios dargestellt. Fehlende Historie bleibt offen; keine Rückrechnung von Renditen. Eine Differenz zu Nettozahlungen ist kein Renditenachweis.",body),
              Spacer(1,4),p("Nettozahlungen = Belastungen minus Gutschriften mit eindeutigem Buchungstext VIAC Invest AG auf einbezogenen Bankkonten. Die Kurve hängt von der Vollständigkeit der Importe ab; andere Anlagen und Säule 3a sind darin nicht enthalten.",body)]
    story += [PageBreak(),p("Konten & Anlagen",title),
              p("Monatliche Salden je Position · unter jedem Betrag steht das tatsächliche Saldodatum.",body),Spacer(1,9)]
    rows=[headers]; group_rows=[]
    for k,label,keys in groups:
        if not keys:continue
        group_rows.append(len(rows));rows.append([p(e(label),group_style)]+[""]*5)
        for a in keys:
            rows.append([p(e(labels.get(a,a)),small)]+[balance(x["pos"].get(a),x["cutoff"]) for x in visible])
    story += [table(rows,compact=True,group_rows=group_rows),Spacer(1,7),
              p("* Saldostand älter als 62 Tage. Fortgeschriebene Stände und unterschiedliche Importdaten können Veränderungen verzerren; keine Hochrechnung. Separate Konten und Kreditkartenabrechnungen werden nicht zum Vermögen addiert.",body)]
    def footer(canvas,doc):
        w,h=landscape(A4);canvas.setStrokeColor(TEAL);canvas.setLineWidth(1.2);canvas.line(31,h-29,w-31,h-29)
        canvas.setFillColor(ink);canvas.setFont("Helvetica-Bold",9);canvas.drawString(31,h-20,"AJ PENSION")
        canvas.setFillColor(grey);canvas.setFont("Helvetica",8);canvas.drawRightString(w-31,h-20,"Vermögensreport  |  "+fmt(today))
        canvas.setStrokeColor(line);canvas.line(31,28,w-31,28)
        canvas.drawString(31,16,"Vertraulich · Private Finanzübersicht");canvas.drawRightString(w-31,16,f"Seite {doc.page}")
    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return buffer.getvalue()
