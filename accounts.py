"""Account registry with stable IDs; labels and inclusion are editable."""
import hashlib
from imports import keyed

SCHEMA = """
create table if not exists account_registry(
 ac text primary key, bank text not null, identity text,
 label text not null, included integer not null default 1,
 unique(bank,identity));
create table if not exists account_role(ac text primary key, role text not null);
create table if not exists import_files(ac text, digest text, primary key(ac,digest));
create table if not exists tx_flags(ac text,uid text,reason text,primary key(ac,uid));
create table if not exists recurring_reviews(key text primary key,status text,entry_id integer);
create table if not exists month_baseline(m text primary key,payload text);
"""

LEGACY_EXCLUDED={'Raiffeisen Kind 1','Raiffeisen Kind 2','UBS Spar CA'}

def init(db):
    db.executescript(SCHEMA)
    existing=db.execute("select ac from tx union select ac from batch union select ac from mapping").fetchall()
    if db.execute("select 1 from sqlite_master where name='positions'").fetchone():
        existing+=db.execute("select distinct ac from positions where ac like 'UBS %' or ac like 'Raiffeisen %' or ac like 'ZKB %'").fetchall()
    for (ac,) in existing:
        identity=db.execute("select iban from mapping where ac=?",(ac,)).fetchone()
        db.execute("insert or ignore into account_registry values(?,?,?,?,?)",
                   (ac,ac.split()[0],identity[0] if identity else None,ac,int(ac not in LEGACY_EXCLUDED)))

def registry(db):
    roles=dict(db.execute("select ac,role from account_role")) if db.execute("select 1 from sqlite_master where name='account_role'").fetchone() else {}
    return {r[0]:dict(ac=r[0],bank=r[1],identity=r[2],label=r[3],included=bool(r[4]),role=roles.get(r[0],"ordinary"))
            for r in db.execute("select ac,bank,identity,label,included from account_registry order by bank,label")}

def excluded(db):
    # Planning unit tests and pre-upgrade DBs may not yet have the new table.
    if not db.execute("select 1 from sqlite_master where name='account_registry'").fetchone():
        return LEGACY_EXCLUDED.copy()
    reg=registry(db)
    return (LEGACY_EXCLUDED-set(reg)) | {a for a,r in reg.items() if not r["included"]}

def reserve_accounts(db):
    if not db.execute("select 1 from sqlite_master where name='account_registry'").fetchone(): return set()
    return {a for a,r in registry(db).items() if r["included"] and r["role"]=="mortgage_reserve" and r["bank"]!="Swisscard"}

def locked_accounts(db):
    if not db.execute("select 1 from sqlite_master where name='account_registry'").fetchone(): return set()
    return {a for a,r in registry(db).items() if r['included'] and r['role']=='pension_locked' and r['bank']!='Swisscard'}

def resolve(db,bank,identity,rows,choice='',label=''):
    accounts=registry(db)
    same={a:r for a,r in accounts.items() if r['bank']==bank}
    matches=[a for a,r in same.items() if identity and r['identity']==identity]
    if matches:
        if choice and choice!='new' and choice!=matches[0]:
            raise ValueError('Konto-ID widerspricht der gewählten Zuordnung.')
        return matches[0]
    # Reference overlap can link exports without an account number (e.g. ZKB).
    overlap=set()
    for uid,d,v,*_ in keyed(rows):
        overlap.update(a for (a,) in db.execute('select ac from tx where uid=? and d=? and v=?',(uid,d,v))
                       if a in same and (not identity or same[a]['identity'] in (None,identity)))
    if len(overlap)>1:
        raise ValueError('Mehrere Konten passen zu dieser Datei; bitte prüfen.')
    if overlap:
        a=next(iter(overlap))
        if choice and choice not in (a,'new'):
            raise ValueError('Transaktionsreferenz gehört bereits zu einem anderen Konto.')
        if identity and same[a]['identity'] not in (None,identity):
            raise ValueError('Konto-ID und Transaktionsreferenzen widersprechen sich.')
        if identity: db.execute('update account_registry set identity=? where ac=?',(identity,a))
        return a
    if choice and choice!='new':
        if choice not in same:
            raise ValueError('Gewähltes Konto gehört nicht zur erkannten Bank.')
        if identity and same[choice]['identity'] not in (None,identity):
            raise ValueError('Andere Konto-ID: bitte automatisch neues Konto erstellen.')
        if identity: db.execute('update account_registry set identity=? where ac=?',(identity,choice))
        return choice
    if not identity and choice!='new':
        raise ValueError(bank+': keine Konto-ID oder bekannte Referenz. Neues Konto oder bestehendes Konto auswählen.')
    # Hash identifier is never displayed; masked ID is sufficient for default label.
    n=len(same)+1
    if identity:
        ac=bank+'-'+hashlib.sha256((bank+':'+identity).encode()).hexdigest()[:20]
        default=bank+' · …'+identity[-4:]
    else:
        import secrets
        ac=bank+'-'+secrets.token_hex(10)
        default=bank+' Konto '+str(n)
    label=(label.strip() or default)[:100]
    db.execute('insert into account_registry values(?,?,?,?,1)',(ac,bank,identity or None,label))
    return ac

def reset_imports(db):
    # Preserve plan entries, manually maintained wealth and investments.
    db.execute("delete from positions where source='Import'")
    for t in ('tx_flags','import_files','tx','batch','mapping','month_baseline'):
        db.execute('delete from '+t)
    # Keep accounts containing manually maintained snapshots; other identities are regenerated.
    db.execute("delete from account_registry where ac not in (select ac from positions)")
