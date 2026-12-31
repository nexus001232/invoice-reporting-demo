# Synthetic Engineering Task — Invoice Summary Formatter

Implement `summarize_invoices(rows)` in `src/invoices.py`:
- Input: iterable of dicts with keys `id` (str), `amount_cents` (int >= 0), `status` (`"paid" | "open" | "void"`).
- Reject negative `amount_cents` or unknown `status` with `ValueError`.
- Ignore `"void"` rows in `total_cents` and `open_cents`, but count them in `void_count`.
- Return dict: `{"paid_cents": int, "open_cents": int, "void_count": int, "total_cents": int}`.
- Must pass `python3 -B -m unittest discover -s tests -v`.
