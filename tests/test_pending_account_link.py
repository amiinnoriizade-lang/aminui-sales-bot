import os
import sqlite3
import tempfile
import unittest

from app.account_linking import (
    queue_pending_username_link,
    pending_links_for_username,
    confirm_pending_username_link,
)


class TestPendingTelegramAccountLink(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        with sqlite3.connect(self.path) as conn:
            conn.executescript("""
                CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT, representative_id INTEGER);
                CREATE TABLE accounts(
                    id INTEGER PRIMARY KEY, telegram_id INTEGER NOT NULL, username TEXT NOT NULL,
                    status TEXT NOT NULL, representative_id INTEGER
                );
                CREATE TABLE orders(id INTEGER PRIMARY KEY, renewal_account_id INTEGER, status TEXT);
                INSERT INTO accounts VALUES(1,0,'legacy_user','active',NULL);
                INSERT INTO accounts VALUES(2,0,'rep_legacy','active',7);
                INSERT INTO users VALUES(1001,'customer_one',NULL);
                INSERT INTO users VALUES(2001,'rep_customer',7);
            """)

    def tearDown(self):
        os.unlink(self.path)

    def test_manager_queues_unknown_username_and_customer_confirms(self):
        msg = queue_pending_username_link(self.path, 1, "@customer_one")
        self.assertIn("درخواست اتصال", msg)
        pending = pending_links_for_username(self.path, "customer_one")
        self.assertEqual(len(pending), 1)
        result = confirm_pending_username_link(self.path, pending[0]["id"], 1001, "customer_one")
        self.assertIn("با موفقیت", result)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT telegram_id FROM accounts WHERE id=1").fetchone()[0], 1001)
            self.assertEqual(conn.execute("SELECT status FROM pending_account_links").fetchone()[0], "claimed")

    def test_wrong_telegram_username_cannot_claim(self):
        queue_pending_username_link(self.path, 1, "customer_one")
        pending = pending_links_for_username(self.path, "customer_one")[0]
        with self.assertRaisesRegex(ValueError, "مطابقت ندارد"):
            confirm_pending_username_link(self.path, pending["id"], 1001, "different_user")

    def test_representative_scope_is_enforced(self):
        queue_pending_username_link(self.path, 2, "rep_customer", representative_id=7)
        pending = pending_links_for_username(self.path, "rep_customer")[0]
        with self.assertRaisesRegex(ValueError, "متعلق به مشتریان همین نمایندگی"):
            confirm_pending_username_link(self.path, pending["id"], 1001, "rep_customer")
        self.assertIn("با موفقیت", confirm_pending_username_link(
            self.path, pending["id"], 2001, "rep_customer"
        ))

    def test_existing_owner_cannot_be_queued(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE accounts SET telegram_id=999 WHERE id=1")
        with self.assertRaisesRegex(ValueError, "قبلاً"):
            queue_pending_username_link(self.path, 1, "customer_one")


if __name__ == "__main__":
    unittest.main()
