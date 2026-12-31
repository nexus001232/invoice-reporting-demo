# Invoice & Cash-Flow Reporting Demo

Zero-dependency Python 3 + responsive HTML/CSS/JS invoice reporting workbench built as a sanitized, client-ready portfolio demonstration.

## Commercial Buyer Problem Addressed

Small agencies, freelance studios, and boutique service businesses routinely track client invoices in fragile spreadsheets where:
- **Overdue exposure is hidden** until cash-flow is already tight.
- **Manual spreadsheet edits introduce silent errors** (duplicate invoice IDs, malformed dates, negative or non-integer currency math, or broken totals).
- **CSV exports from untrusted client names create spreadsheet formula-injection risk** (`=`, `+`, `-`, `@` payloads).
- **Heavy SaaS ERP/accounting tools** are overkill or lock client data behind recurring subscriptions for simple internal ops reporting.

This prototype demonstrates how a **clean, auditable, zero-dependency internal tool** can solve intake validation, per-client revenue visibility, overdue triage, and safe CSV export—while keeping security boundaries explicit and verifiable.

## Quickstart

Requires **Python 3.10+** (zero third-party packages).

```sh
# 1. Run deterministic verifier (unit tests + static security + UI CSS checks)
python3 -B scripts/verify_commercial.py

# 2. Launch the loopback demo server (in-memory synthetic demo data)
python3 -B -m src.server --port 8090

# 3. Optional: launch with local SQLite persistence (survives restarts)
python3 -B -m src.server --port 8090 --db ./local-invoices.sqlite3
```

Open `http://127.0.0.1:8090` in a browser. See [DEMO_GUIDE.md](DEMO_GUIDE.md) for the step-by-step walkthrough.

## Security & Reliability Controls

- **Loopback-only listener:** Binds strictly to `127.0.0.1`.
- **Host & CSRF boundary (`403` fail-closed):** Every request validates `Host` (`127.0.0.1:<port>` or `localhost:<port>`). `POST /api/invoices` requires matching `Origin` + `X-Invoice-Request: 1` + `Content-Type: application/json` (`415` otherwise).
- **Bounded request handling:** Rejects `Transfer-Encoding`, enforces single ASCII `Content-Length <= 16 KiB`, `5s` socket timeout, thread-safe `Lock` + `O(1)` duplicate-ID guard.
- **Response hardening:** `Content-Security-Policy`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`.
- **XSS & CSV injection defense:** Frontend renders strictly via `textContent` / DOM APIs (zero `innerHTML`); CSV export neutralizes leading `=`, `+`, `-`, `@`, `\t`, `\r` with `'`.

## Honest Limitations (Demo Scope)

- **Optional local SQLite persistence (`--db <path>`):** Default mode uses 8 fictional in-memory invoices for zero-residue demos; passing `--db` enables WAL-mode SQLite persistence with atomic transactions.
- **Atomic CSV bulk import (`POST /api/import.csv`):** Validates all rows before inserting (zero partial writes on error, exact row-number error messages, safe formula-prefix round-tripping).
- **No user authentication:** Intended strictly for single-user loopback use; multi-user deployment requires session auth and TLS termination.
- **Fixed reporting cutoff (`2026-12-31`):** Configurable in `build_report(rows, as_of=...)`, fixed in the demo UI for deterministic walkthroughs.
