import sqlite3
import unittest
from test_app import app, path
from pypdf import PdfReader
from io import BytesIO

class ReportArchive(unittest.TestCase):
    def test_archive_auth_csrf_and_immutable_download(self):
        c = app.test_client()
        self.assertEqual(c.get('/reports').status_code, 302)
        self.assertEqual(c.get('/reports/missing/download').status_code, 302)
        with c.session_transaction() as s:
            s['ok'] = True
            s['csrf'] = 'test-report-csrf'
        self.assertEqual(c.post('/reports/generate').status_code,403)
        first = c.post('/reports/generate',data={'csrf':'test-report-csrf'})
        self.assertEqual(first.status_code,303)
        rid = first.location.split('#report-')[1]
        download = '/reports/'+rid+'/download'
        a = c.get(download)
        self.assertEqual(a.status_code,200)
        self.assertGreater(len(PdfReader(BytesIO(a.data)).pages),0)
        # Modifying live data does not modify the archived bytes; new generation has a new ID.
        with sqlite3.connect(path) as db:
            db.execute("INSERT OR REPLACE INTO vi VALUES (?,?,?,?,?)",('B','2026-01-01',54321,100,''))
        second=c.post('/reports/generate',data={'csrf':'test-report-csrf'})
        self.assertNotEqual(first.location,second.location)
        self.assertEqual(c.get(download).data,a.data)
        self.assertIn(rid.encode(),c.get('/reports').data)
        self.assertEqual(c.get('/reports/missing/download').status_code,404)
