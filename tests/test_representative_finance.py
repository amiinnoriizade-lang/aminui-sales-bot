import os
import sqlite3
import tempfile
import unittest

from app.representative_finance import (
    adjust_wallet,
    available_balance,
    ensure_finance_schema,
    process_settlement,
    request_settlement,
    wallet_balance,
)


class TestRepresentativeFinance(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("""
            CREATE TABLE representatives(
                id INTEGER PRIMARY KEY,
                wallet_balance INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1
            )
        """)
        self.conn.execute(
            "INSERT INTO representatives(id,wallet_balance) VALUES(1,50000)"
        )
        self.conn.execute(
            "INSERT INTO representatives(id,wallet_balance) VALUES(2,0)"
        )
        ensure_finance_schema(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_legacy_wallet_is_migrated_once(self):
        self.assertEqual(wallet_balance(self.conn, 1), 50000)
        ensure_finance_schema(self.conn)
        self.assertEqual(wallet_balance(self.conn, 1), 50000)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM representative_finance_ledger WHERE entry_key='opening:1'"
            ).fetchone()[0],
            1,
        )

    def test_admin_adjustments_are_auditable_and_cannot_overdraw_reserved_funds(self):
        adjust_wallet(self.conn, 2, 30000, "شارژ اولیه", "admin")
        request_settlement(self.conn, 2, 20000, "تسویه اول")
        self.assertEqual(wallet_balance(self.conn, 2), 30000)
        self.assertEqual(available_balance(self.conn, 2), 10000)
        with self.assertRaises(ValueError):
            adjust_wallet(self.conn, 2, -15000, "کاهش", "admin")
        self.assertEqual(wallet_balance(self.conn, 2), 30000)

    def test_rejected_settlement_releases_reserved_amount(self):
        settlement_id = request_settlement(self.conn, 1, 20000, "درخواست")
        self.assertEqual(available_balance(self.conn, 1), 30000)
        process_settlement(self.conn, settlement_id, False, "admin", "مدارک ناقص")
        self.assertEqual(available_balance(self.conn, 1), 50000)
        self.assertEqual(wallet_balance(self.conn, 1), 50000)

    def test_approved_settlement_debits_once(self):
        settlement_id = request_settlement(self.conn, 1, 20000)
        process_settlement(self.conn, settlement_id, True, "admin")
        self.assertEqual(wallet_balance(self.conn, 1), 30000)
        self.assertEqual(available_balance(self.conn, 1), 30000)
        with self.assertRaises(ValueError):
            process_settlement(self.conn, settlement_id, True, "admin")
        self.assertEqual(wallet_balance(self.conn, 1), 30000)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM representative_finance_ledger WHERE entry_key=?",
                (f"settlement:{settlement_id}",),
            ).fetchone()[0],
            1,
        )

    def test_settlement_cannot_exceed_available_balance(self):
        with self.assertRaises(ValueError):
            request_settlement(self.conn, 1, 50001)
        with self.assertRaises(ValueError):
            request_settlement(self.conn, 1, 0)
        self.assertEqual(available_balance(self.conn, 1), 50000)


class TestRepresentativeCommissionAccrual(unittest.IsolatedAsyncioTestCase):
    async def test_successful_provisioning_posts_commission_once(self):
        from app.db import connect, finish_order, init_db

        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        path = handle.name
        handle.close()
        try:
            await init_db(path, [])
            async with connect(path) as db:
                await db.execute("""
                    INSERT INTO representatives
                    (username,password_hash,display_name,referral_code,commission_percent)
                    VALUES('rep_one','hash','Rep One','REF_ONE',10)
                """)
                await db.execute(
                    "INSERT INTO users(telegram_id,username,representative_id) VALUES(7,'buyer',1)"
                )
                cur = await db.execute("""
                    INSERT INTO orders
                    (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,
                     amount,base_amount,status,representative_id)
                    VALUES(7,'basic','buyer-vpn','vless',1,10,1,10000,8000,'processing',1)
                """)
                order_id = cur.lastrowid
                await db.commit()
            values = (
                7, "buyer-vpn", "vless", 1, "identity", "encrypted",
                "buyer-vpn@example.invalid", 10, 9999999999999, "active",
                order_id, "udp",
            )
            await finish_order(path, order_id, "identity", values)
            async with connect(path) as db:
                rows = await (await db.execute("""
                    SELECT amount,entry_key FROM representative_finance_ledger
                    WHERE entry_type='commission' AND order_id=?
                """, (order_id,))).fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["amount"], 1000)
                self.assertEqual(rows[0]["entry_key"], f"commission:order:{order_id}")
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
