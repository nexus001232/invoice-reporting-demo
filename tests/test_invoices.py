import unittest
from src.invoices import summarize_invoices


class InvoiceSummaryTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(
            summarize_invoices([]),
            {"paid_cents": 0, "open_cents": 0, "void_count": 0, "total_cents": 0},
        )

    def test_mixed_statuses(self):
        rows = [
            {"id": "inv-1", "amount_cents": 1500, "status": "paid"},
            {"id": "inv-2", "amount_cents": 2500, "status": "open"},
            {"id": "inv-3", "amount_cents": 9999, "status": "void"},
        ]
        self.assertEqual(
            summarize_invoices(rows),
            {"paid_cents": 1500, "open_cents": 2500, "void_count": 1, "total_cents": 4000},
        )

    def test_rejects_negative_amount(self):
        with self.assertRaises(ValueError):
            summarize_invoices([{"id": "inv-x", "amount_cents": -1, "status": "paid"}])

    def test_rejects_unknown_status(self):
        with self.assertRaises(ValueError):
            summarize_invoices([{"id": "inv-y", "amount_cents": 100, "status": "pending"}])


if __name__ == "__main__":
    unittest.main()
