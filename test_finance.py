from test_app import app, path
from finance import *
import io, unittest
from imports import read


class Controls(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.client = app.test_client()
        with self.client.session_transaction() as s:
            s.update(ok=True, csrf="unit")

    def tearDown(self):
        for t in (
            "tx",
            "entries",
            "rules",
            "overrides",
            "batch",
            "mapping",
            "mortgages",
            "positions",
            "audit", "account_registry","import_files","tx_flags","recurring_reviews","month_baseline",
        ):
            self.db.execute("delete from " + t)
        self.db.commit()
        self.db.close()

    def add(self, ac, uid, d, v, label):
        self.db.execute(
            "insert into tx values(?,?,?,?,?,'','Offen')", (ac, uid, d, v, label)
        )
        self.db.commit()

    def post(self, area, action, **data):
        return self.client.post(
            "/" + area,
            data=dict(csrf="unit", action=action, **data),
            follow_redirects=True,
        )

    def test_transfer(self):
        self.add("UBS Privat A", "a", "2025-01-01", -555, "a")
        self.add("ZKB Privat A", "b", "2025-01-03", 555, "b")
        x = rows(self.db)[0]
        self.assertTrue(x["pair"])
        self.post("review", "pair", id=x["id"], pair=x["pair"])
        self.assertEqual([x["kind"] for x in rows(self.db)], ["Übertrag"] * 2)
        self.assertEqual(calc(rows(self.db), [], {}, [], "2025-01")["spent"], 0)

    def test_ambiguous(self):
        for i, v in enumerate([-100, 100, 100]):
            self.add(str(i), str(i), "2025-04-01", v, "x")
        self.assertFalse(any(x["pair"] for x in rows(self.db)))

    def test_learning(self):
        for i in range(3):
            self.add("Raiffeisen Privat B", str(i), f"2025-0{i+1}-02", -300, "LSV Demo")
        self.assertEqual(recurring(rows(self.db))[0]["step"], 1)
        self.post(
            "review",
            "classify",
            id=rows(self.db)[0]["id"],
            learn="on",
            kind="Fixkosten",
        )
        self.post(
            "",
            "import",
            account="",
            files=(
                io.BytesIO(
                    b"IBAN;Booked At;Text;Credit/Debit Amount;Balance\nXX;2025-04-01;LSV Demo;-3;10\nXX;2025-04-02;LSV Demo;3;13"
                ),
                "test.csv",
            ),
        )
        self.assertEqual(
            [x["kind"] for x in rows(self.db)], ["Sonstige Gutschrift"] + ["Fixkosten"] * 4
        )
        self.assertIn(
            b"4 Buchungen", self.client.get("/transactions?q=demo&kind=Fixkosten").data
        )
        self.assertNotIn(b"Demo", self.client.get("/export").data)

    def test_plans(self):
        self.post(
            "budget",
            "entry",
            label="Trip",
            kind="Ferien",
            amount=300,
            first="2032-01",
            last="",
            step=1,
        )
        self.post(
            "forecast",
            "entry",
            label="Costs",
            kind="Fixkosten",
            amount=100,
            first="2032-01",
            last="2032-03",
            step=1,
        )
        e = list(self.db.execute("select * from entries"))
        self.assertEqual(calc([], e, {}, [], "2032-01")["flow"], -40000)
        self.assertEqual(calc([], e, {}, [], "2032-02")["flow"], -10000)
        self.post(
            "budget",
            "override",
            month="2032-02",
            **{k: ("0" if k == "Fixkosten" else "") for k in KINDS},
        )
        self.assertEqual(
            self.client.get("/export").json["monthly_overrides"]["2032-02"][
                "Fixkosten"
            ],
            0,
        )
        self.assertEqual(
            calc([], e, {}, [], "2032-02", {"2032-02": {"Fixkosten": 0}})["flow"], 0
        )

    def test_mortgage(self):
        self.post(
            "mortgage",
            "loan",
            ac="Hypothek A",
            date="2020-01-01",
            amount=120000,
            rate=1,
            until="2020-01",
            next_rate=2,
            amort=1000,
        )
        positions, total = snapshot(self.db, "2020-01-01")
        loans = list(self.db.execute("select * from mortgages"))
        self.assertEqual(total["net"], -12000000)
        self.assertEqual(calc([], [], positions, loans, "2020-01")["flow"], -110000)
        self.assertEqual(calc([], [], positions, loans, "2020-02")["interest"], 19833)

    def test_permissions(self):
        anon = app.test_client()
        for area in NAV:
            self.assertEqual(anon.get("/" + area).status_code, 302)
            self.assertEqual(self.client.get("/" + area).status_code, 200)
        self.assertEqual(self.client.post("/forecast").status_code, 403)
        self.assertTrue(
            self.db.execute(
                "select count(*) from audit where route='/export'"
            ).fetchone()[0]
        )
        self.assertNotIn("audit", self.client.get("/export").json)
