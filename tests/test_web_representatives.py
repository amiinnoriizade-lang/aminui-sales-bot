import os
import re
import sqlite3
import tempfile
import unittest

os.environ.setdefault("WEB_ADMIN_PASSWORD", "test-only-password")
os.environ.setdefault("WEB_ADMIN_USER", "test")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret")


class TestRepresentativeWebIsolation(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        os.environ["DATABASE_PATH"] = self.path
        with sqlite3.connect(self.path) as conn:
            conn.executescript("""
                CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT, first_seen TEXT);
                CREATE TABLE orders(
                    id INTEGER PRIMARY KEY, telegram_id INTEGER, plan_code TEXT, username TEXT,
                    protocol TEXT, inbound_id INTEGER, volume_gb INTEGER, months INTEGER,
                    amount INTEGER, status TEXT, receipt_file_id TEXT, panel_client_id TEXT,
                    error TEXT, renewal_account_id INTEGER, transport TEXT,
                    created_at TEXT, updated_at TEXT
                );
                CREATE TABLE accounts(
                    id INTEGER PRIMARY KEY, telegram_id INTEGER, username TEXT, protocol TEXT,
                    inbound_id INTEGER, panel_identity TEXT, credential_enc TEXT, email TEXT,
                    volume_gb INTEGER, expiry_ms INTEGER, status TEXT, order_id INTEGER,
                    transport TEXT, created_at TEXT
                );
            """)
        from app.resellers import create_representative, ensure_schema
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            ensure_schema(conn)
            self.rep_a = create_representative(
                conn, "rep_a", "representative-password-a", "Rep A", referral_code="A_CODE"
            )
            self.rep_b = create_representative(
                conn, "rep_b", "representative-password-b", "Rep B", referral_code="B_CODE"
            )
            conn.execute("INSERT INTO users(telegram_id,username,representative_id) VALUES(1,'alice',?)", (self.rep_a,))
            conn.execute("INSERT INTO users(telegram_id,username,representative_id) VALUES(2,'bob',?)", (self.rep_b,))
            conn.execute("""INSERT INTO orders(id,telegram_id,username,protocol,amount,status,representative_id)
                            VALUES(11,1,'alice-vpn','vless',1000,'review',?)""", (self.rep_a,))
            conn.execute("""INSERT INTO orders(id,telegram_id,username,protocol,amount,status,representative_id)
                            VALUES(22,2,'bob-vpn','vless',2000,'review',?)""", (self.rep_b,))
            conn.execute("""INSERT INTO accounts(id,telegram_id,username,protocol,inbound_id,volume_gb,
                            expiry_ms,status,representative_id) VALUES(101,1,'alice-vpn','vless',1,10,0,'active',?)""",
                         (self.rep_a,))
            conn.execute("""INSERT INTO accounts(id,telegram_id,username,protocol,inbound_id,volume_gb,
                            expiry_ms,status,representative_id) VALUES(202,2,'bob-vpn','vless',1,10,0,'active',?)""",
                         (self.rep_b,))
            conn.commit()

        import app.web as web
        web.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
        self.client = web.app.test_client()
        with self.client.session_transaction() as sess:
            sess.clear()
            sess["representative_ok"] = True
            sess["role"] = "representative"
            sess["representative_id"] = self.rep_a
            sess["representative_name"] = "Rep A"
            sess["_csrf"] = "test-csrf"

    def tearDown(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def test_rep_views_are_tenant_scoped(self):
        for path, visible, hidden in (
            ("/rep/orders", b"alice-vpn", b"bob-vpn"),
            ("/rep/customers", b"alice", b"bob"),
            ("/rep/accounts", b"alice-vpn", b"bob-vpn"),
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn(visible, response.data)
            self.assertNotIn(hidden, response.data)

    def test_rep_cannot_operate_on_another_representatives_account(self):
        response = self.client.post(
            "/rep/accounts/202/disable", data={"_csrf": "test-csrf"}
        )
        self.assertEqual(response.status_code, 404)
        with sqlite3.connect(self.path) as conn:
            status = conn.execute("SELECT status FROM accounts WHERE id=202").fetchone()[0]
        self.assertEqual(status, "active")

    def test_rep_cannot_open_another_representatives_receipt(self):
        response = self.client.get("/rep/orders/22/receipt")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
