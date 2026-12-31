# Demo Walkthrough — Invoice & Cash-Flow Reporting

## 1. Start the local server

```sh
python3 -B -m src.server --port 8090
```

Open `http://127.0.0.1:8090`. All data is labeled **Synthetic Demo Data · In-Memory Only** (`data/sample_invoices.json`, 8 fictional invoices across 3 clients: `Acme Test Co`, `Globex Sample`, `Northwind Demo`).

## 2. Walkthrough (2 minutes)

1. **Cash-flow KPIs:** Confirm totals at top (`Paid: $5,030.00`, `Open: $2,740.00`, `Overdue: $1,420.00`, `Void: 1`).
2. **Actionable overdue triage:** Click the **Overdue** KPI card → the table filters immediately to the 2 overdue invoices (`DEMO-002`, `DEMO-008`) and reveals **Clear filters**.
3. **Client revenue drill-down:** Click any bar in **Revenue by client** (e.g., `Acme Test Co`) → the table narrows to that client's invoices (`aria-pressed="true"`). Click **Clear filters** to reset.
4. **Validation & error handling:** In **Add invoice**, submit an empty form or a duplicate ID (`DEMO-001`) → inline accessible error appears in `role="alert"` without mutating state.
5. **Valid invoice intake:** Add `DEMO-009` for `Northwind Demo`, `$1,250.50`, `Open`, due `2027-01-15` → totals, client bar chart, and table update immediately (`Showing 9 of 9 invoices`).
6. **Formula-safe CSV export:** Click **Export CSV** to download `invoices.csv` (any cell beginning with `=`, `+`, `-`, `@`, `\t`, or `\r` is prefixed with `'`).

## 3. Verify automated checks

```sh
python3 -B -m unittest discover -s tests -v
```

Covers strict validation, overdue/client aggregation, CSV formula neutralization, CSRF/Origin/Host/Content-Type rejection, security headers, and concurrent duplicate-POST race safety.
