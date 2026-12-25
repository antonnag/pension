import io, sqlite3, unittest
from datetime import date
from pypdf import PdfReader
from test_app import app, path
from accounts import registry
from planning import snapshot
import finance
from wealth_pdf import report_data, build_pdf

class MortgageReserve(unittest.TestCase):
    def test_role_and_effective_history_and_pdf(self):
        c=app.test_client()
        with c.session_transaction() as s:s.update(ok=True,csrf="test-reserve")
        with sqlite3.connect(path) as db:
            for t in ("tx","tx_flags","account_registry","account_role","positions","vi","batch"):
                db.execute("delete from "+t)
            db.executemany("insert into account_registry values(?,?,?,?,?)",[
                ("main","Raiffeisen","fake-main","Privatkonto",1),
                ("reserve","Raiffeisen","fake-reserve","Zinsreserve",1)])
            db.executemany("insert into positions values(?,?,?,?)",[
                ("main","2026-08-31",1000000,"Import"),
                ("reserve","2026-08-31",80000,"Import"),
                ("main","2026-12-23",900000,"Import"),
                ("reserve","2026-12-23",150000,"Import")])
            data=[("main","a","2026-08-01",-80000,"Dauerauftrag","","Sonstige Ausgaben"),
                  ("reserve","b","2026-08-01",80000,"Gutschrift","","Sonstige Gutschrift"),
                  ("reserve","c","2026-09-30",-250000,"Belastung Zins Basiskredit Hypothek","","Sonstige Ausgaben"),
                  ("reserve","d","2026-12-01",80000,"Gutschrift","","Sonstige Gutschrift")]
            db.executemany("insert into tx(ac,uid,d,v,t,card,kind) values(?,?,?,?,?,?,?)",data)
            db.executemany("insert into tx_flags values(?,?,?)",[(a,u,"Prüfen") for a,u,*_ in data])
        try:
            r=c.post("/imports",data=dict(action="account",csrf="test-reserve",ac="reserve",label="Zinsreserve",included="on",role="mortgage_reserve"),follow_redirects=True)
            self.assertIn(b"Hypothekenreserve",r.data)
            with sqlite3.connect(path) as db:
                self.assertEqual(registry(db)["reserve"]["role"],"mortgage_reserve")
                self.assertEqual(registry(db)["reserve"]["included"],True)
                _,tot=snapshot(db,"2026-12-25")
                self.assertEqual((tot["cash"],tot["reserve"],tot["free"],tot["net"]),(900000,150000,900000,1050000))
                rows={x["uid"]:x for x in finance.rows(db)}
                self.assertEqual([rows[k]["kind"] for k in "abcd"],["Übertrag","Übertrag","Fixkosten","Übertrag"])
                self.assertEqual([x["uid"] for x in finance.rows_for_actual(db)],["c"])
                self.assertEqual(db.execute("select kind from tx where uid='a'").fetchone()[0],"Sonstige Ausgaben")
                points,groups,_=report_data(db,date(2026,12,25))
                self.assertEqual(points[-1]["totals"],tot)
                self.assertEqual(points[1]["totals"]["reserve"],80000)
                self.assertIn("reserve",[k for k,_,_ in groups])
                pdf=PdfReader(io.BytesIO(build_pdf(db,date(2026,12,25))))
                text=" ".join(p.extract_text() for p in pdf.pages)
                self.assertIn("Hypothekenreserve",text)
                self.assertIn("1’500.00",text)
                self.assertIn("Zinsreserve",text)
            self.assertIn(b"Hypothekenreserve",c.get("/steering").data)
            self.assertIn(b"Hypothekenreserve",c.get("/planung").data)
            c.post("/imports",data=dict(action="account",csrf="test-reserve",ac="reserve",label="Zinsreserve",included="on",role="ordinary"))
            with sqlite3.connect(path) as db:
                self.assertEqual(snapshot(db,"2026-12-25")[1]["cash"],1050000)
                self.assertEqual({x["uid"]:x["kind"] for x in finance.rows(db)}["a"],"Sonstige Ausgaben")
        finally:
            with sqlite3.connect(path) as db:
                for t in ("tx","tx_flags","account_registry","account_role","positions","vi","batch"):
                    db.execute("delete from "+t)
