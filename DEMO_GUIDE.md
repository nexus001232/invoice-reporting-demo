# Invoice & Business Reporting Tool

## Run the demo

From the repository root, run the following with Python 3.10 or later.

```sh
python3 -B -m src.server
```

Open [http://127.0.0.1:8090](http://127.0.0.1:8090). To use another port, pass `--port 8091`. The server listens on IPv4 loopback.

The dashboard opens with eight synthetic demo invoices across three fictional clients. Search or filter the invoice table, add an invoice, or download all invoices as CSV. Amounts are displayed in USD. The demo reports as of December 31, 2026. An open invoice is overdue when its due date falls before that date.

## How it works

- `src/invoices.py` validates invoice rows, aggregates the report, and escapes spreadsheet formula prefixes in CSV exports.
- `src/server.py` serves the dashboard and JSON and CSV endpoints through Python’s standard-library HTTP server.
- `static/index.html` contains the dashboard, filters, and invoice form in a single page.

The server loads **synthetic demo data** from `data/sample_invoices.json`. All edits are **in-memory writes only** and are shared by tabs connected to the same server process. Restarting the server restores the eight sample invoices.

## Run the tests

```sh
python3 -B -m unittest discover -s tests -v
```
