import json
import os
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("WEB_ADMIN_PASSWORD", "test-only-password")
os.environ.setdefault("WEB_ADMIN_USER", "test")
os.environ.setdefault("WEB_SESSION_SECRET", "test-session-secret")
os.environ.setdefault("APP_ENCRYPTION_KEY", "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")


class TestWebAdmin(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.db_path = handle.name
        handle.close()
        os.environ["DATABASE_PATH"] = self.db_path
        with sqlite3.connect(self.db_path) as db:
            db.executescript("""
                CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, username TEXT, first_seen TEXT);
                CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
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
                    months INTEGER, price INTEGER, enabled INTEGER, transport TEXT, description TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE dynamic_services(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, protocol TEXT,
                    inbound_id INTEGER DEFAULT 0, months INTEGER, rate INTEGER,
                    min_gb INTEGER, max_gb INTEGER, enabled INTEGER DEFAULT 1,
                    transport TEXT DEFAULT 'udp'
                );
                INSERT INTO dynamic_services(code,protocol,inbound_id,months,rate,min_gb,max_gb,enabled,transport)
                VALUES('volume-vless','vless',4,1,7000,1,100,1,'udp');
                INSERT INTO users VALUES(12345,'buyer','2026-12-01 10:00:00');
                INSERT INTO accounts VALUES(1,12345,'buyer1','vless',4,'uuid','enc','buyer1',20,0,'active',NULL,'udp','2026-12-01');
                INSERT INTO orders VALUES(7,12345,'basic','buyer2','vless',4,20,1,100000,'review','telegram-file',NULL,NULL,NULL,'udp','2026-12-02','2026-12-02');
                INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport) VALUES('basic','vless',4,20,1,100000,1,'udp');
            """)
        import app.web as web
        web.USER = "test"
        web.PASSWORD = "test-only-password"
        web.app.secret_key = "test-session-secret"
        web.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
        self.app = web.app
        self.client = self.app.test_client()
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

    def test_theme_toggle_is_available_and_persists_preference_in_browser(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="theme-toggle"', response.data)
        self.assertIn(b'amin-sales-theme', response.data)
        self.assertIn(b':root[data-theme="light"]', response.data)

    def test_desktop_sidebar_has_its_own_vertical_scroll_container(self):
        from app.web import STYLE
        self.assertIn(".side{position:sticky;top:0;height:100vh;box-sizing:border-box;overflow-y:auto", STYLE)
        self.assertIn("@media(max-width:760px){.layout{grid-template-columns:1fr}.side{position:relative;height:auto", STYLE)

    def test_theme_toggle_is_also_available_on_login_page(self):
        client = self.app.test_client()
        response = client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="theme-toggle"', response.data)
        self.assertIn(b'amin-sales-theme', response.data)

    def test_admin_can_delete_single_order_without_deleting_provisioned_account(self):
        response = self.client.post("/orders/7/delete", data={"_csrf": self.csrf})
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            self.assertIsNone(db.execute("SELECT id FROM orders WHERE id=7").fetchone())
            account = db.execute("SELECT id,order_id FROM accounts WHERE id=1").fetchone()
            self.assertEqual(account, (1, None))

    def test_admin_cannot_delete_order_with_unknown_provisioning_result(self):
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO orders VALUES(8,12345,'basic','buyer3','vless',4,20,1,100000,'provisioning_unknown',NULL,NULL,'uncertain',NULL,'udp','2026-12-03','2026-12-03')"
            )
            db.commit()
        response = self.client.post("/orders/8/delete", data={"_csrf": self.csrf})
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            self.assertIsNotNone(db.execute("SELECT id FROM orders WHERE id=8").fetchone())

    def test_orders_show_receipt_and_safe_actions(self):
        response = self.client.get("/orders")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"/orders/7/receipt", response.data)
        self.assertIn(b'<img src="/orders/7/receipt"', response.data)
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
            "_csrf": self.csrf, "price": "250000", "enabled": "0",
            "volume_gb": "25", "months": "3"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute("SELECT price,enabled,volume_gb,months FROM plans WHERE code='basic'").fetchone()
        self.assertEqual(row, (250000, 0, 25, 3))

    @patch("app.web.live_plan_inbounds", return_value=[
        {"id": 4, "protocol": "vless", "port": 443, "remark": "test inbound", "enable": True}
    ])
    def test_plan_creation_is_persisted(self, _inbounds):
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

    @patch("app.web.live_plan_inbounds", return_value=[
        {"id": 4, "protocol": "vless", "port": 443, "remark": "test inbound", "enable": True}
    ])
    def test_plan_creation_rejects_protocol_mismatch(self, _inbounds):
        response = self.client.post("/plans/add", data={
            "_csrf": self.csrf, "code": "wrong-protocol", "protocol": "l2tp",
            "inbound_id": "4", "volume_gb": "10", "months": "1",
            "price": "1000", "transport": "udp"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            count = db.execute(
                "SELECT count(*) FROM plans WHERE code='wrong-protocol'"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    @patch("app.web.live_plan_inbounds", return_value=[
        {"id": 9, "protocol": "pptp", "port": 1723, "remark": "PPTP", "enable": True}
    ])
    def test_pptp_inbound_can_be_added_as_a_sale_plan(self, _inbounds):
        response = self.client.post("/plans/add", data={
            "_csrf": self.csrf, "code": "pptp-20g-1m", "protocol": "pptp",
            "inbound_id": "9", "volume_gb": "20", "months": "1",
            "price": "120000", "transport": "udp"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT protocol,inbound_id,volume_gb,months,price FROM plans WHERE code='pptp-20g-1m'"
            ).fetchone()
        self.assertEqual(row, ("pptp", 9, 20, 1, 120000))

    @patch("app.web.live_plan_inbounds", return_value=[])
    def test_plan_creation_rejects_missing_or_disabled_inbound(self, _inbounds):
        response = self.client.post("/plans/add", data={
            "_csrf": self.csrf, "code": "missing-inbound", "protocol": "vless",
            "inbound_id": "999", "volume_gb": "10", "months": "1",
            "price": "1000", "transport": "udp"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            count = db.execute(
                "SELECT count(*) FROM plans WHERE code='missing-inbound'"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    @patch("app.web.fetch_live_inbounds", return_value=[
        {"id": 4, "protocol": "vless", "port": 443, "remark": "test inbound", "enable": True},
        {"id": 5, "protocol": "pptp", "port": 1723, "remark": "PPTP", "enable": True},
        {"id": 6, "protocol": "wireguard", "port": 51820, "remark": "unsupported upstream alias", "enable": True},
        {"id": 7, "protocol": "openvpn", "port": 444, "remark": "", "enable": True}
    ])
    def test_plans_page_lists_only_supported_live_inbounds(self, _inbounds):
        response = self.client.get("/plans")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"#4", response.data)
        self.assertIn(b"#5", response.data)
        self.assertIn(b"#7", response.data)
        self.assertIn(b'value="5"', response.data)
        self.assertIn(b'data-protocol="wg-c"', response.data)
        self.assertIn('WireGuard'.encode(), response.data)
        self.assertIn("تمام Inboundهای دریافت‌شده".encode(), response.data)
        self.assertIn(b"plan-inbound", response.data)


    def test_new_admin_pages_render(self):
        for path in ("/welcome", "/payments", "/reports", "/promotions", "/support",
                     "/system", "/activity"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
        with patch("app.web_extra.fetch_live_inbounds", return_value=[
            {"id": 4, "protocol": "vless", "port": 443, "remark": "test", "enable": True},
            {"id": 5, "protocol": "wireguard", "port": 51820, "remark": "wg", "enable": False}
        ]):
            response = self.client.get("/services")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"WIREGUARD", response.data)
        self.assertIn(b"#5", response.data)

    @patch("app.web.live_plan_inbounds", return_value=[
        {"id": 4, "protocol": "vless", "port": 443, "remark": "test", "enable": True}
    ])
    def test_dynamic_service_update_is_persisted(self, _inbounds):
        response = self.client.post("/services/volume-vless", data={
            "_csrf": self.csrf, "inbound_id": "4", "rate": "9000", "months": "2",
            "min_gb": "2", "max_gb": "80", "enabled": "0", "transport": "udp",
            "description": "مناسب آیفون و روتر"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT inbound_id,rate,months,min_gb,max_gb,enabled,description FROM dynamic_services WHERE code='volume-vless'"
            ).fetchone()
        self.assertEqual(row, (4, 9000, 2, 2, 80, 0, "مناسب آیفون و روتر"))

    @patch("app.web.live_plan_inbounds", return_value=[
        {"id": 4, "protocol": "vless", "port": 443, "remark": "test", "enable": True}
    ])
    def test_dynamic_service_can_be_added(self, _inbounds):
        response = self.client.post("/services/add", data={
            "_csrf": self.csrf, "code": "volume-vless-new", "inbound_id": "4",
            "rate": "8000", "months": "3", "min_gb": "2", "max_gb": "60",
            "transport": "udp", "description": "مخصوص اندروید"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT protocol,inbound_id,months,rate,min_gb,max_gb,enabled,description FROM dynamic_services WHERE code='volume-vless-new'"
            ).fetchone()
        self.assertEqual(row, ("vless", 4, 3, 8000, 2, 60, 1, "مخصوص اندروید"))

    @patch("app.web.live_plan_inbounds", return_value=[
        {"id": 4, "protocol": "vless", "port": 443, "remark": "test", "enable": True}
    ])
    def test_dynamic_service_zero_maximum_is_unlimited(self, _inbounds):
        response = self.client.post("/services/add", data={
            "_csrf": self.csrf, "code": "volume-vless-unlimited", "inbound_id": "4",
            "rate": "8000", "months": "3", "min_gb": "2", "max_gb": "0",
            "transport": "udp", "description": "بدون سقف حجم"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT min_gb,max_gb FROM dynamic_services WHERE code='volume-vless-unlimited'"
            ).fetchone()
        self.assertEqual(row, (2, 0))

    def test_dynamic_service_delete_disables_and_preserves_record(self):
        response = self.client.post("/services/volume-vless/delete", data={"_csrf": self.csrf})
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute("SELECT enabled FROM dynamic_services WHERE code='volume-vless'").fetchone()
        self.assertEqual(row, (0,))

    def test_welcome_message_is_saved_to_shared_settings(self):
        response = self.client.post("/welcome", data={
            "_csrf": self.csrf, "message": "سلام مشتری عزیز"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            value = db.execute(
                "SELECT value FROM settings WHERE key='welcome_message'"
            ).fetchone()[0]
        self.assertEqual(value, "سلام مشتری عزیز")

    def test_manual_payment_settings_are_saved(self):
        import app.web as web
        self.assertEqual(str(web.dbpath()), self.db_path)
        manual_rule = next(rule for rule in self.app.url_map.iter_rules() if str(rule) == "/payments/manual")
        self.assertEqual(self.app.view_functions[manual_rule.endpoint].__module__, "app.web_payments")
        response = self.client.post("/payments/manual", data={
            "_csrf": self.csrf, "card_number": "6037991234567890",
            "cardholder_name": "Test Owner",
            "payment_instructions": "رسید را ارسال کنید", "enabled": "1"
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/payments"), response.headers.get("Location"))
        with self.client.session_transaction() as current_session:
            flashes = current_session.get("_flashes", [])
        self.assertTrue(any("ذخیره" in str(message) for _, message in flashes), flashes)
        with sqlite3.connect(self.db_path) as db:
            value = db.execute(
                "SELECT value FROM settings WHERE key='card_number'"
            ).fetchone()[0]
            enabled = db.execute("SELECT value FROM settings WHERE key='manual_payment_enabled'").fetchone()[0]
        self.assertEqual(value, "6037991234567890")
        self.assertEqual(enabled, "1")

    def test_manual_card_payment_is_available_in_checkout_and_admin_review(self):
        import hashlib
        from app.payment_hub import ensure_hub_tables, new_hub_token
        from app.payment_gateways import ensure_payment_tables
        with sqlite3.connect(self.db_path) as db:
            db.row_factory = sqlite3.Row
            ensure_hub_tables(db)
            ensure_payment_tables(db)
            db.execute("ALTER TABLE orders ADD COLUMN paid_at TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS payment_reconciliations(
                id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER NOT NULL UNIQUE,
                telegram_id INTEGER NOT NULL,amount INTEGER NOT NULL,method TEXT NOT NULL DEFAULT 'manual_receipt',
                reference TEXT NOT NULL DEFAULT '',receipt_file_id TEXT,status TEXT NOT NULL DEFAULT 'needs_review',
                reconciled_by TEXT NOT NULL DEFAULT '',reconciled_at TEXT,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            db.executemany("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", [
                ("manual_payment_enabled","1"),("card_number","6037991234567890"),
                ("cardholder_name","Test Owner"),("payment_instructions","رسید را ثبت کنید")
            ])
            db.execute("UPDATE orders SET status='awaiting_receipt' WHERE id=7")
            raw,digest=new_hub_token()
            from datetime import datetime,timedelta,timezone
            expires=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()
            db.execute("INSERT INTO payment_checkout_sessions(order_id,token_hash,amount_toman,status,expires_at) VALUES(7,?,100000,'pending',?)",(digest,expires))
            db.commit()
        response=self.client.get("/pay/select/"+raw)
        self.assertEqual(response.status_code,200)
        self.assertIn("manual_card".encode(),response.data)
        response=self.client.post("/pay/select/"+raw,data={"method_key":"manual_card"})
        self.assertEqual(response.status_code,303)
        pay_url=response.headers["Location"]
        response=self.client.get(pay_url)
        self.assertEqual(response.status_code,200)
        self.assertIn("6037991234567890".encode(),response.data)
        response=self.client.post(pay_url,data={"reference":"123456789"})
        self.assertEqual(response.status_code,200)
        response=self.client.get("/payments/hub")
        self.assertEqual(response.status_code,200)
        self.assertIn("123456789".encode(),response.data)
        with sqlite3.connect(self.db_path) as db:
            payment_id=db.execute("SELECT id FROM manual_card_payments WHERE order_id=7").fetchone()[0]
        response=self.client.post(f"/payments/hub/manual/{payment_id}/review",data={"_csrf":self.csrf,"decision":"approve"})
        self.assertEqual(response.status_code,302)
        with sqlite3.connect(self.db_path) as db:
            status=db.execute("SELECT status FROM manual_card_payments WHERE id=?",(payment_id,)).fetchone()[0]
            order_status=db.execute("SELECT status FROM orders WHERE id=7").fetchone()[0]
        self.assertEqual(status,"paid")
        self.assertEqual(order_status,"review")

    def test_plan_cards_show_editable_fields(self):
        response = self.client.get("/plans")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"plan-card", response.data)
        self.assertIn(b'name="volume_gb"', response.data)
        self.assertIn(b'name="months"', response.data)
        self.assertIn(b'name="description"', response.data)
        self.assertIn("برای این پلن هنوز توضیحی ثبت نشده است.".encode(), response.data)

    def test_manager_plan_page_hides_legacy_representative_only_dynamic_plans(self):
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT INTO users(telegram_id,username) VALUES(54321,'rep-owned-customer')")
            db.execute("INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport,description) VALUES('rep-only-legacy','vless',4,10,1,50000,1,'udp','')")
            db.commit()
        # The old fixture/schema has no representative_id columns; the page
        # must migrate additively and infer ownership from the user's assignment.
        with sqlite3.connect(self.db_path) as db:
            # This fixture intentionally lacks the newer ownership column;
            # add only the customer's legacy assignment before the route migrates orders.
            db.execute("ALTER TABLE users ADD COLUMN representative_id INTEGER")
            db.execute("UPDATE users SET representative_id=77 WHERE telegram_id=54321")
            db.execute("INSERT INTO orders(telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,amount,status) VALUES(54321,'rep-only-legacy','rep-owned-user','vless',4,10,1,50000,'paid')")
            db.commit()
        response = self.client.get("/plans")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"rep-only-legacy", response.data)
        with sqlite3.connect(self.db_path) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(orders)").fetchall()}
            self.assertIn("representative_id", columns)
            self.assertIn("representative_plan_id", columns)

    def test_plan_delete_is_available_in_web_panel(self):
        page = self.client.get("/plans")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"/plans/basic/delete", page.data)
        self.assertIn("حذف پلن".encode(), page.data)

    def test_plan_delete_removes_only_unused_catalog_plan(self):
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport,description) VALUES('unused-plan','vless',4,5,1,50000,1,'udp','')")
            db.commit()
        response = self.client.post("/plans/unused-plan/delete", data={"_csrf": self.csrf})
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM plans WHERE code='unused-plan'").fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM orders WHERE id=7").fetchone())

    def test_plan_with_order_history_is_deleted_but_order_snapshot_is_preserved(self):
        response = self.client.post("/plans/basic/delete", data={"_csrf": self.csrf})
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM plans WHERE code='basic'").fetchone())
            order = db.execute("SELECT plan_code,protocol,inbound_id,volume_gb,months,amount FROM orders WHERE plan_code='basic'").fetchone()
            self.assertIsNotNone(order)
            self.assertEqual(order[0], "basic")

    def test_plan_description_can_be_saved_and_rendered_in_full(self):
        description = "مخصوص آیفون و روتر؛ برای اندروید از پلن VLESS استفاده کنید.\nپشتیبانی از اتصال هم‌زمان دو دستگاه."
        response = self.client.post("/plans/basic", data={
            "_csrf": self.csrf, "price": "100000", "enabled": "1",
            "volume_gb": "20", "months": "1", "description": description,
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            saved = db.execute("SELECT description FROM plans WHERE code='basic'").fetchone()[0]
        self.assertEqual(saved, description)
        response = self.client.get("/plans")
        self.assertEqual(response.status_code, 200)
        self.assertIn(description.encode(), response.data)
        self.assertIn(b"plan-description", response.data)

    def test_dashboard_contains_live_host_monitor(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        for marker in (b"host-monitor", b"host-ip", b"cpu-value",
                       b"ram-value", b"disk-value", b"/api/host-stats"):
            self.assertIn(marker, response.data)

    @patch("app.host_monitor.get_host_metrics", return_value={
        "hostname": "test-host", "public_ip": "203.0.113.10",
        "cpu_percent": 12.5, "cpu_cores": 4, "load_average": [0.1, 0.2, 0.3],
        "ram": {"total": 1024, "used": 512, "available": 512, "percent": 50.0},
        "disk": {"total": 2048, "used": 1024, "free": 1024, "percent": 50.0},
        "uptime_seconds": 3600, "platform": "x86_64", "updated_at": 1765000000
    })
    def test_host_metrics_api_requires_login_and_returns_live_data(self, metrics):
        anonymous = self.app.test_client()
        response = anonymous.get("/api/host-stats")
        self.assertEqual(response.status_code, 302)
        response = self.client.get("/api/host-stats")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["public_ip"], "203.0.113.10")
        self.assertEqual(response.json["cpu_percent"], 12.5)
        metrics.assert_called_once()


    def test_reports_date_and_status_filters_and_xlsx_export(self):
        with sqlite3.connect(self.db_path) as db:
            db.execute("UPDATE orders SET status='paid',updated_at='2026-12-03 12:00:00' WHERE id=7")
            db.execute(
                "INSERT INTO orders VALUES(8,12345,'basic','buyer3','vless',4,10,1,50000,'review',NULL,NULL,NULL,NULL,'udp','2026-12-04','2026-12-04')"
            )
        response = self.client.get("/reports?from=2026-12-03&to=2026-12-03&status=paid")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"100,000", response.data)
        self.assertIn("دریافت فایل Excel".encode(), response.data)
        export = self.client.get("/reports/export.xlsx?from=2026-12-03&to=2026-12-03&status=paid")
        self.assertEqual(export.status_code, 200)
        self.assertIn("spreadsheetml", export.mimetype)
        self.assertTrue(export.data.startswith(b"PK"))
        invalid = self.client.get("/reports?from=2026-13-50")
        self.assertEqual(invalid.status_code, 400)
        reversed_range = self.client.get("/reports?from=2026-12-05&to=2026-12-01")
        self.assertEqual(reversed_range.status_code, 400)


    def test_customer_portal_is_token_protected_and_shows_only_own_records(self):
        import hashlib
        raw = "test-customer-portal-secret"
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "CREATE TABLE customer_portal_tokens(token_hash TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
            )
            db.execute(
                "INSERT INTO customer_portal_tokens(token_hash,telegram_id,expires_at) VALUES(?,?,datetime('now','+1 day'))",
                (digest, 12345)
            )
        class FakePanel:
            async def get_client_traffic(self, identity):
                return {"up": 1024 ** 3, "down": 0}
            async def close(self):
                return None
        with patch("app.web_extra._panel_client", return_value=FakePanel()):
            response = self.client.get("/portal/" + raw)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"1.00 GB", response.data)
        self.assertIn(b"buyer1", response.data)
        self.assertIn(b"buyer2", response.data)
        self.assertNotIn(b"12345", response.data)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store, private")
        self.assertEqual(response.headers.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(self.client.get("/portal/invalid-token").status_code, 404)


    def test_promotion_admin_can_create_and_toggle_campaign(self):
        response = self.client.post("/promotions/add", data={
            "_csrf": self.csrf, "code": "SPRING20", "discount_type": "percent",
            "discount_value": "20", "max_uses": "50",
            "starts_at": "", "ends_at": ""
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT discount_type,discount_value,max_uses,enabled FROM promotion_codes WHERE code='SPRING20'"
            ).fetchone()
        self.assertEqual(row, ("percent", 20, 50, 1))
        page = self.client.get("/promotions")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"SPRING20", page.data)
        response = self.client.post("/promotions/SPRING20/toggle", data={"_csrf": self.csrf})
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            enabled = db.execute("SELECT enabled FROM promotion_codes WHERE code='SPRING20'").fetchone()[0]
        self.assertEqual(enabled, 0)

    def test_promotion_zero_max_uses_is_unlimited(self):
        response = self.client.post("/promotions/add", data={
            "_csrf": self.csrf, "code": "NOUSAGECAP", "discount_type": "percent",
            "discount_value": "10", "max_uses": "0",
            "starts_at": "", "ends_at": ""
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT max_uses FROM promotion_codes WHERE code='NOUSAGECAP'"
            ).fetchone()
        self.assertEqual(row, (None,))
        page = self.client.get("/promotions")
        self.assertIn("۰ = نامحدود".encode(), page.data)
        self.assertIn("نامحدود".encode(), page.data)

    def test_promotion_admin_rejects_discount_over_90_percent(self):
        self.client.get("/promotions")
        response = self.client.post("/promotions/add", data={
            "_csrf": self.csrf, "code": "TOOMUCH", "discount_type": "percent",
            "discount_value": "100", "max_uses": ""
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            count = db.execute("SELECT COUNT(*) FROM promotion_codes WHERE code='TOOMUCH'").fetchone()[0]
        self.assertEqual(count, 0)


    def test_referral_reward_amount_can_be_configured(self):
        response = self.client.post("/promotions/referral-reward", data={
            "_csrf": self.csrf, "reward_amount": "25000"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            value = db.execute(
                "SELECT value FROM settings WHERE key='referral_reward_amount'"
            ).fetchone()[0]
        self.assertEqual(value, "25000")
        page = self.client.get("/promotions")
        self.assertIn(b"25000", page.data)


    @patch("app.web_extra.fetch_live_inbounds", return_value=[
        {"id": 31, "protocol": "vless", "port": 443, "remark": "edge", "enable": True},
        {"id": 32, "protocol": "l2tp", "port": 1701, "remark": "legacy", "enable": False}
    ])
    def test_inbound_monitoring_distinguishes_enabled_and_disabled(self, fetch):
        page = self.client.get("/monitoring")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"edge", page.data)
        self.assertIn("غیرفعال".encode(), page.data)
        response = self.client.get("/api/inbound-health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["ok"])
        self.assertEqual(response.json["count"], 2)
        self.assertEqual(response.json["enabled"], 1)
        fetch.assert_called()

    @patch("app.web_extra.fetch_live_inbounds", side_effect=RuntimeError("API offline"))
    def test_inbound_monitoring_reports_unknown_when_api_fails(self, _fetch):
        response = self.client.get("/api/inbound-health")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json["ok"])
        self.assertEqual(response.json["status"], "unknown")
        page = self.client.get("/monitoring")
        self.assertIn("نامشخص".encode(), page.data)


    def test_staff_admin_login_enforces_granular_permissions_and_revocation(self):
        from werkzeug.security import generate_password_hash
        with sqlite3.connect(self.db_path) as db:
            db.execute("CREATE TABLE admin_users(id INTEGER PRIMARY KEY AUTOINCREMENT,username TEXT NOT NULL UNIQUE COLLATE NOCASE,password_hash TEXT NOT NULL,permissions_json TEXT NOT NULL DEFAULT '[]',active INTEGER NOT NULL DEFAULT 1,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            db.execute(
                "INSERT INTO admin_users(username,password_hash,permissions_json) VALUES(?,?,?)",
                ("reporter", generate_password_hash("strong-test-password"), '["reports.view"]')
            )
        staff_client = self.app.test_client()
        login_page = staff_client.get("/login")
        csrf = re.search(rb'name="_csrf" value="([^"]+)"', login_page.data).group(1).decode()
        response = staff_client.post("/login", data={
            "_csrf": csrf, "username": "reporter", "password": "strong-test-password"
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(staff_client.get("/reports").status_code, 200)
        self.assertEqual(staff_client.get("/payments").status_code, 403)
        self.assertEqual(staff_client.get("/admins").status_code, 403)
        with sqlite3.connect(self.db_path) as db:
            db.execute("UPDATE admin_users SET active=0 WHERE username='reporter'")
        response = staff_client.get("/reports")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)

    def test_superadmin_can_create_staff_with_selected_permissions(self):
        response = self.client.post("/admins/add", data={
            "_csrf": self.csrf, "username": "operator1",
            "password": "operator-strong-password",
            "permissions": ["orders.view", "support.manage"]
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT permissions_json,active FROM admin_users WHERE username='operator1'"
            ).fetchone()
        self.assertEqual(row[1], 1)
        self.assertEqual(set(__import__("json").loads(row[0])), {"orders.view", "support.manage"})


    def test_support_ticket_status_priority_and_assignment_are_saved(self):
        self.client.get("/support")
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO support_messages(telegram_id,message) VALUES(?,?)",
                (12345, "VPN connection help")
            )
            db.commit()
        response = self.client.post("/support/1/update", data={
            "_csrf": self.csrf, "status": "in_progress", "priority": "urgent",
            "category": "technical", "assigned_to": "support-agent"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT status,priority,category,assigned_to FROM support_messages WHERE id=1"
            ).fetchone()
        self.assertEqual(row, ("in_progress", "urgent", "technical", "support-agent"))
        page = self.client.get("/support?status=in_progress")
        self.assertIn(b"VPN connection help", page.data)


    def test_scoped_api_key_can_read_summary_and_be_revoked(self):
        response = self.client.post("/api-keys/add", data={
            "_csrf": self.csrf, "name": "reporting integration",
            "scopes": ["summary.read"]
        })
        self.assertEqual(response.status_code, 302)
        page = self.client.get("/api-keys")
        self.assertEqual(page.status_code, 200)
        match = re.search(rb'<code>(amin_[A-Za-z0-9_-]+)</code>', page.data)
        self.assertIsNotNone(match)
        api_key = match.group(1).decode()
        summary = self.client.get("/api/v1/summary", headers={
            "Authorization": "Bearer " + api_key
        })
        self.assertEqual(summary.status_code, 200)
        self.assertTrue(summary.json["ok"])
        forbidden = self.client.get("/api/v1/orders", headers={
            "Authorization": "Bearer " + api_key
        })
        self.assertEqual(forbidden.status_code, 401)
        with sqlite3.connect(self.db_path) as db:
            key_id = db.execute("SELECT id FROM api_keys").fetchone()[0]
        revoked = self.client.post(f"/api-keys/{key_id}/revoke", data={"_csrf": self.csrf})
        self.assertEqual(revoked.status_code, 302)
        denied = self.client.get("/api/v1/summary", headers={
            "Authorization": "Bearer " + api_key
        })
        self.assertEqual(denied.status_code, 401)


    @patch("app.web_extra.fetch_live_inbounds", return_value=[
        {"id": 71, "protocol": "vless", "port": 443, "remark": "public", "enable": True}
    ])
    def test_api_v1_orders_and_inbounds_require_separate_scopes(self, _fetch):
        self.client.post("/api-keys/add", data={
            "_csrf": self.csrf, "name": "read-only-orders",
            "scopes": ["orders.read"]
        })
        page = self.client.get("/api-keys")
        match = re.search(rb'<code>(amin_[A-Za-z0-9_-]+)</code>', page.data)
        self.assertIsNotNone(match)
        key = match.group(1).decode()
        headers = {"Authorization": "Bearer " + key}
        orders = self.client.get("/api/v1/orders?limit=5000", headers=headers)
        self.assertEqual(orders.status_code, 200)
        self.assertLessEqual(len(orders.json["orders"]), 100)
        self.assertEqual(
            self.client.get("/api/v1/inbounds", headers=headers).status_code, 401
        )

        self.client.post("/api-keys/add", data={
            "_csrf": self.csrf, "name": "read-only-inbounds",
            "scopes": ["inbounds.read"]
        })
        page = self.client.get("/api-keys")
        keys = re.findall(rb'<code>(amin_[A-Za-z0-9_-]+)</code>', page.data)
        inbound_key = keys[-1].decode()
        response = self.client.get("/api/v1/inbounds", headers={
            "Authorization": "Bearer " + inbound_key
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["count"], 1)
        self.assertEqual(response.json["inbounds"][0]["id"], 71)

    def test_api_v1_rejects_missing_bearer_key(self):
        self.assertEqual(self.client.get("/api/v1/summary").status_code, 401)


    def test_login_throttles_repeated_bad_passwords_per_ip_and_username(self):
        client = self.app.test_client()
        login = client.get("/login")
        csrf = re.search(rb'name="_csrf" value="([^"]+)"', login.data).group(1).decode()
        for _ in range(8):
            response = client.post("/login", data={
                "_csrf": csrf, "username": "locked-user", "password": "wrong"
            })
            self.assertEqual(response.status_code, 302)
        response = client.post("/login", data={
            "_csrf": csrf, "username": "locked-user", "password": "wrong"
        }, follow_redirects=True)
        self.assertIn("۱۵ دقیقه".encode(), response.data)
        with sqlite3.connect(self.db_path) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM web_login_attempts WHERE username_hash=?",
                (__import__("hashlib").sha256(b"locked-user").hexdigest(),)
            ).fetchone()[0]
        self.assertEqual(count, 8)

    def test_post_without_csrf_is_rejected(self):
        response = self.client.post("/orders/7/reject", data={})
        self.assertEqual(response.status_code, 400)



    def test_customer_crm_search_links_to_customer_profile(self):
        response = self.client.get("/customers?q=buyer")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"/customers/12345", response.data)
        self.assertIn("پرونده مشتریان".encode(), response.data)
        missing = self.client.get("/customers?q=not-a-customer")
        self.assertIn("مشتری‌ای با این فیلتر".encode(), missing.data)

    def test_customer_profile_supports_private_notes_and_tags(self):
        note_response = self.client.post(
            "/customers/12345/notes",
            data={"_csrf": self.csrf, "note": "تماس برای تمدید در هفته آینده"},
        )
        self.assertEqual(note_response.status_code, 302)
        tag_response = self.client.post(
            "/customers/12345/tags",
            data={"_csrf": self.csrf, "tags": "VIP, تمدید نزدیک"},
        )
        self.assertEqual(tag_response.status_code, 302)
        profile = self.client.get("/customers/12345")
        self.assertEqual(profile.status_code, 200)
        self.assertIn("تماس برای تمدید".encode(), profile.data)
        self.assertIn(b"VIP", profile.data)
        self.assertIn("تمدید نزدیک".encode(), profile.data)
        self.assertIn("تاریخچه فعالیت".encode(), profile.data)

    def test_customer_profile_does_not_expose_saved_credentials(self):
        response = self.client.get("/customers/12345")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"uuid", response.data)
        self.assertNotIn(b"enc", response.data)

    def test_customer_tag_filter_and_unknown_profile(self):
        self.client.post(
            "/customers/12345/tags",
            data={"_csrf": self.csrf, "tags": "VIP"},
        )
        response = self.client.get("/customers?tag=1")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"buyer", response.data)
        self.assertEqual(self.client.get("/customers/99999").status_code, 404)

    def test_customer_crm_rejects_empty_or_oversized_notes(self):
        self.assertEqual(self.client.get("/customers/12345").status_code, 200)
        for note in (" ", "x" * 2001):
            response = self.client.post(
                "/customers/12345/notes",
                data={"_csrf": self.csrf, "note": note},
            )
            self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM customer_notes WHERE telegram_id=12345"
            ).fetchone()[0]
        self.assertEqual(count, 0)



    def test_staff_without_customer_manage_permission_cannot_edit_crm(self):
        with sqlite3.connect(self.db_path) as db:
            db.execute("""
                CREATE TABLE admin_users(
                    id INTEGER PRIMARY KEY, active INTEGER, permissions_json TEXT
                )
            """)
            db.execute(
                "INSERT INTO admin_users(id,active,permissions_json) VALUES(1,1,'[\"customers.view\"]')"
            )
        with self.client.session_transaction() as current_session:
            current_session.clear()
            current_session["ok"] = True
            current_session["role"] = "staff"
            current_session["staff_id"] = 1
            current_session["_csrf"] = self.csrf
        view = self.client.get("/customers/12345")
        self.assertEqual(view.status_code, 200)
        edit = self.client.post(
            "/customers/12345/notes",
            data={"_csrf": self.csrf, "note": "should be denied"},
        )
        self.assertEqual(edit.status_code, 403)


    def test_renewal_reminder_settings_are_validated_and_saved(self):
        page = self.client.get("/renewals")
        self.assertEqual(page.status_code, 200)
        self.assertIn("یادآوری خودکار تمدید".encode(), page.data)
        saved = self.client.post(
            "/renewals",
            data={"_csrf": self.csrf, "enabled": "1", "days": "7,3,1"},
        )
        self.assertEqual(saved.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            values = dict(db.execute(
                "SELECT key,value FROM settings WHERE key LIKE 'renewal_%'"
            ).fetchall())
        self.assertEqual(values["renewal_reminders_enabled"], "1")
        self.assertEqual(values["renewal_reminder_days"], "7,3,1")
        invalid = self.client.post(
            "/renewals",
            data={"_csrf": self.csrf, "enabled": "1", "days": "0,99"},
        )
        self.assertEqual(invalid.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            days = db.execute(
                "SELECT value FROM settings WHERE key='renewal_reminder_days'"
            ).fetchone()[0]
        self.assertEqual(days, "7,3,1")



    def test_sales_automation_settings_validate_hours_and_template(self):
        page = self.client.get("/automation")
        self.assertEqual(page.status_code, 200)
        self.assertIn("پیگیری خودکار سفارش".encode(), page.data)
        saved = self.client.post(
            "/automation",
            data={
                "_csrf": self.csrf,
                "enabled": "1",
                "hours": "2,24",
                "template": "Order #{order_id} for {username}: {amount} toman",
            },
        )
        self.assertEqual(saved.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            values = dict(db.execute(
                "SELECT key,value FROM settings WHERE key LIKE 'sales_reminder_%' OR key='sales_reminders_enabled'"
            ).fetchall())
        self.assertEqual(values["sales_reminders_enabled"], "1")
        self.assertEqual(values["sales_reminder_hours"], "2,24")
        self.assertIn("{order_id}", values["sales_reminder_template"])
        invalid = self.client.post(
            "/automation",
            data={
                "_csrf": self.csrf,
                "enabled": "1",
                "hours": "0,200",
                "template": "invalid",
            },
        )
        self.assertEqual(invalid.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            hours = db.execute(
                "SELECT value FROM settings WHERE key='sales_reminder_hours'"
            ).fetchone()[0]
        self.assertEqual(hours, "2,24")


    def test_accounting_expenses_adjustments_and_payment_reconciliation(self):
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "UPDATE orders SET status='paid',updated_at='2026-12-07 10:00:00' WHERE id=7"
            )
        dashboard = self.client.get("/finance")
        self.assertEqual(dashboard.status_code, 200)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT status,amount FROM payment_reconciliations WHERE order_id=7"
            ).fetchone()
        self.assertEqual(row, ("matched", 100000))
        expense = self.client.post(
            "/finance/expenses",
            data={
                "_csrf": self.csrf, "category": "server", "amount": "2000",
                "expense_date": "2026-12-07", "vendor": "VPS provider",
                "description": "monthly host cost",
            },
        )
        self.assertEqual(expense.status_code, 302)
        adjustment = self.client.post(
            "/finance/adjustments",
            data={
                "_csrf": self.csrf, "entry_type": "other_income",
                "category": "service", "amount": "500",
                "reference": "extra-1", "description": "other income",
            },
        )
        self.assertEqual(adjustment.status_code, 302)
        refund = self.client.post(
            "/finance/adjustments",
            data={
                "_csrf": self.csrf, "entry_type": "refund",
                "category": "refund", "amount": "1000",
                "reference": "refund-1", "description": "customer refund",
            },
        )
        self.assertEqual(refund.status_code, 302)
        dashboard = self.client.get("/finance")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"100,000", dashboard.data)
        self.assertIn(b"2,000", dashboard.data)
        self.assertIn(b"97,500", dashboard.data)
        csv_export = self.client.get("/finance/export.csv")
        self.assertEqual(csv_export.status_code, 200)
        self.assertIn(b"sale", csv_export.data)
        self.assertIn(b"expense", csv_export.data)
        matched = self.client.post(
            "/finance/reconciliations/1",
            data={
                "_csrf": self.csrf, "status": "disputed",
                "reference": "bank-ref-99", "note": "amount differs",
            },
        )
        self.assertEqual(matched.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT status,reference,note FROM payment_reconciliations WHERE order_id=7"
            ).fetchone()
        self.assertEqual(row, ("disputed", "bank-ref-99", "amount differs"))

    def test_staff_finance_permissions_separate_view_and_manage(self):
        with sqlite3.connect(self.db_path) as db:
            db.execute("""
                CREATE TABLE admin_users(
                    id INTEGER PRIMARY KEY, active INTEGER, permissions_json TEXT
                )
            """)
            db.execute(
                "INSERT INTO admin_users(id,active,permissions_json) VALUES(1,1,'[\"finance.view\"]')"
            )
            db.execute(
                "INSERT INTO admin_users(id,active,permissions_json) VALUES(2,1,'[\"finance.manage\"]')"
            )
        with self.client.session_transaction() as current_session:
            current_session.clear()
            current_session["ok"] = True
            current_session["role"] = "staff"
            current_session["staff_id"] = 1
            current_session["_csrf"] = self.csrf
        self.assertEqual(self.client.get("/finance").status_code, 200)
        denied = self.client.post(
            "/finance/expenses",
            data={
                "_csrf": self.csrf, "category": "x", "amount": "100",
                "expense_date": "2026-12-07",
            },
        )
        self.assertEqual(denied.status_code, 403)
        staff2 = self.app.test_client()
        with staff2.session_transaction() as current_session:
            current_session["ok"] = True
            current_session["role"] = "staff"
            current_session["staff_id"] = 2
            current_session["_csrf"] = self.csrf
        self.assertEqual(staff2.get("/finance").status_code, 200)
        allowed = staff2.post(
            "/finance/expenses",
            data={
                "_csrf": self.csrf, "category": "x", "amount": "100",
                "expense_date": "2026-12-07",
            },
        )
        self.assertEqual(allowed.status_code, 302)


    def test_support_macros_threads_sla_and_satisfaction_request(self):
        from unittest.mock import patch
        self.client.get("/support")
        with sqlite3.connect(self.db_path) as db:
            cur = db.execute(
                "INSERT INTO support_messages(telegram_id,message,status,priority,category) VALUES(12345,'VPN is not connecting','open','normal','technical')"
            )
            ticket_id = cur.lastrowid
        macro_page = self.client.get("/support/macros")
        self.assertEqual(macro_page.status_code, 200)
        created = self.client.post(
            "/support/macros",
            data={"_csrf": self.csrf, "name": "Greeting", "body": "سلام، درخواست شما دریافت شد."},
        )
        self.assertEqual(created.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            macro_id = db.execute(
                "SELECT id FROM support_macros WHERE name='Greeting'"
            ).fetchone()[0]
        with patch("app.web_extra._send_support_reply") as send_reply:
            response = self.client.post(
                f"/support/{ticket_id}/reply",
                data={"_csrf": self.csrf, "macro_id": str(macro_id), "reply": "در حال بررسی هستیم."},
            )
        self.assertEqual(response.status_code, 302)
        send_reply.assert_called_once()
        with sqlite3.connect(self.db_path) as db:
            thread = db.execute(
                "SELECT actor_type,message FROM support_replies WHERE ticket_id=? ORDER BY id",
                (ticket_id,),
            ).fetchall()
        self.assertEqual(len(thread), 2)
        self.assertEqual(thread[0][0], "customer")
        self.assertEqual(thread[1][0], "admin")
        self.assertIn("در حال بررسی", thread[1][1])
        with patch("app.web_extra._send_support_satisfaction_request") as satisfaction:
            closed = self.client.post(
                f"/support/{ticket_id}/update",
                data={
                    "_csrf": self.csrf, "status": "closed", "priority": "urgent",
                    "category": "technical", "assigned_to": "operator-a",
                },
            )
        self.assertEqual(closed.status_code, 302)
        satisfaction.assert_called_once_with(12345, ticket_id)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT status,priority,sla_due_at,closed_at,satisfaction_requested_at,first_response_at "
                "FROM support_messages WHERE id=?",
                (ticket_id,),
            ).fetchone()
        self.assertEqual(row[0:2], ("closed", "urgent"))
        self.assertIsNotNone(row[2])
        self.assertIsNotNone(row[3])
        self.assertIsNotNone(row[4])
        self.assertIsNotNone(row[5])
        inbox = self.client.get("/support")
        self.assertIn("تاریخچه گفتگو".encode(), inbox.data)

    def test_support_sla_settings_are_validated_and_saved(self):
        page = self.client.get("/support/settings")
        self.assertEqual(page.status_code, 200)
        response = self.client.post(
            "/support/settings",
            data={
                "_csrf": self.csrf, "urgent": "1", "high": "4",
                "normal": "12", "low": "48",
            },
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            value = db.execute(
                "SELECT value FROM settings WHERE key='support_sla_hours'"
            ).fetchone()[0]
        self.assertEqual(json.loads(value), {"urgent": 1, "high": 4, "normal": 12, "low": 48})


    def _login_second_admin_client(self):
        client = self.app.test_client()
        login_page = client.get("/login")
        csrf_match = re.search(rb'name="_csrf" value="([^"]+)"', login_page.data)
        self.assertIsNotNone(csrf_match)
        response = client.post(
            "/login",
            data={
                "_csrf": csrf_match.group(1).decode(),
                "username": "test",
                "password": "test-only-password",
            },
        )
        self.assertEqual(response.status_code, 302)
        return client

    def test_security_dashboard_records_active_session_and_events(self):
        response = self.client.get("/security")
        self.assertEqual(response.status_code, 200)
        self.assertIn("نشست‌های فعال".encode(), response.data)
        self.assertIn(b"login_success", response.data)
        with sqlite3.connect(self.db_path) as db:
            session_row = db.execute(
                "SELECT user_type,user_id,revoked_at FROM web_sessions"
            ).fetchone()
        self.assertEqual(session_row, ("admin", "admin", None))

    def test_revoking_a_session_invalidates_its_next_request(self):
        other = self._login_second_admin_client()
        with other.session_transaction() as other_session:
            other_id = other_session["security_session_id"]
        response = self.client.post(
            f"/security/sessions/{other_id}/revoke",
            data={"_csrf": self.csrf},
        )
        self.assertEqual(response.status_code, 302)
        blocked = other.get("/")
        self.assertEqual(blocked.status_code, 302)
        self.assertIn("/login", blocked.location)
        with sqlite3.connect(self.db_path) as db:
            revoked = db.execute(
                "SELECT revoked_at FROM web_sessions WHERE id=?", (other_id,)
            ).fetchone()[0]
        self.assertIsNotNone(revoked)

    def test_revoke_others_keeps_current_session_active(self):
        other = self._login_second_admin_client()
        with other.session_transaction() as other_session:
            other_id = other_session["security_session_id"]
        with self.client.session_transaction() as current_session:
            current_id = current_session["security_session_id"]
        response = self.client.post(
            "/security/sessions/revoke-others",
            data={"_csrf": self.csrf},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(other.get("/").status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            rows = dict(db.execute(
                "SELECT id,revoked_at FROM web_sessions"
            ).fetchall())
        self.assertIsNone(rows[current_id])
        self.assertIsNotNone(rows[other_id])

    def test_session_ip_change_is_recorded_as_security_event(self):
        response = self.client.get("/", environ_base={"REMOTE_ADDR": "192.0.2.77"})
        self.assertEqual(response.status_code, 200)
        with sqlite3.connect(self.db_path) as db:
            event = db.execute(
                "SELECT event_type,risk_level FROM security_events WHERE event_type='session_ip_changed' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(event, ("session_ip_changed", "medium"))

    def test_failed_login_is_recorded(self):
        bad = self.app.test_client()
        login_page = bad.get("/login")
        csrf_match = re.search(rb'name="_csrf" value="([^"]+)"', login_page.data)
        bad.post(
            "/login",
            data={
                "_csrf": csrf_match.group(1).decode(),
                "username": "wrong-user",
                "password": "wrong-password",
            },
        )
        with sqlite3.connect(self.db_path) as db:
            event = db.execute(
                "SELECT event_type,risk_level FROM security_events WHERE event_type='login_failure' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(event, ("login_failure", "medium"))


    def test_new_ip_login_is_flagged_as_high_risk(self):
        client = self.app.test_client()
        login_page = client.get("/login", environ_base={"REMOTE_ADDR": "198.51.100.19"})
        csrf_match = re.search(rb'name="_csrf" value="([^"]+)"', login_page.data)
        client.post(
            "/login",
            data={
                "_csrf": csrf_match.group(1).decode(),
                "username": "test",
                "password": "test-only-password",
            },
            environ_base={"REMOTE_ADDR": "198.51.100.19"},
        )
        with sqlite3.connect(self.db_path) as db:
            event = db.execute(
                "SELECT event_type,risk_level FROM security_events WHERE event_type='new_ip_login' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(event, ("new_ip_login", "high"))

    def test_logout_revokes_server_side_session(self):
        with self.client.session_transaction() as current_session:
            sid = current_session["security_session_id"]
        response = self.client.get("/logout")
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            revoked = db.execute(
                "SELECT revoked_at FROM web_sessions WHERE id=?", (sid,)
            ).fetchone()[0]
            event = db.execute(
                "SELECT event_type FROM security_events WHERE event_type='logout' ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
        self.assertIsNotNone(revoked)
        self.assertEqual(event, "logout")


    def test_advanced_payment_hub_page_and_wallet_configuration(self):
        response = self.client.get("/payments/hub")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Coino Live".encode(), response.data)
        self.assertIn("کیف پول مستقیم".encode(), response.data)
        response = self.client.post("/payments/hub/wallet", data={
            "_csrf": self.csrf, "method_key": "usdt_trc20",
            "asset": "USDT", "network": "TRC20",
            "wallet_address": "TWalletAddressExample",
            "toman_per_coin": "90000", "decimals": "6",
            "confirmations": "20", "instructions": "فقط شبکه TRC20",
            "token_contract": "TTokenContract", "enabled": "1"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT asset,network,wallet_address,toman_per_coin,confirmations,enabled "
                "FROM crypto_wallet_methods WHERE method_key='usdt_trc20'"
            ).fetchone()
        self.assertEqual(row, ("USDT", "TRC20", "TWalletAddressExample", "90000", 20, 1))

    def test_customer_can_select_wallet_method_from_secure_checkout_link(self):
        os.environ["WEB_PUBLIC_URL"] = "https://shop.example"
        self.client.post("/payments/hub/wallet", data={
            "_csrf": self.csrf, "method_key": "usdt_trc20",
            "asset": "USDT", "network": "TRC20",
            "wallet_address": "TWalletAddressExample",
            "toman_per_coin": "90000", "decimals": "6",
            "confirmations": "20", "instructions": "فقط شبکه TRC20",
            "token_contract": "", "enabled": "1"
        })
        with sqlite3.connect(self.db_path) as db:
            db.execute("""INSERT INTO orders VALUES(
                8,12345,'basic','buyer8','vless',4,20,1,180000,
                'awaiting_receipt',NULL,NULL,NULL,NULL,'udp',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP
            )""")
            db.commit()
        response = self.client.post("/payments/hub/order/checkout-link", data={
            "_csrf": self.csrf, "order_id": "8"
        }, follow_redirects=False)
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as current_session:
            flashes = current_session.get("_flashes", [])
        link = next(message for category, message in flashes if "pay/select/" in message)
        url = link.split(":", 1)[1].strip()
        selection = self.client.get(url.replace("https://shop.example", ""))
        self.assertEqual(selection.status_code, 200)
        self.assertIn("USDT".encode(), selection.data)
        self.assertIn("TRC20".encode(), selection.data)

    def test_payment_page_offers_real_bank_gateway_configuration(self):
        response = self.client.get("/payments")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Telegram Stars", response.data)
        self.assertIn("ربات تلگرام".encode(), response.data)
        self.assertIn("زرین".encode(), response.data)
        self.assertIn("زیبال".encode(), response.data)
        self.assertIn(b'name="merchant_secret"', response.data)
        self.assertIn(b'name="sandbox"', response.data)

    def test_gateway_credentials_are_encrypted_and_configurable(self):
        response = self.client.post("/payments/gateway/zarinpal", data={
            "_csrf": self.csrf, "merchant_secret": "merchant-test-secret",
            "enabled": "1", "sandbox": "1"
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                "SELECT secret_enc,enabled,sandbox FROM gateway_payment_configs WHERE provider='zarinpal'"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertNotIn("merchant-test-secret", row[0])
        self.assertEqual(row[1:], (1, 1))

    def test_legacy_crypto_toggle_does_not_force_disable_payment_methods(self):
        response = self.client.post("/payments/crypto", data={
            "_csrf": self.csrf, "enabled": "1", "provider": "example",
            "network": "TRC20", "address": "TExample"
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/payments/hub"))
        with sqlite3.connect(self.db_path) as db:
            value = db.execute(
                "SELECT value FROM settings WHERE key='gateway_crypto_enabled'"
            ).fetchone()
        self.assertIsNone(value)

if __name__ == "__main__":
    unittest.main()
