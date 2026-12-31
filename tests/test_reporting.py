import csv
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

from src.invoices import build_report, export_csv, parse_csv, validate_invoices
from src.server import HOST, MAX_BODY_BYTES, REQUEST_HEADER, InvoiceServer


def invoice(**changes):
    return {
        "id": "TEST-001",
        "client": "Test Client",
        "amount_cents": 2000,
        "status": "open",
        "due_date": "2026-12-01",
        **changes,
    }


class ReportingTests(unittest.TestCase):
    def test_strict_validation(self):
        invalid = (
            ({"amount_cents": True}, "amount_cents"),
            ({"amount_cents": 25.0}, "amount_cents"),
            ({"amount_cents": 1_000_000_000_001}, "amount_cents"),
            ({"id": ""}, "id"),
            ({"client": "  "}, "client"),
            ({"due_date": "2026-02-29"}, "due_date"),
            ({"due_date": "20261201"}, "due_date"),
            ({"due_date": "2026-12-01T00:00:00"}, "due_date"),
        )
        for changes, field in invalid:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, field):
                validate_invoices([invoice(**changes)])
        with self.assertRaisesRegex(ValueError, "Duplicate invoice id"):
            validate_invoices([invoice(), invoice(client="Other Client")])
        validate_invoices([{"amount_cents": 0, "status": "open"}])

    def test_overdue_and_client_aggregation(self):
        rows = [
            invoice(client="B"),
            invoice(id="day-of", client="A", due_date="2026-12-31", amount_cents=400),
            invoice(id="paid", client="A", status="paid", amount_cents=600),
            invoice(id="void", client="B", status="void", amount_cents=800),
            invoice(id="future", client="B", due_date="2027-01-01", amount_cents=100),
        ]
        report = build_report(iter(rows))
        self.assertEqual(report["summary"], {
            "paid_cents": 600,
            "open_cents": 2500,
            "overdue_cents": 2000,
            "void_count": 1,
            "total_cents": 3100,
            "invoice_count": 5,
        })
        self.assertEqual(report["by_client"], [
            {"client": "A", "paid_cents": 600, "open_cents": 400, "total_cents": 1000},
            {"client": "B", "paid_cents": 0, "open_cents": 2100, "total_cents": 2100},
        ])
        self.assertEqual(
            [row["is_overdue"] for row in report["invoices"]],
            [True, False, False, False, False],
        )
        self.assertEqual(build_report(rows, as_of="2026-12-01")["summary"]["overdue_cents"], 0)
        self.assertNotIn("is_overdue", rows[0])

    def test_aging_buckets_and_as_of_query(self):
        rows = [
            invoice(id="cur", due_date="2026-12-31", amount_cents=100),
            invoice(id="d15", due_date="2026-12-16", amount_cents=200),
            invoice(id="d45", due_date="2026-11-16", amount_cents=300),
            invoice(id="d90", due_date="2026-10-02", amount_cents=400),
            invoice(id="paid-old", status="paid", due_date="2026-09-01", amount_cents=999),
        ]
        report = build_report(rows, as_of="2026-12-31")
        self.assertEqual(report["aging"], {
            "as_of": "2026-12-31",
            "current_cents": 100,
            "days_1_30_cents": 200,
            "days_31_60_cents": 300,
            "days_61_plus_cents": 400,
        })
        self.assertEqual(report["summary"]["overdue_cents"], 900)

    def test_csv_neutralizes_all_formula_prefixes(self):
        prefixes = ("=", "+", "-", "@", "\t", "\r")
        values = [prefix + 'demo,"value"' for prefix in prefixes]
        source = [invoice(id=value, client=value) for value in values]
        source.append(invoice(client="Ordinary Client"))
        with io.StringIO(export_csv(source), newline="") as output:
            rows = list(csv.DictReader(output))
        for row, value in zip(rows, values):
            self.assertEqual(row["id"], "'" + value)
            self.assertEqual(row["client"], "'" + value)
            self.assertEqual(row["amount_cents"], "2000")
        self.assertEqual(rows[-1]["client"], "Ordinary Client")


