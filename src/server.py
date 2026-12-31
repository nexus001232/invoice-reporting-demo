"""Serve the invoice dashboard and its in-memory API over loopback."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from src.invoices import INVOICE_FIELDS, MAX_TOTAL_CENTS, build_report, export_csv, validate_invoices


ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
MAX_BODY_BYTES = 16 * 1024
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

    def _check_write_boundary(self, host):
        if self.headers.get_all(REQUEST_HEADER) != ["1"]:
            self._json(403, {"error": "Invalid request context"})
            return False
        origins = self.headers.get_all("Origin") or []
        if len(origins) != 1 or origins[0] != f"http://{host}":
            self._json(403, {"error": "Invalid request origin"})
            return False
        content_types = self.headers.get_all("Content-Type") or []
        content_type = content_types[0].split(";", 1)[0].strip().lower() if len(content_types) == 1 else ""
        if content_type != "application/json":
            self._json(415, {"error": "Content-Type must be application/json"})
            return False
        return True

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
        path = self.path.partition("?")[0]
        if path == "/":
            self._send(200, "text/html; charset=utf-8", self.server.index)
        elif path == "/api/report":
            self._json(200, build_report(self.server.snapshot()))
        elif path == "/api/export.csv":
            csv_bytes = export_csv(self.server.snapshot()).encode("utf-8")
            self._send(200, "text/csv; charset=utf-8", csv_bytes, attachment="invoices.csv")
        else:
            self._json(404, {"error": "Route not found"})

    def do_POST(self):
        host = self._check_host()
        if host is None:
            return
        if self.path.partition("?")[0] != "/api/invoices":
            self._json(404, {"error": "Route not found"})
            return
        if not self._check_write_boundary(host):
            return

        lengths = self.headers.get_all("Content-Length", [])
        if (
            self.headers.get("Transfer-Encoding") is not None
            or len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdigit()
        ):
            self._json(400, {"error": "A single valid Content-Length is required"})
            return
        length_text = lengths[0].lstrip("0") or "0"
        if len(length_text) > len(str(MAX_BODY_BYTES)) or int(length_text) > MAX_BODY_BYTES:
            self._json(400, {"error": f"Request body exceeds {MAX_BODY_BYTES} bytes"})
            return
        length = int(length_text)

        self.connection.settimeout(5)
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete body")
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError, TimeoutError):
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
            self.server.add_invoice(invoice)
        except ValueError as error:
            self._json(400, {"error": str(error)})
            return
        self._json(201, invoice)


class InvoiceServer(ThreadingHTTPServer):
    def __init__(self, port=8090):
        self.index = (ROOT / "static" / "index.html").read_bytes()
        self._rows = json.loads((ROOT / "data" / "sample_invoices.json").read_text(encoding="utf-8"))
        validate_invoices(self._rows)
        self._ids = {row["id"] for row in self._rows if "id" in row}
        self._total_cents = sum(row["amount_cents"] for row in self._rows if row["status"] != "void")
        self._lock = Lock()
        super().__init__((HOST, port), InvoiceHandler)

    def snapshot(self):
        with self._lock:
            return self._rows.copy()

    def add_invoice(self, invoice):
        validate_invoices([invoice])
        with self._lock:
            if len(self._rows) >= MAX_INVOICES:
                raise ValueError(f"Invoice limit reached ({MAX_INVOICES})")
            invoice_id = invoice.get("id")
            if invoice_id is not None and invoice_id in self._ids:
                raise ValueError(f"Duplicate invoice id: {invoice_id}")
            added_cents = 0 if invoice["status"] == "void" else invoice["amount_cents"]
            if self._total_cents + added_cents > MAX_TOTAL_CENTS:
                raise ValueError("Aggregate invoice total exceeds safe integer precision")
            self._rows.append(invoice)
            if invoice_id is not None:
                self._ids.add(invoice_id)
            self._total_cents += added_cents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8090, help="loopback port (default: 8090)")
    args = parser.parse_args()
    with InvoiceServer(args.port) as server:
        print(f"Invoice dashboard at http://{HOST}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
