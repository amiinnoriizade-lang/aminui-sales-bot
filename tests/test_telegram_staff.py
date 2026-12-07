import os
import sqlite3
import tempfile
import unittest

from app.db import SCHEMA
from app.telegram_staff import (
    link_staff_telegram,
    staff_for_telegram,
    staff_has_permission,
    staff_list,
    unlink_staff_telegram,
)


class TestTelegramStaffPermissions(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        conn.execute(
            """CREATE TABLE admin_users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,permissions_json TEXT NOT NULL DEFAULT '[]',
            active INTEGER NOT NULL DEFAULT 1,created_at TEXT DEFAULT CURRENT_TIMESTAMP)"""
        )
        conn.execute(
            "INSERT INTO admin_users(id,username,password_hash,permissions_json) VALUES(1,'operator_one','hash','[\"customers.view\",\"support.manage\"]')"
        )
        conn.execute(
            "INSERT INTO admin_users(id,username,password_hash,permissions_json) VALUES(2,'operator_two','hash','[\"finance.view\"]')"
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def test_staff_is_visible_only_after_telegram_link(self):
        self.assertIsNone(staff_for_telegram(self.path, 7001))
        link_staff_telegram(self.path, 1, 7001, "root-admin")
        staff = staff_for_telegram(self.path, 7001)
        self.assertEqual(staff["username"], "operator_one")
        self.assertTrue(staff_has_permission(self.path, 7001, "customers.view"))
        self.assertFalse(staff_has_permission(self.path, 7001, "finance.view"))

    def test_disabled_staff_is_denied_even_when_linked(self):
        link_staff_telegram(self.path, 1, 7001, "root-admin")
        conn = sqlite3.connect(self.path)
        conn.execute("UPDATE admin_users SET active=0 WHERE id=1")
        conn.commit()
        conn.close()
        self.assertIsNone(staff_for_telegram(self.path, 7001))
        self.assertFalse(staff_has_permission(self.path, 7001, "customers.view"))

    def test_duplicate_telegram_binding_is_rejected(self):
        link_staff_telegram(self.path, 1, 7001, "root-admin")
        with self.assertRaises(ValueError):
            link_staff_telegram(self.path, 2, 7001, "root-admin")

    def test_unlink_revokes_access_and_audits(self):
        link_staff_telegram(self.path, 1, 7001, "root-admin")
        unlink_staff_telegram(self.path, 1, "root-admin")
        self.assertIsNone(staff_for_telegram(self.path, 7001))
        conn = sqlite3.connect(self.path)
        actions = [row[0] for row in conn.execute("SELECT action FROM web_audit ORDER BY id")]
        conn.close()
        self.assertEqual(actions, ["admin.telegram_link", "admin.telegram_unlink"])

    def test_staff_list_includes_link_and_active_state(self):
        link_staff_telegram(self.path, 1, 7001, "root-admin")
        rows = staff_list(self.path)
        self.assertEqual(rows[1]["telegram_id"], 7001)


if __name__ == "__main__":
    unittest.main()
