import os, tempfile, unittest, io, sqlite3
tmp=tempfile.TemporaryDirectory()
os.environ.update(APP_PASSWORD='only-for-unit-tests', DB_PATH=tmp.name+'/test.db')
from app import app,path,coverage
from imports import read,keyed

class Tests(unittest.TestCase):
    def test_zkb(self):
        ids=[]
        for suffix in ('',';Details'):
            r=read(('Datum;Buchungstext;ZKB-Referenz;Belastung CHF;Gutschrift CHF'+suffix+'\n01.01.2026;Test;ref;20.00;'+(';' if suffix else '')).encode())
            ids.append(next(keyed(r[2]))[0])
        self.assertEqual(*ids)
    def test_ubs(self):
        self.assertEqual(read(b'Abschlussdatum;Abschlusszeit;Buchungsdatum;Valutadatum;Belastung;Gutschrift;Beschreibung1\n;;02.01.2026;;-10.01;;Test')[2][0][1],-1001)
    def test_web(self):
        c=app.test_client()
        self.assertEqual(c.get('/health').status_code,200)
        self.assertEqual(c.post('/').status_code,403)
        c.get('/')
        with c.session_transaction() as s: token=s['csrf']
        self.assertEqual(c.post('/',data=dict(action='login',csrf=token,password=os.environ['APP_PASSWORD']),follow_redirects=True).status_code,200)
        with c.session_transaction() as s: token=s['csrf']
        for _ in range(2):
            resp=c.post('/',data=dict(csrf=token,action='import',account='Raiffeisen Privat B',start='2026-01-01',end='2026-02-28',files=(io.BytesIO(b'IBAN;Booked At;Text;Credit/Debit Amount;Balance\nXX;2026-01-02;Test;-2;50\nXX;2026-01-02;Test;-2;48'),'demo.csv')),follow_redirects=True)
            self.assertIn(b'2026-03-01',resp.data)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('select count(*) from tx').fetchone()[0],2)
        self.assertIn(b'900.00',c.post('/',data=dict(csrf=token,action='viac',partner='A',date='2026-01-01',value=1000,gain=100,perf=''),follow_redirects=True).data)
