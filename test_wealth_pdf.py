import io
import sqlite3
import unittest
from datetime import date
from pypdf import PdfReader
from wealth_pdf import build_pdf, report_data, month_end
from planning import SCHEMA
from accounts import SCHEMA as ACCOUNT_SCHEMA

class WealthPDF(unittest.TestCase):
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
            self.assertNotIn("VIAC A",points[-2]["pos"])
            reader=PdfReader(io.BytesIO(build_pdf(db,date(2026,12,25))))
            text="\n".join(p.extract_text() for p in reader.pages)
            for value in ("Vermögensübersicht","25.12.2026","Familienkonto","UBS Privat","VIAC A","Säule 3a B","Ohne Saldo","n. v. / Datenbasis","+500.00"):
                self.assertIn(value,text)
            self.assertNotIn("Kreditkarte\n",text)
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
