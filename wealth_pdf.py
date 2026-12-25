"""Read-only, dated household balance report; all money stored in cents."""
from calendar import monthrange
from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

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

def build_pdf(db, today):
    points, groups, labels = report_data(db, today)
    visible = points[1:]
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), leftMargin=28, rightMargin=28,
                            topMargin=33, bottomMargin=33, title="AJ Pension – Vermögensübersicht",
                            author="AJ Pension", allowSplitting=1)
    title = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=21, leading=25, textColor=NAVY)
    section = ParagraphStyle("section", fontName="Helvetica-Bold", fontSize=12, leading=15, textColor=NAVY, spaceBefore=10, spaceAfter=5, keepWithNext=True)
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=13, textColor=MUTED)
    small = ParagraphStyle("small", fontName="Helvetica", fontSize=8, leading=10, textColor=NAVY)
    cell = ParagraphStyle("cell", parent=small, alignment=TA_RIGHT)
    labelstyle = ParagraphStyle("label", parent=small, splitLongWords=True)
    white = ParagraphStyle("white", parent=small, textColor=WHITE, fontName="Helvetica-Bold")
    def p(text, style=body): return Paragraph(text, style)
    def e(text): return escape(str(text))
    def fmt(d): return d.strftime("%d.%m.%Y")
    def balance(v, cutoff):
        if v is None: return p("–",cell)
        d,amount,_=v
        old=(cutoff-date.fromisoformat(d)).days>62
        note=fmt(date.fromisoformat(d)) + (" *" if old else "")
        return p(f"{e(money(amount))}<br/><font color='#637587' size='7'>{note}</font>",cell)
    def table(rows, widths, header=True):
        t=Table(rows,colWidths=widths,repeatRows=int(header),hAlign="LEFT")
        commands=[("VALIGN",(0,0),(-1,-1),"MIDDLE"),("TOPPADDING",(0,0),(-1,-1),5),
                  ("BOTTOMPADDING",(0,0),(-1,-1),5),("LINEBELOW",(0,0),(-1,-1),.3,colors.HexColor("#DCE5EB")),
                  ("ROWBACKGROUNDS",(0,1),(-1,-1),[WHITE,PALE])]
        if header: commands += [("BACKGROUND",(0,0),(-1,0),NAVY)]
        t.setStyle(TableStyle(commands)); return t
    widths=[180]+[(doc.width-180)/5]*5
    headers=[p("Position / CHF",white)]+[p(fmt(x["cutoff"]),white) for x in visible]
    story=[p("Vermögensübersicht",title),p(f"AJ PENSION · Erstellt am {fmt(today)} · fünf Kalendermonate inklusive laufendem Monat · CHF",body),Spacer(1,10)]
    latest=visible[-1]
    def known(k,x):
        cats={category(a,set()) for a in x["scope"]}
        return bool(cats) if k=="net" else bool(cats & {"cash","invest"}) if k=="free" else k in cats
    cards=[]
    for k,l in [("cash","Bankkonten / Bargeld"),("invest","Freie Anlagen"),("free","Frei verfügbar"),("net","Nettovermögen erfasst")]:
        value=money(latest["totals"][k]) if known(k,latest) else "–"
        cards.append(p(f"<font color='#637587' size='9'>{l}</font><br/><font color='#142C43' size='15'><b>{e(value)}</b></font>",ParagraphStyle("kpi",parent=small,leading=20)))
    t=Table([cards],colWidths=[doc.width/4]*4); t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),PALE),("TOPPADDING",(0,0),(-1,-1),9),("BOTTOMPADDING",(0,0),(-1,-1),9)]));story.append(t)
    summary=[headers]
    for k,l in [("cash","Bankkonten / Bargeld"),("invest","Freie Anlagen"),("free","Frei verfügbar"),("locked","Gebundene Vorsorge"),("property","Immobilien"),("debt","Schulden (Abzug)"),("net","Nettovermögen erfasst")]:
        vals=[]
        for x in visible:
            vals.append(p(e(money(x["totals"][k] if known(k,x) else None)),cell))
        summary.append([p(l,labelstyle)]+vals)
    changes=[]
    for prev,cur in zip(points,visible):
        if not prev["scope"] or prev["scope"]!=cur["scope"]:
            changes.append(p("n. v. / Datenbasis",cell))
        else:
            changes.append(p(e(money(cur["totals"]["net"]-prev["totals"]["net"],True)),cell))
    summary.append([p("<b>Veränderung zum Vormonat</b>",labelstyle)]+changes)
    story += [p("Gesamtvermögen und Monatsveränderung",section),table(summary,widths),
              Spacer(1,6),p("Nettovermögen = freie Mittel + gebundene Vorsorge + Immobilien − Schulden. Nur erfasste Werte; fehlende Positionen sind keine Nullbeträge. Monatsveränderung nur bei gleicher erfasster Positionsmenge (auch der sechste Monat dient als Vergleich). Keine Renditeberechnung.",body)]
    for k,label,keys in groups:
        if not keys: continue
        rows=[headers]
        for a in keys:
            rows.append([p(e(labels.get(a,a)),labelstyle)]+[balance(x["pos"].get(a),x["cutoff"]) for x in visible])
        story += [p(e(label),section),table(rows,widths)]
    story += [Spacer(1,6),p("Je Zelle: letzter verfügbarer Stand am oder vor Stichtag, darunter das tatsächliche Saldodatum. * älter als 62 Tage. Fortgeschriebene Stände und unterschiedliche Importdaten können Veränderungen verzerren; keine Hochrechnung. Der laufende Monat ist vorläufig. Separate Konten und Kreditkartenabrechnungen werden nicht zum Vermögen addiert.",body)]
    def footer(canvas,doc):
        w,h=landscape(A4);canvas.setStrokeColor(TEAL);canvas.line(28,h-22,w-28,h-22)
        canvas.setFillColor(MUTED);canvas.setFont("Helvetica",8)
        canvas.drawString(28,18,"AJ PENSION · vertraulich · "+fmt(today));canvas.drawRightString(w-28,18,f"Seite {doc.page}")
    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return buffer.getvalue()
