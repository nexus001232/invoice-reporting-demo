"""Serve the invoice dashboard and its API over loopback (in-memory or optional SQLite)."""

import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from src.invoices import (
    INVOICE_FIELDS,
    MAX_TOTAL_CENTS,
    build_report,
    export_csv,
    parse_csv,
    validate_invoices,
)


ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
MAX_BODY_BYTES = 16 * 1024
MAX_CSV_BYTES = 64 * 1024
MAX_INVOICES = 1_000
REQUEST_HEADER = "X-Invoice-Request"
CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)


class InvoiceHandler(BaseHTTPRequestHandler):
    def _allowed_hosts(self):
        port = self.server.server_port
        return {f"{HOST}:{port}", f"localhost:{port}"}

    def _check_host(self):
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0] not in self._allowed_hosts():
            self._json(403, {"error": "Invalid request host"})
            return None
        return hosts[0]

    def _check_write_boundary(self, host, allowed_types):
        if self.headers.get_all(REQUEST_HEADER) != ["1"]:
            self._json(403, {"error": "Invalid request context"})
            return False
        origins = self.headers.get_all("Origin") or []
        if len(origins) != 1 or origins[0] != f"http://{host}":
            self._json(403, {"error": "Invalid request origin"})
            return False
        content_types = self.headers.get_all("Content-Type") or []
        content_type = content_types[0].split(";", 1)[0].strip().lower() if len(content_types) == 1 else ""
        if content_type not in allowed_types:
            self._json(415, {"error": f"Content-Type must be {' or '.join(sorted(allowed_types))}"})
            return False
        return True

    def _read_bounded_body(self, max_bytes):
        lengths = self.headers.get_all("Content-Length", [])
        if (
            self.headers.get("Transfer-Encoding") is not None
            or len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdigit()
        ):
            self._json(400, {"error": "A single valid Content-Length is required"})
            return None
        length_text = lengths[0].lstrip("0") or "0"
        if len(length_text) > len(str(max_bytes)) or int(length_text) > max_bytes:
            self._json(400, {"error": f"Request body exceeds {max_bytes} bytes"})
            return None
        length = int(length_text)
        self.connection.settimeout(5)
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete body")
            return body
        except (ValueError, TimeoutError):
            self._json(400, {"error": "Incomplete or timed-out request body"})
            return None

    def _send(self, status, content_type, body, *, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload):
        self._send(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

    def do_GET(self):
        if self._check_host() is None:
            return
        parts = urlsplit(self.path)
        path = parts.path
        if path == "/":
            self._send(200, "text/html; charset=utf-8", self.server.index)
        elif path == "/api/report":
            params = parse_qs(parts.query, keep_blank_values=True)
            as_of_values = params.get("as_of")
            as_of = as_of_values[0] if as_of_values else "2026-12-31"
            if as_of_values is not None and len(as_of_values) != 1:
                self._json(400, {"error": "as_of must be specified at most once"})
                return
            try:
                report = build_report(self.server.snapshot(), as_of=as_of)
            except ValueError as error:
                self._json(400, {"error": str(error)})
                return
            report["storage_mode"] = self.server.storage_mode
            self._json(200, report)
        elif path == "/api/export.csv":
            csv_bytes = export_csv(self.server.snapshot()).encode("utf-8")
            self._send(200, "text/csv; charset=utf-8", csv_bytes, attachment="invoices.csv")
        else:
            self._json(404, {"error": "Route not found"})

    def do_POST(self):
        host = self._check_host()
        if host is None:
            return
        path = self.path.partition("?")[0]
        if path == "/api/invoices":
            if not self._check_write_boundary(host, {"application/json"}):
                return
            body = self._read_bounded_body(MAX_BODY_BYTES)
            if body is None:
                return
            try:
                payload = json.loads(body.decode("utf-8"))
            except (ValueError, RecursionError):
                self._json(400, {"error": "Request body must contain a valid JSON invoice"})
                return
            if not isinstance(payload, dict):
                self._json(400, {"error": "Invoice must be a JSON object"})
                return
            invoice = {field: payload[field] for field in INVOICE_FIELDS if field in payload}
            for required in INVOICE_FIELDS:
                if required not in invoice:
                    self._json(400, {"error": f"Missing required field: {required}"})
                    return
            try:
                self.server.add_invoices([invoice])
            except ValueError as error:
                self._json(400, {"error": str(error)})
                return
            self._json(201, invoice)
        elif path == "/api/import.csv":
            if not self._check_write_boundary(host, {"text/csv", "text/plain"}):
                return
            body = self._read_bounded_body(MAX_CSV_BYTES)
            if body is None:
                return
            try:
                rows = parse_csv(body.decode("utf-8"))
                self.server.add_invoices(rows)
            except (UnicodeDecodeError, ValueError) as error:
                self._json(400, {"error": str(error)})
                return
            self._json(201, {"imported": len(rows)})
        else:
            self._json(404, {"error": "Route not found"})


class InvoiceServer(ThreadingHTTPServer):
    def __init__(self, port=8090, db_path=None):
        self.index = (ROOT / "static" / "index.html").read_bytes()
        self.db_path = Path(db_path) if db_path else None
        self.storage_mode = "sqlite" if self.db_path else "in-memory"
        self._conn = None
        if self.db_path:
            self._conn = self._init_sqlite(self.db_path)
            self._rows = self._load_sqlite_rows()
        else:
            self._rows = json.loads((ROOT / "data" / "sample_invoices.json").read_text(encoding="utf-8"))
        validate_invoices(self._rows)
        self._ids = {row["id"] for row in self._rows if "id" in row}
        self._total_cents = sum(row["amount_cents"] for row in self._rows if row["status"] != "void")
        self._lock = Lock()
        super().__init__((HOST, port), InvoiceHandler)

    def _init_sqlite(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invoices (
                id TEXT PRIMARY KEY,
                client TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                status TEXT NOT NULL CHECK (status IN ('paid', 'open', 'void')),
                due_date TEXT NOT NULL
            )
            """
        )
        return conn

    def _load_sqlite_rows(self):
        cur = self._conn.execute("SELECT id, client, amount_cents, status, due_date FROM invoices ORDER BY rowid")
        return [
            {"id": r[0], "client": r[1], "amount_cents": r[2], "status": r[3], "due_date": r[4]}
            for r in cur.fetchall()
        ]

    def server_close(self):
        try:
            super().server_close()
        finally:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def snapshot(self):
        with self._lock:
            if self._conn is not None:
                return self._load_sqlite_rows()
            return self._rows.copy()

    def add_invoice(self, invoice):
        self.add_invoices([invoice])

    def add_invoices(self, batch):
        """Atomically validate and insert one or more invoices (all-or-nothing)."""
        validate_invoices(batch)
        added_cents = sum(0 if inv["status"] == "void" else inv["amount_cents"] for inv in batch)
        with self._lock:
            if self._conn is not None:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    count, total = self._conn.execute(
                        "SELECT COUNT(*), COALESCE(SUM(CASE WHEN status != 'void' THEN amount_cents ELSE 0 END), 0) FROM invoices"
                    ).fetchone()
                    if count + len(batch) > MAX_INVOICES:
                        raise ValueError(f"Invoice limit reached ({MAX_INVOICES})")
                    if total + added_cents > MAX_TOTAL_CENTS:
                        raise ValueError("Aggregate invoice total exceeds safe integer precision")
                    try:
                        self._conn.executemany(
                            "INSERT INTO invoices (id, client, amount_cents, status, due_date) VALUES (?, ?, ?, ?, ?)",
                            [(i["id"], i["client"], i["amount_cents"], i["status"], i["due_date"]) for i in batch],
                        )
                    except sqlite3.IntegrityError:
                        raise ValueError("Duplicate invoice id") from None
                    self._conn.execute("COMMIT")
                except Exception:
                    if self._conn.in_transaction:
                        self._conn.execute("ROLLBACK")
                    raise
                return
            if len(self._rows) + len(batch) > MAX_INVOICES:
                raise ValueError(f"Invoice limit reached ({MAX_INVOICES})")
            for inv in batch:
                invoice_id = inv.get("id")
                if invoice_id is not None and invoice_id in self._ids:
                    raise ValueError(f"Duplicate invoice id: {invoice_id}")
            if self._total_cents + added_cents > MAX_TOTAL_CENTS:
                raise ValueError("Aggregate invoice total exceeds safe integer precision")
            self._rows.extend(batch)
            for inv in batch:
                if "id" in inv:
                    self._ids.add(inv["id"])
            self._total_cents += added_cents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8090, help="loopback port (default: 8090)")
    parser.add_argument("--db", default=None, help="optional SQLite file path for local persistence")
    args = parser.parse_args()
    with InvoiceServer(args.port, db_path=args.db) as server:
        print(f"Invoice dashboard ({server.storage_mode}) at http://{HOST}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
