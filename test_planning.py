import unittest,sqlite3
from test_app import app
from planning import *

class Planning(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.executescript(SCHEMA+'create table vi(p,d,v);')
        self.p={k:0 for _,items in GROUPS for k,_,_ in items}
        self.p.update(start='2030-01-01',years=2,living=10000,delay=1,annuity=10000,capital=20000)
    def test_gap(self):
        t=dict(cash=10000,invest=0)
        self.assertIsNone(project(self.p,t)['gap'])
        self.assertEqual(project(self.p,t,True)['gap'],'04.2030')
        self.assertEqual(project(self.p,t,True)['end'],-210000)
        mixed=project(self.p,t,0.5)
        self.assertEqual(mixed['label'],'50/50')
        self.assertEqual(mixed['flow'],-5000)
        self.assertEqual(mixed['end'],-105000)
        self.assertEqual(mixed['gap'],'04.2030')
    def test_snapshot(self):
        for a,v in [('UBS Privat A',100),('Immobilie',300),('Hypothek A',50),('Raiffeisen Kind 1',900),('Säule 3a A',20)]:
            self.db.execute("insert into positions values(?,'2020-01-01',?,'Manuell')",(a,v))
        self.db.executescript("insert into vi values('A','2019-01-01',1),('A','2020-01-01',10),('A','2021-01-01',400);")
        _,t=snapshot(self.db,'2020-01-31')
        self.assertEqual((t['net'],t['free']),(380,110))
    def test_return(self):
        self.p.update(rate=500,living=0,annuity=0)
        result=project(self.p,dict(cash=1000000,invest=1000000))
        self.assertAlmostEqual(result['points'][1],2050000,delta=6)
    def test_page(self):
        c=app.test_client()
        self.assertEqual(c.get('/planung').status_code,302)
        with c.session_transaction() as s:s.update(ok=True,csrf='test')
        c.post('/planung',data=dict(csrf='test',action='asset',account='Bargeld',date='2020-01-01',amount='2500'))
        data=dict(self.p,csrf='test',action='plan',start='2030-01')
        r=c.post('/planung',data=data,follow_redirects=True)
        self.assertIn(b'Jahreswerte',r.data)
        self.assertIn(b'50/50 CHF',r.data)
        self.assertIn(b'min="-50" max="30"',r.data)
        self.assertIn(b'2\xe2\x80\x99500.00',r.data)
    def test_balance(self):
        seq=[('2025-02-01',50,'','','',100),('2025-02-01',20,'','','',120)]
        for rows in [seq,seq[::-1]]:
            self.assertTrue(capture(self.db,'ZKB Privat A',rows,b'','ZKB'))
            self.assertEqual(snapshot(self.db,'2025-02-01')[1]['free'],120)
