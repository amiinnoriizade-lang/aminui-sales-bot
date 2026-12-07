import os
import sqlite3
import tempfile
import unittest

from app.db import SCHEMA
from app.telegram_payments import (
    stars_amount_for_toman,
    register_stars_invoice,
    validate_stars_precheckout,
    record_stars_payment,
    stars_refund_details,
    mark_stars_refunded,
)


class TestTelegramStarsPayments(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        conn.execute(
            """INSERT INTO orders(id,telegram_id,plan_code,username,protocol,inbound_id,
            volume_gb,months,amount,status) VALUES(1,123,'p1','alice','vless',1,10,1,100000,'awaiting_receipt')"""
        )
        conn.execute(
            """INSERT INTO sales_automation_jobs(order_id,telegram_id,event_key,due_at)
            VALUES(1,123,'payment_24h','2099-01-01 00:00:00')"""
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def test_toman_to_stars_uses_merchant_rate_and_rounds_up(self):
        self.assertEqual(stars_amount_for_toman(100000, 1), 100)
        self.assertEqual(stars_amount_for_toman(1001, 1), 2)
        self.assertEqual(stars_amount_for_toman(100000, 2), 200)

    def test_invalid_amount_or_rate_rejected(self):
        for amount, rate in ((0, 1), (-1, 1), (100, 0), (100, 1001), ("x", 1)):
            with self.subTest(amount=amount, rate=rate):
                with self.assertRaises(ValueError):
                    stars_amount_for_toman(amount, rate)

    def test_invoice_is_bound_to_owner_and_waiting_order(self):
        payload = register_stars_invoice(self.path, 1, 123, 100)
        self.assertTrue(validate_stars_precheckout(self.path, 123, payload, "XTR", 100))
        self.assertFalse(validate_stars_precheckout(self.path, 456, payload, "XTR", 100))
        self.assertFalse(validate_stars_precheckout(self.path, 123, payload, "USD", 100))
        self.assertFalse(validate_stars_precheckout(self.path, 123, payload, "XTR", 99))

    def test_payment_is_recorded_once_and_marks_order_for_review(self):
        payload = register_stars_invoice(self.path, 1, 123, 100)
        result = record_stars_payment(self.path, 123, payload, "XTR", 100, "charge-1", "provider-1")
        self.assertEqual(result, "paid")
        self.assertEqual(
            record_stars_payment(self.path, 123, payload, "XTR", 100, "charge-1", "provider-1"),
            "duplicate",
        )
        conn = sqlite3.connect(self.path)
        order = conn.execute("SELECT status,paid_at FROM orders WHERE id=1").fetchone()
        payment = conn.execute(
            "SELECT status,telegram_charge_id FROM telegram_star_payments WHERE order_id=1"
        ).fetchone()
        reconciliation = conn.execute(
            "SELECT method,status,amount FROM payment_reconciliations WHERE order_id=1"
        ).fetchone()
        jobs = conn.execute("SELECT status FROM sales_automation_jobs WHERE order_id=1").fetchone()
        conn.close()
        self.assertEqual(order[0], "review")
        self.assertIsNotNone(order[1])
        self.assertEqual(payment, ("paid", "charge-1"))
        self.assertEqual(reconciliation, ("telegram_stars", "matched", 100000))
        self.assertEqual(jobs[0], "cancelled")

    def test_charge_cannot_be_reused_for_another_payload(self):
        payload = register_stars_invoice(self.path, 1, 123, 100)
        record_stars_payment(self.path, 123, payload, "XTR", 100, "charge-1")
        with self.assertRaises(ValueError):
            record_stars_payment(self.path, 123, "other-payload", "XTR", 100, "charge-1")

    def test_order_cannot_receive_an_invoice_after_leaving_pending_state(self):
        conn = sqlite3.connect(self.path)
        conn.execute("UPDATE orders SET status='review' WHERE id=1")
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            register_stars_invoice(self.path, 1, 123, 100)

    def test_refund_is_only_allowed_before_provisioning(self):
        payload = register_stars_invoice(self.path, 1, 123, 100)
        record_stars_payment(self.path, 123, payload, "XTR", 100, "charge-refund")
        details = stars_refund_details(self.path, 1)
        self.assertEqual(details["telegram_charge_id"], "charge-refund")
        mark_stars_refunded(self.path, 1, "charge-refund", "admin-1")
        self.assertIsNone(stars_refund_details(self.path, 1))
        conn = sqlite3.connect(self.path)
        order_status = conn.execute("SELECT status FROM orders WHERE id=1").fetchone()[0]
        payment_status = conn.execute("SELECT status FROM telegram_star_payments WHERE order_id=1").fetchone()[0]
        redemption = conn.execute("SELECT COUNT(*) FROM promotion_redemptions WHERE order_id=1 AND status='reserved'").fetchone()[0]
        conn.close()
        self.assertEqual(order_status, "rejected")
        self.assertEqual(payment_status, "refunded")
        self.assertEqual(redemption, 0)

    def test_refund_is_blocked_after_account_delivery(self):
        payload = register_stars_invoice(self.path, 1, 123, 100)
        record_stars_payment(self.path, 123, payload, "XTR", 100, "charge-delivered")
        conn = sqlite3.connect(self.path)
        conn.execute("UPDATE orders SET status='paid' WHERE id=1")
        conn.commit()
        conn.close()
        self.assertIsNone(stars_refund_details(self.path, 1))
        with self.assertRaises(ValueError):
            mark_stars_refunded(self.path, 1, "charge-delivered", "admin-1")

    def test_payment_replay_with_different_amount_is_rejected(self):
        payload = register_stars_invoice(self.path, 1, 123, 100)
        with self.assertRaises(ValueError):
            record_stars_payment(self.path, 123, payload, "XTR", 99, "charge-1")


if __name__ == "__main__":
    unittest.main()
