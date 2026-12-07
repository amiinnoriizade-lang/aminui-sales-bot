import os
import sqlite3
import tempfile
import unittest
from datetime import date

from app.db import SCHEMA
from app.telegram_finance import (
    finance_add_adjustment,
    finance_add_expense,
    finance_summary,
    reconciliation_list,
    reconciliation_receipt,
    reconciliation_update,
)


class TestTelegramFinance(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        conn.execute(
            """INSERT INTO orders(telegram_id,plan_code,username,protocol,inbound_id,
            volume_gb,months,amount,status,receipt_file_id)
            VALUES(1001,'basic','buyer-vpn','vless',1,10,1,100000,'paid',NULL)"""
        )
        conn.commit()
        conn.close()
        self.today = date.today().isoformat()

    def tearDown(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def test_summary_calculates_profit_cash_and_daily_sales(self):
        finance_add_expense(self.path, "سرور", 20000, self.today, "provider", "ماهانه", "admin")
        finance_add_adjustment(self.path, "other_income", "درآمد متفرقه", 5000, "R-1", "", "admin")
        finance_add_adjustment(self.path, "refund", "برگشت وجه", 3000, "R-2", "", "admin")
        conn = sqlite3.connect(self.path)
        conn.execute(
            """INSERT INTO representative_finance_ledger
            (representative_id,entry_type,amount,entry_key,description,actor)
            VALUES(1,'commission',10000,'commission:test','کمیسیون','system')"""
        )
        conn.execute(
            """INSERT INTO representative_settlements
            (representative_id,amount,status) VALUES(1,15000,'paid')"""
        )
        conn.commit()
        conn.close()
        x = finance_summary(self.path, self.today, self.today)
        self.assertEqual(x["revenue"], 100000)
        self.assertEqual(x["expenses"], 20000)
        self.assertEqual(x["gross_profit"], 80000)
        self.assertEqual(x["commissions"], 10000)
        self.assertEqual(x["after_commission"], 70000)
        self.assertEqual(x["net_cash"], 67000)
        self.assertEqual(x["unmatched"], 1)
        self.assertEqual(len(x["daily"]), 1)

    def test_expense_and_adjustment_inputs_are_validated(self):
        with self.assertRaises(ValueError):
            finance_add_expense(self.path, "", 100, self.today)
        with self.assertRaises(ValueError):
            finance_add_expense(self.path, "سرور", 0, self.today)
        with self.assertRaises(ValueError):
            finance_add_adjustment(self.path, "unknown", "test", 100)
        with self.assertRaises(ValueError):
            finance_summary(self.path, "not-a-date", self.today)

    def test_payment_reconciliation_is_listed_and_updated(self):
        rows = reconciliation_list(self.path)
        self.assertEqual(len(rows), 1)
        item = rows[0]
        self.assertEqual(item["status"], "needs_review")
        self.assertEqual(reconciliation_receipt(self.path, item["id"])["order_id"], item["order_id"])
        reconciliation_update(self.path, item["id"], "matched", "BANK-123", "تطبیق شد", "admin")
        self.assertEqual(reconciliation_list(self.path), [])
        with self.assertRaises(ValueError):
            reconciliation_update(self.path, item["id"], "invalid")


if __name__ == "__main__":
    unittest.main()
