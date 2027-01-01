import io
import sqlite3
import unittest
from datetime import date
from pypdf import PdfReader
from wealth_pdf import build_pdf, report_data, month_end, investment_history, money
from planning import SCHEMA
from accounts import SCHEMA as ACCOUNT_SCHEMA

class WealthPDF(unittest.TestCase):
    def test_chf_format_exact_and_signed(self):
        self.assertEqual(money(51992487),"519’924.87")
        self.assertEqual(money(-185415,True),"-1’854.15")
        self.assertEqual(money(55684,True),"+556.84")
        self.assertEqual(money(0,True),"0.00")
        self.assertEqual(money(None),"–")
        self.assertEqual(money(999999999999999999),"9’999’999’999’999’999.99")
    def test_report_history_scope_exclusion_and_download(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript(SCHEMA + ACCOUNT_SCHEMA + "create table vi(p,d,v,g,perf);")
            db.executemany("insert into account_registry values(?,?,?,?,?)", [
                ("bank", "UBS", "fake1", "UBS Privat", 1),
                ("family", "Raiffeisen", "fake2", "Familienkonto", 0),
                ("card", "Swisscard", "fake3", "Kreditkarte", 1),
                ("new", "ZKB", "fake4", "Ohne Saldo", 1)])
            db.executemany("insert into positions values(?,?,?,?)",[
                ("bank","2026-07-31",100000,"Import"),
                ("bank","2026-08-31",150000,"Import"),
                ("bank","2026-12-20",180000,"Import"),
                ("bank","2026-12-31",999999,"Import"),
                ("family","2026-08-01",900000,"Import"),
                ("card","2026-08-01",900000,"Import"),
                ("Säule 3a B","2026-12-25",25098,"Manuell")])
            db.execute("insert into vi values('A','2026-12-25',6282777,260777,7.89)")
            points, groups, labels = report_data(db,date(2026,12,25))
            self.assertEqual([str(x['cutoff']) for x in points][1:],["2026-08-31","2026-09-30","2026-10-31","2026-11-30","2026-12-25"])
            self.assertEqual(points[1]['totals']['net'],150000)
            self.assertEqual(points[-1]['totals']['net'],6487875)
            self.assertEqual(points[-1]['totals']['excluded'],900000)
            self.assertEqual(points[-1]['totals']['financial_total'],7387875)
            self.assertEqual(points[-1]['totals']['report_free'],7362777)
            self.assertNotIn("VIAC A",points[-2]["pos"])
            reader=PdfReader(io.BytesIO(build_pdf(db,date(2026,12,25))))
            text="\n".join(p.extract_text() for p in reader.pages)
            for value in ("Vermögensübersicht","25.12.2026","Familienkonto","UBS Privat","VIAC A","Säule 3a B","Ohne Saldo","n. v. / Datenbasis","∆ Vormonat","+300.00"):
                self.assertIn(value,text)
            self.assertNotIn("Kreditkarte\n",text)
            first=reader.pages[0].extract_text()
            self.assertIn("GESAMTVERMÖGEN\nCHF 73’878.75",first)
            self.assertIn("FREIES VERMÖGEN\nCHF 73’627.77",first)
            self.assertEqual(len(reader.pages),3)
            self.assertIn("1’500",first)
            self.assertIn("1’800",reader.pages[1].extract_text())
    def test_viac_payments_are_not_historical_market_values(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript(SCHEMA + ACCOUNT_SCHEMA + "create table vi(p,d,v,g,perf); create table tx(ac,uid,d,v,t,card,kind);")
            db.executemany("insert into account_registry values(?,?,?,?,?)",[
                ("a","UBS","x","A",1),("b","Raiffeisen","y","B",1),
                ("c","UBS","z","Excluded",0)])
            db.executemany("insert into tx values(?,?,?,?,?,?,?)",[
                ("a","1","2026-03-01",-150000,"Dauerauftrag VIAC Invest AG","","Anlage"),
                ("b","2","2026-03-01",-150000,"VIAC Invest AG","","Anlage"),
                ("a","3","2026-04-01",-100000,"VIAC 3a","","Anlage"),
                ("c","4","2026-04-01",-100000,"VIAC Invest AG","","Anlage"),
                ("b","5","2026-12-01",50000,"VIAC Invest AG","","Anlage"),
                ("b","6","2026-12-31",-100000,"VIAC Invest AG","","Anlage")])
            db.executemany("insert into vi values(?,?,?,?,?)",[
                ("A","2026-10-15",150000,1000,""),("A","2026-12-20",150000,1000,""),
                ("B","2026-12-20",130000,2000,"")])
            history=investment_history(db,date(2026,12,25))
            self.assertEqual(history[0]["deposits"],300000)
            self.assertIsNone(history[0]["portfolio"])
            self.assertIsNone(next(h for h in history if h["cutoff"].month==10)["portfolio"])
            self.assertEqual(history[-1]["deposits"],250000)
            self.assertEqual(history[-1]["portfolio"],280000)
            self.assertEqual(history[-1]["gain"],3000)
            text=" ".join(p.extract_text() for p in PdfReader(io.BytesIO(build_pdf(db,date(2026,12,25)))).pages)
            for label in ["Vermögensentwicklung","2’500.00","2’800.00","2’770.00","+1.08 %","Gewinn / Kapital (einfach)"]:
                self.assertIn(label,text)
    def test_authenticated_attachment(self):
        from test_app import app
        c=app.test_client()
        self.assertEqual(c.get("/export/wealth.pdf").status_code,302)
        with c.session_transaction() as s:s["ok"]=True
        r=c.get("/export/wealth.pdf")
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.mimetype,"application/pdf")
        self.assertIn("attachment",r.headers["Content-Disposition"])
        self.assertEqual(r.headers["Cache-Control"],"no-store")
        self.assertTrue(r.data.startswith(b"%PDF-"))
        self.assertIn(b"Verm",c.get("/steering").data)
        self.assertEqual(c.get("/export").mimetype,"application/json")
