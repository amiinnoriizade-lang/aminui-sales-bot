import os
import sqlite3
import tempfile
import unittest

from app.db import SCHEMA
from app.telegram_admin import (
    customer_add_note,
    customer_add_tags,
    customer_profile,
    customer_search,
    promotion_create,
    promotion_toggle,
    promotions_list,
    support_detail,
    support_list,
    support_save_reply,
    support_update,
)


class TestTelegramAdminServices(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO users(telegram_id,username) VALUES(1001,'customer_one')")
        conn.execute(
            """INSERT INTO orders(telegram_id,plan_code,username,protocol,inbound_id,
            volume_gb,months,amount,status) VALUES(1001,'basic','vpn-one','vless',1,10,1,25000,'paid')"""
        )
        conn.execute(
            """INSERT INTO accounts(telegram_id,username,protocol,inbound_id,panel_identity,
            credential_enc,email,volume_gb,expiry_ms,status)
            VALUES(1001,'vpn-one','vless',1,'identity','encrypted','one@example.invalid',10,9999999999999,'active')"""
        )
        conn.execute(
            "INSERT INTO support_messages(telegram_id,message) VALUES(1001,'اتصال برقرار نمی‌شود')"
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def test_customer_search_and_profile_are_scoped_by_exact_customer(self):
        rows = customer_search(self.path, "customer_one")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["telegram_id"], 1001)
        profile = customer_profile(self.path, 1001)
        self.assertEqual(len(profile["orders"]), 1)
        self.assertEqual(len(profile["accounts"]), 1)
        self.assertIsNone(customer_profile(self.path, 9999))

    def test_customer_notes_and_tags_are_persisted_and_validated(self):
        customer_add_note(self.path, 1001, "پیگیری تمدید", "admin-1")
        customer_add_tags(self.path, 1001, "VIP, تمدید نزدیک, vip", "admin-1")
        profile = customer_profile(self.path, 1001)
        self.assertEqual(profile["notes"][0]["note"], "پیگیری تمدید")
        self.assertEqual({x["name"] for x in profile["tags"]}, {"VIP", "تمدید نزدیک"})
        with self.assertRaises(ValueError):
            customer_add_note(self.path, 1001, " ", "admin-1")
        with self.assertRaises(ValueError):
            customer_add_tags(self.path, 9999, "VIP", "admin-1")

    def test_promotion_create_toggle_and_usage_summary(self):
        promotion_create(self.path, "spring25", "percent", 25, max_uses=10)
        rows = promotions_list(self.path)
        self.assertEqual(rows[0]["code"], "SPRING25")
        self.assertEqual(rows[0]["discount_value"], 25)
        self.assertEqual(promotion_toggle(self.path, "SPRING25"), 0)
        self.assertEqual(promotion_toggle(self.path, "SPRING25"), 1)
        with self.assertRaises(ValueError):
            promotion_create(self.path, "BAD", "percent", 95)
        with self.assertRaises(ValueError):
            promotion_create(self.path, "spring25", "fixed", 1000)

    def test_promotion_zero_max_uses_is_unlimited(self):
        code = promotion_create(self.path, "NO_LIMIT", "fixed", 1000, max_uses=0)
        self.assertEqual(code, "NO_LIMIT")
        rows = promotions_list(self.path)
        row = next(item for item in rows if item["code"] == "NO_LIMIT")
        self.assertIsNone(row["max_uses"])

    def test_support_queue_status_and_reply_workflow(self):
        items = support_list(self.path, "open")
        self.assertEqual(len(items), 1)
        ticket_id = items[0]["id"]
        support_update(self.path, ticket_id, "in_progress", "urgent", "technical", "admin-1")
        detail = support_detail(self.path, ticket_id)
        self.assertEqual(detail["status"], "in_progress")
        self.assertEqual(detail["priority"], "urgent")
        support_save_reply(self.path, ticket_id, "لطفاً دوباره اتصال را بررسی کنید.")
        detail = support_detail(self.path, ticket_id)
        self.assertEqual(detail["admin_reply"], "لطفاً دوباره اتصال را بررسی کنید.")
        self.assertEqual(detail["status"], "answered")
        self.assertEqual(support_list(self.path, "open"), [])


if __name__ == "__main__":
    unittest.main()
