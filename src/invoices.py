"""Validation, reporting, and CSV export for invoice rows."""

import csv
import io
import re
from collections.abc import Mapping
from datetime import date


INVOICE_FIELDS = ("id", "client", "amount_cents", "status", "due_date")
MAX_AMOUNT_CENTS = 1_000_000_000_000  # $10B per invoice
MAX_TOTAL_CENTS = 9_007_199_254_740_991  # JavaScript Number.MAX_SAFE_INTEGER


def _parse_date(value, field):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError(f"{field} must be a valid date in YYYY-MM-DD format")


def validate_invoices(rows):
    """Validate required amount and status and any supplied invoice details."""
    ids = set()
    running_total = 0
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("Each invoice must be an object")
        amount = row.get("amount_cents")
        if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0 or amount > MAX_AMOUNT_CENTS:
            raise ValueError(f"amount_cents must be an integer between 0 and {MAX_AMOUNT_CENTS}")
        if row.get("status") not in ("paid", "open", "void"):
            raise ValueError("status must be paid, open, or void")
        if row["status"] != "void":
            running_total += amount
            if running_total > MAX_TOTAL_CENTS:
                raise ValueError("Aggregate invoice total exceeds safe integer precision")
        for field in ("id", "client"):
            if field in row:
                value = row[field]
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{field} must be a non-empty string")
                try:
                    value.encode("utf-8")
                except UnicodeEncodeError:
                    raise ValueError(f"{field} must contain valid Unicode text") from None
        if "id" in row:
            invoice_id = row["id"]
            if invoice_id in ids:
                raise ValueError(f"Duplicate invoice id: {invoice_id}")
            ids.add(invoice_id)
        if "due_date" in row:
            _parse_date(row["due_date"], "due_date")


def _summarize(rows):
    paid = open_amount = void_count = 0
    for row in rows:
        if row["status"] == "paid":
            paid += row["amount_cents"]
        elif row["status"] == "open":
            open_amount += row["amount_cents"]
        else:
            void_count += 1
    return {
        "paid_cents": paid,
        "open_cents": open_amount,
        "void_count": void_count,
        "total_cents": paid + open_amount,
    }


def summarize_invoices(rows):
    """Return the original four summary fields."""
    rows = list(rows)
    validate_invoices(rows)
    return _summarize(rows)


def build_report(rows, as_of="2026-12-31"):
    """Report open invoices due strictly before the supplied reporting date."""
    cutoff = _parse_date(as_of, "as_of")
    rows = list(rows)
    validate_invoices(rows)
    summary = _summarize(rows)
    summary.update(overdue_cents=0, invoice_count=len(rows))
    aging = {
        "as_of": as_of,
        "current_cents": 0,
        "days_1_30_cents": 0,
        "days_31_60_cents": 0,
        "days_61_plus_cents": 0,
    }
    clients = {}
    invoices = []
    for row in rows:
        status = row["status"]
        due_date = row.get("due_date")
        days_past = (cutoff - date.fromisoformat(due_date)).days if due_date is not None else 0
        overdue = status == "open" and due_date is not None and days_past > 0
        invoices.append(dict(row, is_overdue=overdue))
        amount = row["amount_cents"]
        if status == "open":
            if not overdue:
                aging["current_cents"] += amount
            elif days_past <= 30:
                aging["days_1_30_cents"] += amount
            elif days_past <= 60:
                aging["days_31_60_cents"] += amount
            else:
                aging["days_61_plus_cents"] += amount
        if overdue:
            summary["overdue_cents"] += amount

        if "client" in row:
            client = row["client"]
            totals = clients.setdefault(
                client, dict(client=client, paid_cents=0, open_cents=0, total_cents=0)
            )
            if status != "void":
                totals[f"{status}_cents"] += amount
                totals["total_cents"] += amount

    return {
        "summary": summary,
        "aging": aging,
        "by_client": [clients[client] for client in sorted(clients)],
        "invoices": invoices,
    }


def parse_csv(text):
    """Parse strict RFC-style CSV text into validated invoice dicts with 1-based row errors."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("CSV payload is empty")
    try:
        rows_iter = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except csv.Error as err:
        raise ValueError(f"Malformed CSV: {err}") from None
    if not rows_iter:
        raise ValueError("CSV payload is empty")
    header = rows_iter[0]
    if len(header) != len(set(header)):
        raise ValueError("CSV contains duplicate column headers")
    missing = [f for f in INVOICE_FIELDS if f not in header]
    if missing:
        raise ValueError(f"CSV missing required columns: {', '.join(missing)}")
    col_idx = {name: i for i, name in enumerate(header)}
    parsed = []
    seen_ids = set()
    for row_num, cells in enumerate(rows_iter[1:], start=2):
        if len(cells) != len(header):
            raise ValueError(f"Row {row_num}: expected {len(header)} columns, got {len(cells)}")
        amt_str = cells[col_idx["amount_cents"]].strip()
        if not re.fullmatch(r"[0-9]+", amt_str):
            raise ValueError(f"Row {row_num}: amount_cents must be a non-negative integer")
        row = {
            "id": cells[col_idx["id"]],
            "client": cells[col_idx["client"]],
            "amount_cents": int(amt_str),
            "status": cells[col_idx["status"]].strip().lower(),
            "due_date": cells[col_idx["due_date"]].strip(),
        }
        try:
            validate_invoices([row])
        except ValueError as err:
            raise ValueError(f"Row {row_num}: {err}") from None
        if row["id"] in seen_ids:
            raise ValueError(f"Row {row_num}: Duplicate invoice id: {row['id']}")
        seen_ids.add(row["id"])
        parsed.append(row)
    if not parsed:
        raise ValueError("CSV contains no invoice rows")
    validate_invoices(parsed)
    return parsed


def export_csv(rows):
    """Return CSV with any spreadsheet formula prefixes neutralized."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(INVOICE_FIELDS)
    for row in rows:
        cells = [str(row.get(field, "")) for field in INVOICE_FIELDS]
        writer.writerow(
            ["'" + cell if cell.startswith(("=", "+", "-", "@", "\t", "\r")) else cell for cell in cells]
        )
    return output.getvalue()
