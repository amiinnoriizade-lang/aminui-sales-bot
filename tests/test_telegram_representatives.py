import os
import sqlite3
import tempfile
import unittest

from app.db import SCHEMA
from app.resellers import ensure_schema
from app.telegram_representatives import (
    create_settlement_request,
    dashboard,
    link_representative_telegram,
    permission_enabled,
    representative_accounts,
    representative_customers,
    representative_for_telegram,
    representative_order_receipt,
    representative_orders,
    review_settlement,
)
from app.representative_finance import available_balance, wallet_balance


class TestTelegramRepresentativePortal(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        ensure_schema(conn)
        conn.execute(
            """INSERT INTO representatives
            (id,username,password_hash,display_name,telegram_id,referral_code,
             permissions_json,credit_limit,commission_percent)
            VALUES(1,'rep_one','hash','نماینده یک',7001,'REF_ONE','{}',500000,10)"""
        )
        conn.execute(
            "INSERT INTO users(telegram_id,username,representative_id) VALUES(8001,'buyer',1)"
        )
        conn.execute(
            """INSERT INTO orders
            (id,telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,
             amount,base_amount,status,receipt_file_id,representative_id)
            VALUES(11,8001,'basic','buyer-vpn','vless',1,10,1,12000,10000,'paid','file-receipt',1)"""
        )
        conn.execute(
            """INSERT INTO accounts
            (id,telegram_id,username,protocol,inbound_id,panel_identity,credential_enc,email,
             volume_gb,expiry_ms,status,order_id,representative_id)
            VALUES(21,8001,'buyer-vpn','vless',1,'identity','encrypted','buyer@example.invalid',
             10,9999999999999,'active',11,1)"""
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def test_account_is_found_only_by_linked_telegram_id(self):
        self.assertEqual(representative_for_telegram(self.path, 7001)["id"], 1)
        self.assertIsNone(representative_for_telegram(self.path, 7002))

    def test_disabled_representative_cannot_open_bot_portal(self):
        conn = sqlite3.connect(self.path)
        conn.execute("UPDATE representatives SET active=0 WHERE id=1")
        conn.commit()
        conn.close()
        self.assertIsNone(representative_for_telegram(self.path, 7001))

    def test_permissions_default_to_allowed_but_explicit_false_is_enforced(self):
        rep = representative_for_telegram(self.path, 7001)
        self.assertTrue(permission_enabled(rep, "orders.view"))
        rep["permissions_json"] = '{"orders.view": false}'
        self.assertFalse(permission_enabled(rep, "orders.view"))
        rep["permissions_json"] = "not-json"
        self.assertFalse(permission_enabled(rep, "orders.view"))

    def test_dashboard_and_lists_are_scoped_to_representative(self):
        summary = dashboard(self.path, 1)
        self.assertEqual(summary["customers"], 1)
        self.assertEqual(summary["orders"], 1)
        self.assertEqual(summary["active_accounts"], 1)
        self.assertEqual(summary["sales"], 12000)
        self.assertEqual(len(representative_orders(self.path, 1)), 1)
        self.assertEqual(len(representative_customers(self.path, 1)), 1)
        self.assertEqual(len(representative_accounts(self.path, 1)), 1)
        self.assertEqual(
            representative_order_receipt(self.path, 1, 11)["receipt_file_id"],
            "file-receipt",
        )
        self.assertIsNone(representative_order_receipt(self.path, 1, 999))

    def test_linking_rejects_duplicate_telegram_ids_and_audits_success(self):
        conn = sqlite3.connect(self.path)
        conn.execute(
            """INSERT INTO representatives(username,password_hash,display_name,telegram_id,referral_code)
            VALUES('rep_two','hash','نماینده دو',NULL,'REF_TWO')"""
        )
        conn.commit()
        second_id = conn.execute(
            "SELECT id FROM representatives WHERE username='rep_two'"
        ).fetchone()[0]
        conn.close()
        with self.assertRaises(ValueError):
            link_representative_telegram(self.path, second_id, 7001, "admin")
        link_representative_telegram(self.path, second_id, 7002, "admin")
        conn = sqlite3.connect(self.path)
        self.assertEqual(
            conn.execute("SELECT telegram_id FROM representatives WHERE id=?", (second_id,)).fetchone()[0],
            7002,
        )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM representative_audit WHERE action='telegram_link'").fetchone()[0],
            1,
        )
        conn.close()

    def test_settlement_request_reserves_wallet_and_rejection_releases_it(self):
        conn = sqlite3.connect(self.path)
        conn.execute(
            """INSERT INTO representative_finance_ledger
            (representative_id,entry_type,amount,entry_key,description,actor)
            VALUES(1,'admin_credit',40000,'test-credit','test','admin')"""
        )
        conn.commit()
        conn.close()
        settlement_id = create_settlement_request(self.path, 7001, 25000, "درخواست تست")
        conn = sqlite3.connect(self.path)
        self.assertEqual(wallet_balance(conn, 1), 40000)
        self.assertEqual(available_balance(conn, 1), 15000)
        conn.close()
        review_settlement(self.path, settlement_id, False, "admin", "رد تست")
        conn = sqlite3.connect(self.path)
        self.assertEqual(available_balance(conn, 1), 40000)
        conn.close()

    def test_settlement_approval_debits_once(self):
        conn = sqlite3.connect(self.path)
        conn.execute(
            """INSERT INTO representative_finance_ledger
            (representative_id,entry_type,amount,entry_key,description,actor)
            VALUES(1,'admin_credit',30000,'test-credit-2','test','admin')"""
        )
        conn.commit()
        conn.close()
        settlement_id = create_settlement_request(self.path, 7001, 10000)
        review_settlement(self.path, settlement_id, True, "admin")
        with self.assertRaises(ValueError):
            review_settlement(self.path, settlement_id, True, "admin")
        conn = sqlite3.connect(self.path)
        self.assertEqual(wallet_balance(conn, 1), 20000)
        conn.close()


if __name__ == "__main__":
    unittest.main()
