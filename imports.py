import csv, io, re, hashlib
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from pypdf import PdfReader

def cents(s):
    v=Decimal(str(s).strip().replace("'","").replace("’","").replace(",","."))
    if not v.is_finite() or abs(v)>10**11 or v*100!=int(v*100):
        raise ValueError("Ungültiger Betrag")
    return int(v*100)

def day(s):
    s=s.strip()[:10]
    return (datetime.strptime(s,'%d.%m.%Y' if len(s)==10 else '%d.%m.%y').date() if '.' in s else date.fromisoformat(s)).isoformat()

def csv_meta(text):
    result={}
    for line in text.splitlines():
        if line.startswith('Abschlussdatum;'): break
        fields=next(csv.reader([line],delimiter=';'))
        if len(fields)>1: result[fields[0].strip().rstrip(':')]=fields[1].strip()
    return result

def decode(data):
    try: return data.decode('utf-8-sig')
    except UnicodeError: return data.decode('cp1252')

def identifier(value):
    return re.sub(r'[^A-Z0-9]','',value.upper())

def pdf(data):
    doc=PdfReader(io.BytesIO(data))
    if len(doc.pages)>40: raise ValueError("PDF zu lang")
    text='\n'.join(p.extract_text(extraction_mode='layout') or '' for p in doc.pages)
    if 'Swisscard AECS GmbH' not in text or 'Cashback Cards' not in text:
        raise ValueError("Swisscard Cashback PDF erwartet")
    a,b=re.search(r'Rechnungsperiode\s+([\d.]+)\s*[–-]\s*([\d.]+)',text).groups()
    account=re.search(r'Kontonummer\s+([0-9]+(?:[ \t]+[0-9]+)+)',text)
    rows=[]; card=None; active=False
    for line in text.splitlines():
        s=' '.join(line.split())
        if s=='Neue Transaktionen': active=True; continue
        if not active: continue
        if s.startswith('Total neue Transaktionen '):
            if card or not rows or sum(t[1] for t in rows)!=-cents(s.split()[-1]):
                raise ValueError("Abrechnungssumme prüfen")
            return rows,day(a),day(b),identifier(account.group(1)) if account else ''
        if 'XXXX' in s and 'Cashback' in s:
            if card: raise ValueError("Fehlende Kartensumme")
            card=s.split('XXXX ')[1][:4]; subtotal=0
        elif s.startswith('Total der Transaktionen '):
            if not card or subtotal!=-cents(s.split()[-1]): raise ValueError("Kartensumme prüfen")
            card=None
        elif re.match(r'^\d\d\.\d\d\.\d{4} ',s):
            if not card: raise ValueError("Karte fehlt")
            d,rest=s.split(' ',1); desc,v=rest.rsplit(' ',1)
            subtotal-=cents(v)
            rows.append((day(d),-cents(v),desc,card,'',None))
    raise ValueError("Unvollständige Abrechnung")

def read(data):
    if data.startswith(b'%PDF'):
        rows,a,b,account=pdf(data)
        return 'Swisscard','PDF',rows,[(a,b)],account
    text=decode(data)
    meta=csv_meta(text)
    k=text.find('Abschlussdatum;Abschlusszeit;Buchungsdatum;Valutadatum')
    if k>=0: text=text[k:]
    rd=csv.DictReader(io.StringIO(text),delimiter=',' if text.startswith('Transaktionsdatum,') else ';')
    h=set(rd.fieldnames or [])
    rows=[]; accounts=set(); periods=set(); fmt='CSV'
    if {'IBAN','Booked At','Text','Balance','Credit/Debit Amount'}<=h: bank='Raiffeisen'
    elif {'Datum','Buchungstext','Belastung CHF','Gutschrift CHF'}<=h:
        bank='ZKB'; fmt+=' mit Details' if 'Details' in h else ' ohne Details'
    elif {'Transaktionsdatum','Beschreibung','Betrag','Debit/Kredit','Kartennummer'}<=h: bank='Swisscard'
    elif {'Buchungsdatum','Belastung','Gutschrift','Beschreibung1'}<=h:
        bank='UBS'
        if meta.get('IBAN') or meta.get('Kontonummer'):
            accounts.add(identifier(meta.get('IBAN') or meta['Kontonummer']))
        if meta.get('Von') and meta.get('Bis'):
            periods.add((day(meta['Von']),day(meta['Bis'])))
    else: raise ValueError("Unbekannte Spalten")
    for r in rd:
        if not any(r.values()): continue
        card=ref=''; bal=None
        if bank=='Raiffeisen':
            accounts.add(identifier(r['IBAN']))
            d=day(r['Booked At']); v=cents(r['Credit/Debit Amount']); desc=r['Text']; bal=cents(r['Balance'])
        elif bank=='Swisscard':
            d=day(r['Transaktionsdatum']); desc=r['Beschreibung']; card=r['Kartennummer'].strip()[-4:]
            sign=r['Debit/Kredit'].lower()
            if not re.search('belast|gutschrift|kredit',sign): raise ValueError("Vorzeichen fehlt")
            v=abs(cents(r['Betrag']))*(-1 if 'belast' in sign else 1)
            if r.get('Periode von'): periods.add((day(r['Periode von']),day(r['Periode bis'])))
        else:
            z=bank=='ZKB'; suffix=' CHF' if z else ''
            d=day(r['Datum'] if z else r['Buchungsdatum'] or r['Abschlussdatum'])
            cr,dr=r['Gutschrift'+suffix],r['Belastung'+suffix]
            if not (cr or dr): raise ValueError("Buchungsbetrag fehlt")
            v=cents(cr or 0)-abs(cents(dr or 0))
            desc=' · '.join(r[x] for x in (['Buchungstext','Zahlungszweck','Details'] if z else ['Beschreibung1','Beschreibung2','Beschreibung3']) if r.get(x))
            ref=(r.get('ZKB-Referenz') or r.get('Referenznummer')) if z else r.get('Transaktions-Nr.')
            if r.get('Saldo CHF') or (not z and r.get('Saldo')):
                bal=cents(r.get('Saldo CHF') or r['Saldo'])
            if z and (r.get('IBAN') or r.get('Kontonummer')):
                accounts.add(identifier(r.get('IBAN') or r['Kontonummer']))
        rows.append((d,v,' '.join(desc.split()),card,ref,bal))
    if len(accounts)>1 or (not rows and not (bank=='UBS' and accounts and periods)): raise ValueError("Leere Datei oder gemischte Konten")
    return bank,fmt,rows,sorted(periods),next(iter(accounts),'')

def keyed(rows):
    seen=Counter()
    for d,v,t,c,ref,bal in rows:
        key=ref or repr((d,v,' '.join(t.upper().split()),c,bal))
        seen[key]+=1
        uid=hashlib.sha256((key+('' if ref else '#'+str(seen[key]))).encode()).hexdigest()
        yield uid,d,v,t,c
