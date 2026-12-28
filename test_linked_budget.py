import unittest
from datetime import date
from finance import calc, shift, merchant, auto_kind, RESTRICTED_KIND, LOCKED_KIND
from planning import GROUPS, project, retirement_entries, extra_ahv
from test_dynamic import Dynamic

class LinkedBudget(unittest.TestCase):
    def test_earmarked_and_linked_override(self):
        p={'start':'2027-01-01','delay':20,'after':186000,'annuity':137500,'sync_forecast':True}
        e=[dict(id=1,label='Private salary',kind='Einkommen',amount=670000,first='2027-01',last='2028-08',step=1),
           dict(id=2,label='Separate deposit',kind=RESTRICTED_KIND,amount=200000,first='2027-01',last='2027-10',step=1)]
        a=calc([],e+retirement_entries(p),{},[],'2027-01')
        self.assertEqual((a['plan_income'],a['restricted_inflow'],a['flow']),(670000,200000,670000))
        b=calc([],e+retirement_entries(p),{},[],'2028-09',{'2028-09':{'Einkommen':10000}})
        self.assertEqual(b['plan_income'],333500)
        self.assertEqual(b['restricted_inflow'],0)
    def test_scenarios_use_calendar_budget_not_second_copy(self):
        p={k:0 for _,items in GROUPS for k,_,_ in items}
        p.update(start='2027-01-01',years=1,delay=2,income=9999999,wage=9999999,living=9999999,after=200,annuity=100,capital=1000,sync_forecast=True)
        budget={shift('2027-01',i):dict(plan_income=1000 if i<2 else 500,costs=800,repay=0) for i in range(12)}
        t={'cash':10000,'invest':0}
        for share in (False,True,0.5): self.assertEqual(project(p,t,share,{},budget)['end'],10400)
    def test_prorated_thirteenth_ahv(self):
        p=dict(start='2027-01-01',delay=20,after=186000,annuity=137500,ahv13_base=186000,sync_forecast=True)
        self.assertEqual(extra_ahv(p,23),62000)
        self.assertEqual(extra_ahv(p,35),186000)
        e=retirement_entries(p)
        self.assertEqual(calc([],e,{},[],'2028-09')['plan_income'],323500)
        self.assertEqual(calc([],e,{},[],'2028-12')['plan_income'],385500)
        self.assertEqual(calc([],e,{},[],'2029-12')['plan_income'],509500)
        self.assertEqual(calc([],e,{},[],'2028-08')['plan_income'],0)
    def test_stable_currency_merchant(self):
        self.assertEqual(merchant('Gutschrift DEMO EUR 490.56, Umrechnungskurs 0.9100'),merchant('Gutschrift DEMO EUR 491.00, Umrechnungskurs 0.9200'))
        self.assertEqual(auto_kind('UBS','STWEG',-66000)[0],'Fixkosten')
        self.assertEqual(auto_kind('UBS','SVA · Saläreingang',128700)[0],'Einkommen')

class LinkedIntegration(unittest.TestCase):
    def setUp(self):
        Dynamic.setUp(self)
        self.db.execute('delete from settings');self.db.execute('delete from account_role');self.db.commit()
    def tearDown(self):
        self.db.execute('delete from settings');self.db.execute('delete from account_role');self.db.commit()
        Dynamic.tearDown(self)
    clean=Dynamic.clean
    post=Dynamic.post
    upload=Dynamic.upload
    def test_live_shape(self):
        now=date.today().strftime('%Y-%m'); first=shift(now,1); retirement=shift(first,1)
        self.db.executemany('insert into account_registry values(?,?,?,?,1)', [('a','UBS','id-a','Main'),('b','UBS','id-b','Restricted'),('c','Raiffeisen','id-c','Pension savings')])
        self.db.executemany('insert into positions values(?,?,?,?)',[('a',date.today().isoformat(),10000000,'Manuell'),('b',date.today().isoformat(),2000000,'Manuell'),('c',date.today().isoformat(),3000000,'Manuell')]);self.db.commit()
        self.post('imports','account',ac='b',label='Restricted',role='earmarked',included='on')
        self.post('imports','account',ac='c',label='Pension savings',role='pension_locked',included='on')
        self.post('forecast','entry',label='3a deposit',kind=LOCKED_KIND,amount='500',first=first,last=first,step='1')
        self.post('forecast','entry',label='Regular income',kind='Einkommen',amount='1000',first=first,last='',ongoing='on',step='1')
        self.post('forecast','entry',label='Separate',kind=RESTRICTED_KIND,amount='1000',first=first,last=first,step='1')
        p={k:0 for _,items in GROUPS for k,_,_ in items}
        p.update(start=first,years=2,delay=1,after=200,annuity=300,capital=10000,sync_forecast='on')
        r=self.post('planung','plan',**p); self.assertEqual(r.status_code,200)
        j=self.c.get('/export').json
        self.assertEqual(j['totals']['cash'],10000000)
        self.assertEqual(j['totals']['excluded'],2000000)
        self.assertEqual(j['totals']['locked'],3000000)
        self.assertEqual(j['locked_accounts'],['c'])
        self.assertEqual(j['earmarked_accounts'],['b'])
        a=next(f for f in j['forecast'] if f['month']==first)
        self.assertEqual((a['plan_income'],a['restricted_inflow'],a['restricted_balance']),(100000,100000,2100000))
        self.assertEqual((a['locked_contribution'],a['locked_balance'],a['cash'],a['flow']),(50000,3050000,10050000,100000))
        from wealth_pdf import report_data
        points,groups,_=report_data(self.db,date.today());self.assertEqual(points[-1]['totals'],j['totals'])
        b=next(f for f in j['forecast'] if f['month']==retirement)
        self.assertEqual(b['plan_income'],150000)
        self.assertEqual(len(j['linked_retirement_entries']),2)
        self.assertEqual(j['scenarios'][0]['flow'],150000)
        self.assertIn(b'Pensionskassenrente',self.c.get('/forecast?month='+retirement).data)
        self.assertIn(b'Zweckgebunden',self.c.get('/steering').data)
