import sqlite3
import unittest
from datetime import date,timedelta
from investment_plans import (SCHEMA, read_plans, save_plans, monthly_transfers,
                              projected_month, detect_weekly_viac)
from planning import project, GROUPS
from test_dynamic import Dynamic
from finance import shift

class WeeklyPlans(unittest.TestCase):
    def test_calendar_and_conservation(self):
        with sqlite3.connect(':memory:') as db:
            db.executescript(SCHEMA)
            form={f'{field}_{p}':value for p in 'AB' for field,value in
                  [('first','2027-01-04'),('weeks','50'),('amount','1000')]}
            save_plans(db,form)
            plans=read_plans(db); schedule=monthly_transfers(plans)
            self.assertEqual(plans['A']['last'],'2027-12-13')
            self.assertEqual(sum(sum(s.values()) for s in schedule.values()),10000000)
            self.assertEqual(schedule['2027-01'],{'A':400000,'B':400000})
            self.assertEqual(schedule['2027-03'],{'A':500000,'B':500000})
            self.assertNotIn('2028-01',schedule)
            row=projected_month(10000000,2500000,100000,schedule['2027-01'])
            self.assertEqual(row['cash'],9300000)
            self.assertEqual(row['invest'],3300000)
            self.assertEqual(row['wealth'],12600000)
            self.assertEqual(row['liquidity_flow'],-700000)
            form['weeks_B']='0'
            with self.assertRaises(ValueError):save_plans(db,form)
            self.assertEqual(read_plans(db),plans)
    def test_repeating_viac_detected_separately(self):
        today=date(2027,3,1)
        data=[]
        for i in range(1,7):
            for p in 'AB':
                data.append(dict(d=(today-timedelta(weeks=i)).isoformat(),kind='Anlage',v=-150000,t='VIAC INVEST AG',excluded=False))
        data.append(dict(d='2027-02-01',kind='Anlage',v=-500000,t='VIAC 3a',excluded=False))
        data.append(dict(d='2027-02-01',kind='Anlage',v=-400000,t='VIAC INVEST AG',excluded=True))
        result=detect_weekly_viac(data,today)
        self.assertEqual((result['amount'],result['weeks'],result['payments']),(300000,6,12))
    def test_retirement_projection_not_expense(self):
        p={k:0 for _,items in GROUPS for k,_,_ in items}
        p.update(start='2027-01-01',years=1,delay=0)
        start=dict(cash=20000000,invest=10000000)
        schedule={'2027-01':{'A':400000,'B':400000}}
        self.assertEqual(project(p,start,False,schedule)['end'],project(p,start)['end'])
        p['rate']=200
        self.assertGreater(project(p,start,False,schedule)['end'],project(p,start)['end'])

class Integration(unittest.TestCase):
    setUp=Dynamic.setUp
    tearDown=Dynamic.tearDown
    clean=Dynamic.clean
    upload=Dynamic.upload
    post=Dynamic.post
    def test_user_plan_saved_and_exported(self):
        now=date.today().strftime('%Y-%m')
        prev=shift(now,-1)
        first=shift(now,1)
        self.upload('IBAN;Booked At;Text;Credit/Debit Amount;Balance\n'
                    f'CH0000000000000000001;{prev}-03;AHV Rente;2000;100000')
        fields={f'{field}_{p}':value for p in 'AB' for field,value in
                [('first',first+'-01'),('weeks','50'),('amount','1000')]}
        r=self.post('forecast','investment_plan',**fields)
        self.assertEqual(r.status_code,200)
        self.assertIn(b'VIAC-Plan speichern',r.data)
        self.assertIn('100’000.00'.encode(),r.data)
        self.assertEqual(self.db.execute('select count(*) from entries').fetchone()[0],0)
        self.assertEqual(self.db.execute('select count(*) from vi').fetchone()[0],0)
        result=self.c.get('/export').json
        self.assertEqual(result['investment_plans']['A']['amount'],100000)
        self.assertEqual(result['investment_plans']['B']['weeks'],50)
        f=next(f for f in result['forecast'] if f['month']==first)
        self.assertGreater(f['investment'],0)
        self.assertEqual(f['flow'],0)
        self.assertEqual(f['cash'],f['opening']-f['investment'])
        self.assertEqual(f['invest'],f['investment'])
        self.assertEqual(f['wealth'],f['opening'])
        self.assertEqual(sum(f['investment'] for f in result['forecast']),10000000)
        self.assertEqual(self.c.get('/viac').status_code,200)
        self.assertEqual(self.c.get('/steering?month='+first).status_code,200)
        self.assertEqual(self.c.get('/budget?month='+first).status_code,200)
