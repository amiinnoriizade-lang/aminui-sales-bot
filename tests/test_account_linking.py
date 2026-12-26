import os
import sqlite3
import tempfile
import unittest

from app.account_linking import link_existing_account


class TestExistingAccountLinking(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        with sqlite3.connect(self.path) as conn:
            conn.executescript("""
                CREATE TABLE users(
                    telegram_id INTEGER PRIMARY KEY,
                    username TEXT,
                    representative_id INTEGER
                );
                CREATE TABLE accounts(
                    id INTEGER PRIMARY KEY,
                    telegram_id INTEGER NOT NULL,
                    username TEXT NOT NULL,
                    status TEXT NOT NULL,
                    representative_id INTEGER
                );
                CREATE TABLE orders(
                    id INTEGER PRIMARY KEY,
                    renewal_account_id INTEGER,
                    status TEXT
                );
            """)
            conn.executemany(
                "INSERT INTO users(telegram_id,username,representative_id) VALUES(?,?,?)",
                [(101, "admin_customer", None), (201, "rep_customer", 7),
                 (202, "other_rep_customer", 8)],
            )
            conn.executemany(
                "INSERT INTO accounts(id,telegram_id,username,status,representative_id) VALUES(?,?,?,?,?)",
                [(1, 0, "legacy_admin", "active", None),
                 (2, 0, "legacy_rep", "active", 7),
                 (3, 999, "already_owned", "active", 7)],
            )

    def tearDown(self):
        os.unlink(self.path)

    def test_admin_links_unassigned_admin_account(self):
        result = link_existing_account(self.path, 1, 101)
        self.assertIn("با موفقیت", result)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT telegram_id FROM accounts WHERE id=1"
            ).fetchone()[0], 101)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM account_link_audit WHERE account_id=1"
            ).fetchone()[0], 1)

    def test_representative_can_only_link_own_customer_and_account(self):
        with self.assertRaisesRegex(ValueError, "حساب متعلق به نمایندگی شما نیست"):
            link_existing_account(self.path, 1, 201, representative_id=7)
        with self.assertRaisesRegex(ValueError, "مشتری به نمایندگی"):
            link_existing_account(self.path, 2, 202, representative_id=7)
        self.assertIn("با موفقیت", link_existing_account(
            self.path, 2, 201, representative_id=7
        ))

    def test_existing_owner_cannot_be_replaced(self):
        with self.assertRaisesRegex(ValueError, "قبلاً به Telegram ID دیگری"):
            link_existing_account(self.path, 3, 201, representative_id=7)

    def test_link_by_known_telegram_username(self):
        result = link_existing_account(self.path, 1, "@admin_customer")
        self.assertIn("با موفقیت", result)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT telegram_id FROM accounts WHERE id=1"
            ).fetchone()[0], 101)

    def test_unknown_username_requires_customer_to_start_bot(self):
        with self.assertRaisesRegex(ValueError, "Start"):
            link_existing_account(self.path, 1, "@not_known_user")

    def test_representative_username_is_tenant_scoped(self):
        with self.assertRaisesRegex(ValueError, "مشتری به نمایندگی شما تعلق ندارد"):
            link_existing_account(self.path, 2, "@admin_customer", representative_id=7)
        self.assertIn("با موفقیت", link_existing_account(
            self.path, 2, "@rep_customer", representative_id=7
        ))

    def test_unknown_customer_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "ثبت‌نام نکرده"):
            link_existing_account(self.path, 1, 404)

    def test_pending_renewal_blocks_link(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "INSERT INTO orders(renewal_account_id,status) VALUES(1,'review')"
            )
        with self.assertRaisesRegex(ValueError, "سفارش تمدید در جریان"):
            link_existing_account(self.path, 1, 101)


if __name__ == "__main__":
    unittest.main()