class InvoiceHTTPTests(unittest.TestCase):
    def setUp(self):
        self.server = InvoiceServer(port=0)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def origin(self):
        return f"http://{HOST}:{self.server.server_port}"

    def valid_post_headers(self):
        return {
            "Content-Type": "application/json",
            "Origin": self.origin(),
            REQUEST_HEADER: "1",
        }

    def request(self, method, path, body=None, headers=None):
        connection = HTTPConnection(HOST, self.server.server_port, timeout=3)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            with connection.getresponse() as response:
                return response.status, response.headers, response.read()
        finally:
            connection.close()

    def post_invoice(self, payload):
        return self.request("POST", "/api/invoices", json.dumps(payload), self.valid_post_headers())

    def test_dashboard_and_security_headers(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/html")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn(b"Synthetic Demo Data", body)
        self.assertNotIn(b"innerHTML", body)

        status, headers, body = self.request("GET", "/api/report")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/json")
        report = json.loads(body)
        self.assertEqual(report["summary"]["invoice_count"], 8)
        self.assertEqual([row["client"] for row in report["by_client"]],
                         ["Acme Test Co", "Globex Sample", "Northwind Demo"])
        self.assertEqual(sum(row["is_overdue"] for row in report["invoices"]), 2)

    def test_rejects_csrf_origin_context_host_and_content_type(self):
        body = json.dumps(invoice())

        # Missing X-Invoice-Request
        status, _, resp = self.request("POST", "/api/invoices", body, {
            "Content-Type": "application/json",
            "Origin": self.origin(),
        })
        self.assertEqual(status, 403)
        self.assertIn("context", json.loads(resp)["error"])

        # Missing Origin
        status, _, resp = self.request("POST", "/api/invoices", body, {
            "Content-Type": "application/json",
            REQUEST_HEADER: "1",
        })
        self.assertEqual(status, 403)
        self.assertIn("origin", json.loads(resp)["error"])

        # Cross-origin Origin
        status, _, resp = self.request("POST", "/api/invoices", body, {
            "Content-Type": "application/json",
            "Origin": "https://evil.example",
            REQUEST_HEADER: "1",
        })
        self.assertEqual(status, 403)
        self.assertIn("origin", json.loads(resp)["error"])

        # Wrong Content-Type
        status, _, resp = self.request("POST", "/api/invoices", body, {
            "Content-Type": "text/plain",
            "Origin": self.origin(),
            REQUEST_HEADER: "1",
        })
        self.assertEqual(status, 415)

        # Invalid Host (DNS rebinding guard)
        status, _, resp = self.request("GET", "/api/report", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("host", json.loads(resp)["error"])

        # Confirm zero rows were added
        _, _, report_body = self.request("GET", "/api/report")
        self.assertEqual(json.loads(report_body)["summary"]["invoice_count"], 8)

    def test_add_invoice_updates_report_and_csv(self):
        added = invoice(client="=Demo Formula")
        status, _, body = self.post_invoice(added)
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(body), added)

        status, _, body = self.request("GET", "/api/report")
        self.assertEqual(status, 200)
        report = json.loads(body)
        self.assertEqual(report["summary"]["invoice_count"], 9)
        self.assertEqual(report["invoices"][-1], dict(added, is_overdue=True))

        status, headers, body = self.request("GET", "/api/export.csv")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/csv")
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="invoices.csv"')
        rows = list(csv.DictReader(io.StringIO(body.decode("utf-8"), newline="")))
        self.assertEqual(len(rows), 9)
        self.assertEqual(rows[-1]["client"], "'=Demo Formula")

    def test_report_as_of_query_validation(self):
        status, _, body = self.request("GET", "/api/report?as_of=2026-10-01")
        self.assertEqual(status, 200)
        report = json.loads(body)
        self.assertEqual(report["aging"]["as_of"], "2026-10-01")
        self.assertEqual(report["summary"]["overdue_cents"], 0)

        status, _, body = self.request("GET", "/api/report?as_of=not-a-date")
        self.assertEqual(status, 400)
        self.assertIn("as_of", json.loads(body)["error"])

        status, _, body = self.request("GET", "/api/report?as_of=2026-12-31&as_of=2026-12-30")
        self.assertEqual(status, 400)
        self.assertIn("at most once", json.loads(body)["error"])

    def test_rejects_invalid_requests_without_adding_rows(self):
        for payload, message in [
            (invoice(amount_cents=False), "amount_cents"),
            (invoice(id="DEMO-001"), "Duplicate invoice id"),
            ({"id": "ONLY-ID"}, "Missing required field"),
            ([], "JSON object"),
        ]:
            with self.subTest(payload=payload):
                status, headers, body = self.post_invoice(payload)
                self.assertEqual(status, 400)
                self.assertEqual(headers.get_content_type(), "application/json")
                self.assertIn(message, json.loads(body)["error"])

        for payload, message in [
            (b"{", "valid JSON"),
            (b"x" * (MAX_BODY_BYTES + 1), "exceeds"),
        ]:
            status, _, body = self.request("POST", "/api/invoices", payload, self.valid_post_headers())
            self.assertEqual(status, 400)
            self.assertIn(message, json.loads(body)["error"])
        _, _, body = self.request("GET", "/api/report")
        self.assertEqual(json.loads(body)["summary"]["invoice_count"], 8)

    def test_simultaneous_duplicate_posts(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(self.post_invoice, [invoice(), invoice()]))
        self.assertEqual(sorted(status for status, _, _ in responses), [201, 400])
        _, _, body = self.request("GET", "/api/report")
        self.assertEqual(json.loads(body)["summary"]["invoice_count"], 9)

    def test_csv_bulk_import_atomic_and_csrf_guarded(self):
        csv_headers = {
            "Content-Type": "text/csv",
            "Origin": self.origin(),
            REQUEST_HEADER: "1",
        }
        # Reject missing CSRF header on CSV import
        status, _, _ = self.request("POST", "/api/import.csv", "id,client,amount_cents,status,due_date\n", {"Content-Type": "text/csv", "Origin": self.origin()})
        self.assertEqual(status, 403)

        # Atomic rollback: row 2 valid, row 3 invalid -> 0 rows added
        bad_csv = (
            "id,client,amount_cents,status,due_date\n"
            "IMP-1,Client A,1500,open,2027-01-10\n"
            "IMP-2,Client B,-5,open,2027-01-10\n"
        )
        status, _, body = self.request("POST", "/api/import.csv", bad_csv, csv_headers)
        self.assertEqual(status, 400)
        self.assertIn("Row 3", json.loads(body)["error"])
        _, _, rep = self.request("GET", "/api/report")
        self.assertEqual(json.loads(rep)["summary"]["invoice_count"], 8)

        # Valid bulk import including raw formula-prefixed client name (preserved intact, neutralized on export)
        good_csv = (
            "id,client,amount_cents,status,due_date\n"
            "IMP-1,=Formula Corp,1500,open,2027-01-10\n"
            "IMP-2,Studio Two,2500,paid,2026-12-15\n"
        )
        status, _, body = self.request("POST", "/api/import.csv", good_csv, csv_headers)
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(body)["imported"], 2)
        _, _, rep = self.request("GET", "/api/report")
        data = json.loads(rep)
        self.assertEqual(data["summary"]["invoice_count"], 10)
        self.assertEqual(data["invoices"][-2]["client"], "=Formula Corp")

        # Duplicate headers rejected
        dup_hdr = "id,id,client,amount_cents,status,due_date\nX,X,A,100,open,2027-01-01\n"
        status, _, body = self.request("POST", "/api/import.csv", dup_hdr, csv_headers)
        self.assertEqual(status, 400)
        self.assertIn("duplicate column", json.loads(body)["error"].lower())

        # Re-export neutralizes formula prefix
        _, _, exported = self.request("GET", "/api/export.csv")
        self.assertIn("'=Formula Corp", exported.decode("utf-8"))

    def test_sqlite_persistence_across_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "invoices.sqlite3"
            srv1 = InvoiceServer(port=0, db_path=db_file)
            try:
                self.assertEqual(srv1.storage_mode, "sqlite")
                srv1.add_invoices([invoice(id="SQL-1", client="Persist Co", amount_cents=4200)])
            finally:
                srv1.server_close()

            srv2 = InvoiceServer(port=0, db_path=db_file)
            try:
                rows = srv2.snapshot()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["id"], "SQL-1")
                self.assertEqual(rows[0]["amount_cents"], 4200)
                with self.assertRaisesRegex(ValueError, "Duplicate invoice id"):
                    srv2.add_invoices([invoice(id="SQL-1")])
            finally:
                srv2.server_close()


if __name__ == "__main__":
    unittest.main()
