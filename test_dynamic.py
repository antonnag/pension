from test_app import app,path
from accounts import registry
import datetime, io, sqlite3, unittest
import finance

class Dynamic(unittest.TestCase):
    def setUp(self):
        self.c=app.test_client()
        with self.c.session_transaction() as s:s.update(ok=True,csrf='dynamic')
        self.db=sqlite3.connect(path)
        self.clean()
    def clean(self):
        for t in ('tx','tx_flags','batch','import_files','mapping','account_registry','positions','entries','recurring_reviews','month_baseline','overrides','mortgages','rules','vi','investment_plans'):
            self.db.execute('delete from '+t)
        self.db.commit()
    def tearDown(self):
        self.clean(); self.db.close()
    def upload(self,raw,choice='',label=''):
        return self.c.post('/',data=dict(action='import',csrf='dynamic',account=choice,label=label,files=(io.BytesIO(raw.encode()),'demo.csv')),follow_redirects=True)
    def post(self,area,action,**r):
        return self.c.post('/'+area,data=dict(action=action,csrf='dynamic',**r),follow_redirects=True)
    def test_dynamic_accounts_dedup_and_rename(self):
        header='IBAN;Booked At;Text;Credit/Debit Amount;Balance\n'
        raw=header+'CH0000000000000000001;2026-01-02;AHV;-20;100\n'
        self.upload(raw); self.upload(raw)
        self.upload(header+'CH0000000000000000002;2026-01-02;AHV;-20;100\n')
        self.assertEqual(len(registry(self.db)),2)
        self.assertEqual(self.db.execute('select count(*) from tx').fetchone()[0],2)
        a=next(iter(registry(self.db)))
        self.post('imports','account',ac=a,label='Separates Konto')
        self.assertFalse(registry(self.db)[a]['included'])
        self.assertEqual(registry(self.db)[a]['label'],'Separates Konto')
        self.assertIn(b'Separates Konto',self.c.get('/steering?month=2026-01').data)
    def test_zkb_first_choice_and_reference(self):
        h='Datum;Buchungstext;ZKB-Referenz;Belastung CHF;Gutschrift CHF;Saldo CHF'
        raw=h+'\n02.01.2026;Test;A;20;;100\n'
        self.assertIn(b'keine Konto-ID',self.upload(raw).data)
        self.upload(raw,'new','ZKB A')
        self.upload(h+';Details\n02.01.2026;Test;A;20;;100;Detail')
        self.assertEqual(len(registry(self.db)),1)
        self.assertEqual(self.db.execute('select count(*) from tx').fetchone()[0],1)
        self.upload(h+'\n02.01.2026;Test;B;20;;100','new','ZKB B')
        self.assertEqual(len(registry(self.db)),2)
    def test_recurring_income_and_frozen_plan(self):
        today=datetime.date.today().strftime('%Y-%m')
        a=finance.shift(today,-2); b=finance.shift(today,-1)
        self.post('forecast','entry',label='Basis',kind='Einkommen',amount='100',first=a,last=today,step='1')
        h='IBAN;Booked At;Text;Credit/Debit Amount;Balance\n'
        self.upload(h+f'CH0000000000000000001;{a}-03;AHV Rente;100;100\nCH0000000000000000001;{b}-03;AHV Rente;100;200\n')
        found=finance.recurring(finance.rows(self.db))
        self.assertEqual(found[0]['kind'],'Einkommen')
        key=found[0]['key']
        self.post('review','entry',pattern=key,label='Rente',kind='Einkommen',amount='100',first=today,last=finance.shift(today,12),step='1')
        self.assertEqual(self.db.execute('select status from recurring_reviews where key=?',(key,)).fetchone(),('active',))
        self.assertEqual(self.db.execute('select count(*) from month_baseline').fetchone()[0],2)
        self.assertIn(b'Soll beim ersten relevanten Import gesichert',self.c.get('/forecast?month='+a).data)
        self.assertNotIn(b'Offen',str(self.db.execute('select kind from tx').fetchall()).encode())
    def test_reset_preserves_manual(self):
        self.upload('IBAN;Booked At;Text;Credit/Debit Amount;Balance\nCH0000000000000000001;2026-01-02;Demo;-20;100')
        self.db.execute("insert into vi values('A','2026-01-01',100,0,'')")
        self.db.execute("insert into positions values('Bargeld','2026-01-01',500,'Manuell')")
        self.db.commit()
        r=self.c.post('/',data=dict(action='reset_imports',csrf='dynamic',confirm='IMPORT RESET'),follow_redirects=True)
        self.assertIn(b'Importdaten zur',r.data)
        self.assertEqual(self.db.execute('select count(*) from tx').fetchone()[0],0)
        self.assertEqual(self.db.execute('select count(*) from account_registry').fetchone()[0],0)
        self.assertEqual(self.db.execute('select count(*) from vi').fetchone()[0],1)
        self.assertEqual(self.db.execute('select count(*) from positions').fetchone()[0],1)
