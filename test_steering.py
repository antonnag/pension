import test_dynamic
from finance import shift, plan_breakdown, calc, KINDS
from datetime import date
import unittest

class Steering(unittest.TestCase):
    setUp=test_dynamic.Dynamic.setUp
    tearDown=test_dynamic.Dynamic.tearDown
    clean=test_dynamic.Dynamic.clean
    upload=test_dynamic.Dynamic.upload
    post=test_dynamic.Dynamic.post
    def test_dashboard_and_forecast(self):
        now=date.today().strftime('%Y-%m')
        prev=shift(now,-1)
        nextm=shift(now,1)
        self.upload('IBAN;Booked At;Text;Credit/Debit Amount;Balance\n'
                    f'CH0000000000000000001;{prev}-03;AHV Rente;2000;3000\n'
                    f'CH0000000000000000001;{prev}-04;Coop;-200;2800')
        self.post('forecast','entry',label='Rente',kind='Einkommen',amount='2000',first=nextm,last='',step='1',ongoing='on')
        self.post('forecast','entry',label='Reise',kind='Ferien',amount='700',first=nextm,last='',step='1')
        dashboard=self.c.get('/steering?month='+prev)
        self.assertEqual(dashboard.status_code,200)
        for t in ('Zusammensetzung der Liquidität','Vermögensentwicklung','AHV RENTE','COOP','2’800.00'):
            self.assertIn(t.encode(),dashboard.data)
        forecast=self.c.get('/forecast?month='+nextm+'&months=12')
        self.assertEqual(forecast.status_code,200)
        for t in ('Monatsende','1’300.00','Reise','Laufend ohne Endmonat'):
            self.assertIn(t.encode(),forecast.data)
        self.assertEqual(self.db.execute("select last from entries where label='Rente'").fetchone()[0],'9900-12')
        rows=self.c.get('/export').json['forecast']
        selected=next(f for f in rows if f['month']==nextm)
        self.assertEqual(selected['cash'],selected['opening']+130000)
        self.assertEqual(next(f for f in rows if f['month']==shift(nextm,1))['flow'],200000)

class Release(unittest.TestCase):
    def test_version_and_assets(self):
        from test_app import app
        c=app.test_client()
        r=c.get('/version')
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json['version'],'0.6.0')
        self.assertIn(b'v0.6.0',c.get('/').data)
        self.assertIn(b'finance.css?v=0.6.0-',c.get('/').data)
        self.assertIn(b'steering.js?v=0.6.0-',c.get('/').data)

class Breakdown(unittest.TestCase):
    def test_overrides_reconcile(self):
        entry=dict(label='Ferien',kind='Ferien',amount=40000,first='2027-01',last='2027-01',step=1)
        f=calc([], [entry], {}, [], '2027-01',{'2027-01':{'Ferien':50000}})
        f.update(planned_positions=[entry],frozen=False)
        parts=plan_breakdown(f,{'Ferien':50000})
        self.assertEqual(sum(x['amount'] for x in parts if x['kind']=='Ferien'),50000)
