import os
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("WEB_ADMIN_PASSWORD", "test-only-password")
os.environ.setdefault("WEB_ADMIN_USER", "test")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret")


class TestWebAdmin(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.db_path = handle.name
        handle.close()
        os.environ["DATABASE_PATH"] = self.db_path
        with sqlite3.connect(self.db_path) as db:
            db.executescript("""
                CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT, first_seen TEXT);
                CREATE TABLE accounts(
                    id INTEGER PRIMARY KEY, telegram_id INTEGER, username TEXT, protocol TEXT,
                    inbound_id INTEGER, panel_identity TEXT, credential_enc TEXT, email TEXT,
                    volume_gb INTEGER, expiry_ms INTEGER, status TEXT, order_id INTEGER,
                    transport TEXT, created_at TEXT
                );
                CREATE TABLE orders(
                    id INTEGER PRIMARY KEY, telegram_id INTEGER, plan_code TEXT, username TEXT,
                    protocol TEXT, inbound_id INTEGER, volume_gb INTEGER, months INTEGER,
                    amount INTEGER, status TEXT, receipt_file_id TEXT, panel_client_id TEXT,
                    error TEXT, renewal_account_id INTEGER, transport TEXT,
                    created_at TEXT, updated_at TEXT
                );
                CREATE TABLE plans(
                    code TEXT PRIMARY KEY, protocol TEXT, inbound_id INTEGER, volume_gb INTEGER,
                    months INTEGER, price INTEGER, enabled INTEGER, transport TEXT
                );
                INSERT INTO users VALUES(12345,'buyer','2026-12-01 10:00:00');
                INSERT INTO accounts VALUES(1,12345,'buyer1','vless',4,'uuid','enc','buyer1',20,0,'active',NULL,'udp','2026-12-01');
                INSERT INTO orders VALUES(7,12345,'basic','buyer2','vless',4,20,1,100000,'review','telegram-file',NULL,NULL,NULL,'udp','2026-12-02','2026-12-02');
                INSERT INTO plans VALUES('basic','vless',4,20,1,100000,1,'udp');
            """)
        from app.web import app
        app.config.update(TESTING=True)
        self.app = app
        self.client = app.test_client()
        response = self.client.get("/login")
        match = re.search(rb'name="_csrf" value="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        self.csrf = match.group(1).decode()
        response = self.client.post("/login", data={
            "_csrf": self.csrf, "username": "test", "password": "test-only-password"
        })
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as current_session:
            self.csrf = current_session["_csrf"]

    def tearDown(self):
        try:
            os.unlink(self.db_path)
        except FileNotFoundError:
            pass

    def test_orders_show_receipt_and_safe_actions(self):
        response = self.client.get("/orders")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"/orders/7/receipt", response.data)
        self.assertIn(b"/orders/7/approve", response.data)
        self.assertIn(b"/orders/7/reject", response.data)

    def test_approval_route_calls_shared_provisioner(self):
        with patch("app.web_ops.run_approve_order", return_value="approved") as action:
            response = self.client.post("/orders/7/approve", data={"_csrf": self.csrf})
        self.assertEqual(response.status_code, 302)
        action.assert_called_once_with(7)

    def test_account_actions_call_panel_operation(self):
        with patch("app.web_ops.run_account_action", return_value="updated") as action:
            response = self.client.post("/accounts/1/disable", data={"_csrf": self.csrf})
        self.assertEqual(response.status_code, 302)
        action.assert_called_once_with(1, "disable")

    def test_plan_update_is_persisted(self):
        response = self.client.post("/plans/basic", data={
            "_csrf": self.csrf, "price": "250000", "enabled": "0"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute("SELECT price,enabled FROM plans WHERE code='basic'").fetchone()
        self.assertEqual(row, (250000, 0))

    def test_plan_creation_is_persisted(self):
        response = self.client.post("/plans/add", data={
            "_csrf": self.csrf, "code": "vless-50g-2m", "protocol": "vless",
            "inbound_id": "4", "volume_gb": "50", "months": "2",
            "price": "300000", "transport": "udp"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT protocol,inbound_id,volume_gb,months,price,enabled,transport "
                "FROM plans WHERE code='vless-50g-2m'"
            ).fetchone()
        self.assertEqual(row, ("vless", 4, 50, 2, 300000, 1, "udp"))

    def test_post_without_csrf_is_rejected(self):
        response = self.client.post("/orders/7/reject", data={})
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
