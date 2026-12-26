import os
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock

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
                CREATE TABLE plans(
                    code TEXT PRIMARY KEY, protocol TEXT, inbound_id INTEGER, volume_gb INTEGER,
                    months INTEGER, price INTEGER, enabled INTEGER, transport TEXT
                );
                INSERT INTO plans VALUES('basic','vless',1,10,1,10000,1,'udp');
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

    def test_delete_representative_profile_preserves_customer_and_history(self):
        self._login_as_admin()
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE representatives SET telegram_id=1 WHERE id=?", (self.rep_a,))
            conn.execute(
                "INSERT INTO representative_vpnui_links(representative_id,vpnui_username,password_enc) VALUES(?,?,?)",
                (self.rep_a, "reseller-a", "encrypted"),
            )
            conn.commit()
        response = self.client.post(
            f"/representatives/{self.rep_a}/delete",
            data={"_csrf": "test-csrf", "mode": "profile"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            self.assertIsNone(conn.execute("SELECT id FROM representatives WHERE id=?", (self.rep_a,)).fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users WHERE telegram_id=1").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders WHERE id=11").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM accounts WHERE id=101").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM representative_vpnui_links WHERE representative_id=?", (self.rep_a,)).fetchone()[0], 0)

    def test_delete_representative_all_removes_local_customer_data_and_allows_reapply(self):
        self._login_as_admin()
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE representatives SET telegram_id=1 WHERE id=?", (self.rep_a,))
            conn.commit()
        response = self.client.post(
            f"/representatives/{self.rep_a}/delete",
            data={"_csrf": "test-csrf", "mode": "all"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            self.assertIsNone(conn.execute("SELECT id FROM representatives WHERE id=?", (self.rep_a,)).fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users WHERE telegram_id=1").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders WHERE id=11").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM accounts WHERE id=101").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users WHERE telegram_id=2").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders WHERE id=22").fetchone()[0], 1)
        from app.telegram_representatives import submit_representative_application, review_representative_application
        application_id = submit_representative_application(self.path, 1, "Alice Reapply")
        result = review_representative_application(self.path, application_id, True, "admin")
        self.assertIsNotNone(result["representative_id"])
        self.assertNotEqual(result["representative_id"], self.rep_a)

    def test_representative_can_set_own_brand_name(self):
        page = self.client.get("/rep/branding")
        self.assertEqual(page.status_code, 200)
        response = self.client.post("/rep/branding", data={
            "_csrf": "test-csrf", "brand_name": "VIP Source",
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(
                conn.execute("SELECT brand_name FROM representatives WHERE id=?", (self.rep_a,)).fetchone()[0],
                "VIP Source",
            )
            self.assertEqual(
                conn.execute("SELECT brand_name FROM representatives WHERE id=?", (self.rep_b,)).fetchone()[0],
                "Rep B",
            )

    def test_manager_can_set_a_specific_representative_brand(self):
        self._login_as_admin()
        page = self.client.get(f"/representatives/{self.rep_a}/branding")
        self.assertEqual(page.status_code, 200)
        response = self.client.post(f"/representatives/{self.rep_a}/branding", data={
            "_csrf": "test-csrf", "brand_name": "FastNet",
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(
                conn.execute("SELECT brand_name FROM representatives WHERE id=?", (self.rep_a,)).fetchone()[0],
                "FastNet",
            )
            self.assertEqual(
                conn.execute("SELECT brand_name FROM representatives WHERE id=?", (self.rep_b,)).fetchone()[0],
                "Rep B",
            )

    def tearDown(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def _login_as_admin(self):
        with self.client.session_transaction() as sess:
            sess.clear()
            sess["ok"] = True
            sess["_csrf"] = "test-csrf"

    def test_admin_settings_show_live_inbounds_as_multi_select(self):
        from unittest.mock import patch, AsyncMock
        self._login_as_admin()
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "UPDATE representatives SET allowed_inbounds_json='[4]' WHERE id=?",
                (self.rep_a,),
            )
            conn.commit()
        with patch("app.web_representatives.fetch_live_inbounds", return_value=[
            {"id": 4, "protocol": "vless", "port": 443, "remark": "Main"},
            {"id": 9, "protocol": "trojan", "port": 8443, "remark": "Backup"},
        ]):
            response = self.client.get(f"/representatives/{self.rep_a}/settings")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'name="inbounds" value="4" checked', response.data)
        self.assertIn(b'name="inbounds" value="9"', response.data)
        self.assertIn("Inboundهای مجاز".encode(), response.data)

    def test_admin_can_save_only_selected_live_inbounds(self):
        from unittest.mock import patch
        self._login_as_admin()
        form = {
            "_csrf": "test-csrf",
            "protocols": "",
            "inbounds": ["4", "9"],
            "markup_percent": "0",
            "discount_percent": "0",
        }
        with patch("app.web_representatives.fetch_live_inbounds", return_value=[
            {"id": 4, "protocol": "vless", "port": 443},
            {"id": 9, "protocol": "trojan", "port": 8443},
        ]):
            response = self.client.post(
                f"/representatives/{self.rep_a}/settings", data=form
            )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            saved = conn.execute(
                "SELECT allowed_inbounds_json FROM representatives WHERE id=?",
                (self.rep_a,),
            ).fetchone()[0]
        self.assertEqual(__import__("json").loads(saved), [4, 9])

    def test_admin_cannot_save_unknown_inbound_id(self):
        from unittest.mock import patch
        self._login_as_admin()
        form = {
            "_csrf": "test-csrf",
            "protocols": "",
            "inbounds": ["999"],
            "markup_percent": "0",
            "discount_percent": "0",
        }
        with patch("app.web_representatives.fetch_live_inbounds", return_value=[
            {"id": 4, "protocol": "vless", "port": 443},
        ]):
            response = self.client.post(
                f"/representatives/{self.rep_a}/settings", data=form
            )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            saved = conn.execute(
                "SELECT allowed_inbounds_json FROM representatives WHERE id=?",
                (self.rep_a,),
            ).fetchone()[0]
        self.assertEqual(__import__("json").loads(saved), [])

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

    def test_rep_orders_show_receipt_preview_and_web_review_actions(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE orders SET receipt_file_id='photo-file' WHERE id=11")
            conn.commit()
        response = self.client.get("/rep/orders")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'/rep/orders/11/receipt', response.data)
        self.assertIn(b'/rep/orders/11/approve', response.data)
        self.assertIn(b'/rep/orders/11/reject', response.data)

    def test_rep_receipt_route_returns_inline_image_bytes(self):
        from unittest.mock import patch
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE orders SET receipt_file_id='photo-file' WHERE id=11")
            conn.commit()
        with patch("app.web_representatives.run_receipt_download", return_value=b"fake-image-bytes") as fetch:
            response = self.client.get("/rep/orders/11/receipt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"fake-image-bytes")
        self.assertTrue(response.headers.get("Content-Disposition", "").startswith("inline;"))
        fetch.assert_called_once_with("photo-file")

    def test_admin_sidebar_has_representative_management_links(self):
        self._login_as_admin()
        response = self.client.get("/representatives")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/representatives"', response.data)
        self.assertIn(b'href="/representative-applications"', response.data)
        self.assertIn(b'href="/representative-contract-plans"', response.data)

    def test_admin_can_review_representative_application_from_web(self):
        self._login_as_admin()
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """INSERT INTO representative_applications
                (telegram_id,full_name,contact,note) VALUES(9001,'Applicant Web','09120000000','test request')"""
            )
            application_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.commit()
        listing = self.client.get("/representative-applications")
        self.assertEqual(listing.status_code, 200)
        self.assertIn(b"Applicant Web", listing.data)
        response = self.client.post(
            f"/representative-applications/{application_id}/review",
            data={"_csrf": "test-csrf", "decision": "approve"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            app_row = conn.execute(
                "SELECT status,representative_id FROM representative_applications WHERE id=?",
                (application_id,),
            ).fetchone()
            rep_row = conn.execute(
                "SELECT username,telegram_id FROM representatives WHERE id=?",
                (app_row[1],),
            ).fetchone()
        self.assertEqual(app_row[0], "approved")
        self.assertIsNotNone(rep_row)
        self.assertEqual(rep_row[1], 9001)
        self.assertTrue(rep_row[0].startswith("tg9001"))

    def test_admin_can_reject_representative_application_from_web(self):
        self._login_as_admin()
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "INSERT INTO representative_applications(telegram_id,full_name) VALUES(9002,'Reject Me')"
            )
            application_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.commit()
        response = self.client.post(
            f"/representative-applications/{application_id}/review",
            data={"_csrf": "test-csrf", "decision": "reject"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            status = conn.execute(
                "SELECT status FROM representative_applications WHERE id=?",
                (application_id,),
            ).fetchone()[0]
        self.assertEqual(status, "rejected")

    def test_admin_can_open_representative_contract_plan_management_from_representatives(self):
        self._login_as_admin()
        listing = self.client.get("/representatives")
        self.assertEqual(listing.status_code, 200)
        self.assertIn(b"/representative-contract-plans", listing.data)
        page = self.client.get("/representative-contract-plans")
        self.assertEqual(page.status_code, 200)
        self.assertIn("ساخت پلن نمایندگی".encode(), page.data)
        self.assertIn("ماهانه نامحدود".encode(), page.data)
        self.assertIn("بر اساس تعداد اکانت".encode(), page.data)

    def test_rep_can_approve_own_order_from_web_panel(self):
        from unittest.mock import patch
        with patch("app.web_representatives.run_approve_order", return_value="اکانت ساخته شد") as approve:
            response = self.client.post("/rep/orders/11/approve", data={"_csrf": "test-csrf"})
        self.assertEqual(response.status_code, 302)
        approve.assert_called_once_with(11)
        with sqlite3.connect(self.path) as conn:
            audit = conn.execute(
                "SELECT COUNT(*) FROM representative_audit WHERE action='payment_approved_web' AND entity_id='11'"
            ).fetchone()[0]
        self.assertEqual(audit, 1)

    def test_rep_cannot_approve_another_representatives_order(self):
        from unittest.mock import patch
        with patch("app.web_representatives.run_approve_order") as approve:
            response = self.client.post("/rep/orders/22/approve", data={"_csrf": "test-csrf"})
        self.assertEqual(response.status_code, 404)
        approve.assert_not_called()

    def test_rep_can_reject_own_order_from_web_panel(self):
        from unittest.mock import patch
        with patch("app.web_representatives.run_reject_order", return_value="رسید رد شد") as reject:
            response = self.client.post("/rep/orders/11/reject", data={"_csrf": "test-csrf"})
        self.assertEqual(response.status_code, 302)
        reject.assert_called_once_with(11)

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



    def test_rep_finance_page_is_tenant_scoped(self):
        from app.representative_finance import adjust_wallet
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            adjust_wallet(conn, self.rep_a, 1000, "A private commission", "system")
            adjust_wallet(conn, self.rep_b, 9000, "B private commission", "system")
        response = self.client.get("/rep/finance")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"A private commission", response.data)
        self.assertNotIn(b"B private commission", response.data)
        self.assertIn(b"1,000", response.data)

    def test_rep_can_reserve_only_available_wallet_balance(self):
        from app.representative_finance import adjust_wallet
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            adjust_wallet(conn, self.rep_a, 1000, "commission", "system")
        response = self.client.post(
            "/rep/finance/request",
            data={"_csrf": "test-csrf", "amount": "700", "note": "payout"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            status, amount = conn.execute(
                "SELECT status,amount FROM representative_settlements WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()
            self.assertEqual((status, amount), ("pending", 700))
            conn.row_factory = sqlite3.Row
            self.assertEqual(
                __import__("app.representative_finance", fromlist=["available_balance"])
                .available_balance(conn, self.rep_a),
                300,
            )

    def test_rep_cannot_request_more_than_own_wallet_balance(self):
        response = self.client.post(
            "/rep/finance/request",
            data={"_csrf": "test-csrf", "amount": "1", "note": "overdraw"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM representative_settlements WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()[0]
        self.assertEqual(count, 0)



    def test_admin_can_manage_price_book_and_view_scoped_performance(self):
        self._login_as_admin()
        page = self.client.get(f"/representatives/{self.rep_a}/price-book")
        self.assertEqual(page.status_code, 200)
        saved = self.client.post(
            f"/representatives/{self.rep_a}/price-book",
            data={
                "_csrf": "test-csrf",
                "scope_type": "plan",
                "scope_key": "basic",
                "price": "5500",
            },
        )
        self.assertEqual(saved.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT scope_type,scope_key,price FROM representative_price_rules WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()
        self.assertEqual(row, ("plan", "basic", 5500))
        report = self.client.get(f"/representatives/{self.rep_a}/performance")
        self.assertEqual(report.status_code, 200)
        self.assertIn("Rep A".encode(), report.data)
        self.assertNotIn("Rep B".encode(), report.data)
        self.assertIn(b"1,000", report.data)


    def test_price_book_hides_legacy_representative_only_dynamic_plans(self):
        self._login_as_admin()
        with sqlite3.connect(self.path) as conn:
            conn.execute("INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport) VALUES('rep-dyn-legacy','vless',1,20,1,20000,1,'udp')")
            conn.execute("""INSERT INTO orders
                (id,telegram_id,plan_code,username,protocol,amount,status,representative_id)
                VALUES(33,1,'rep-dyn-legacy','rep-dyn-user','vless',20000,'paid',?)""",
                (self.rep_a,))
            conn.commit()
        page = self.client.get(f"/representatives/{self.rep_a}/price-book")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b"rep-dyn-legacy", page.data)
        response = self.client.post(
            f"/representatives/{self.rep_a}/price-book",
            data={"_csrf":"test-csrf","scope_type":"plan","scope_key":"rep-dyn-legacy","price":"25000"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM representative_price_rules WHERE representative_id=? AND scope_key='rep-dyn-legacy'",
                (self.rep_a,),
            ).fetchone()[0],0)

    def test_admin_can_save_advanced_representative_sales_quotas(self):
        from unittest.mock import patch
        self._login_as_admin()
        form = {
            "_csrf": "test-csrf", "protocols": "", "inbounds": [],
            "markup_percent": "0", "discount_percent": "0",
            "commission_percent": "5", "daily_sales_limit": "",
            "monthly_sales_limit": "", "max_customers": "",
            "max_active_accounts": "", "credit_limit": "50000",
            "daily_sales_amount_limit": "100000",
            "monthly_sales_amount_limit": "500000",
            "max_pending_orders": "4", "max_order_amount": "75000",
            "max_total_accounts": "120", "max_total_volume_gb": "5000",
            "daily_volume_limit_gb": "300", "monthly_volume_limit_gb": "2000",
            "max_actual_usage_gb": "800",
        }
        with patch("app.web_representatives.fetch_live_inbounds", return_value=[]):
            response = self.client.post(
                f"/representatives/{self.rep_a}/settings", data=form
            )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute("""
                SELECT credit_limit,daily_sales_amount_limit,monthly_sales_amount_limit,
                       max_pending_orders,max_order_amount,max_total_accounts,max_total_volume_gb,
                       daily_volume_limit_gb,monthly_volume_limit_gb,max_actual_usage_gb,commission_percent
                FROM representatives WHERE id=?
            """, (self.rep_a,)).fetchone()
        self.assertEqual(row, (50000, 100000, 500000, 4, 75000, 120, 5000, 300, 2000, 800, 5.0))


    def test_zero_representative_settings_are_saved_as_unlimited(self):
        from unittest.mock import patch
        self._login_as_admin()
        fields = (
            "max_customers", "max_active_accounts", "daily_sales_limit", "monthly_sales_limit",
            "daily_sales_amount_limit", "monthly_sales_amount_limit", "max_pending_orders",
            "max_order_amount", "max_total_accounts", "max_total_volume_gb",
            "daily_volume_limit_gb", "monthly_volume_limit_gb", "max_actual_usage_gb",
        )
        form = {
            "_csrf": "test-csrf", "protocols": "", "inbounds": [],
            "markup_percent": "0", "discount_percent": "0", "commission_percent": "5",
            "credit_limit": "0",
        }
        form.update({key: "0" for key in fields})
        with patch("app.web_representatives.fetch_live_inbounds", return_value=[]):
            response = self.client.post(f"/representatives/{self.rep_a}/settings", data=form)
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT "+",".join(fields)+",credit_limit FROM representatives WHERE id=?",
                (self.rep_a,),
            ).fetchone()
        self.assertEqual(row, tuple(0 for _ in range(len(fields)+1)))
        page = self.client.get(f"/representatives/{self.rep_a}/settings")
        self.assertEqual(page.status_code, 200)
        self.assertIn("۰ = نامحدود".encode(), page.data)

    def test_rep_can_create_edit_and_toggle_own_custom_plan(self):
        from unittest.mock import patch
        inbound_rows = [{"id": 4, "protocol": "vless", "remark": "Allowed", "enable": True}]
        with patch("app.web_representatives.load_config", return_value=None), patch("app.web_representatives.list_representative_inbounds", new_callable=AsyncMock, return_value=inbound_rows):
            page = self.client.get("/rep/plans")
            self.assertEqual(page.status_code, 200)
            created = self.client.post("/rep/plans", data={
                "_csrf": "test-csrf", "name": "Custom 10G", "description": "My plan",
                "protocol": "vless", "inbound_id": "4", "volume_gb": "100",
                "min_gb": "5", "max_gb": "100", "months": "2",
                "pricing_mode": "per_gb", "price": "15000",
            })
        self.assertEqual(created.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT id,price,volume_gb,months,pricing_mode FROM representative_plans WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()
        self.assertEqual(row[1:], (15000, 100, 2, "per_gb"))
        plan_id = row[0]
        with patch("app.web_representatives.load_config", return_value=None), patch("app.web_representatives.list_representative_inbounds", new_callable=AsyncMock, return_value=inbound_rows):
            edit_page = self.client.get(f"/rep/plans/{plan_id}/edit")
            self.assertEqual(edit_page.status_code, 200)
            updated = self.client.post(f"/rep/plans/{plan_id}/edit", data={
                "_csrf": "test-csrf", "name": "Custom 20G", "description": "Updated",
                "inbound_id": "4", "volume_gb": "20", "months": "3",
                "pricing_mode": "fixed", "price": "120000",
            })
        self.assertEqual(updated.status_code, 302)
        toggled = self.client.post(
            f"/rep/plans/{plan_id}/toggle", data={"_csrf": "test-csrf"}
        )
        self.assertEqual(toggled.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT name,price,volume_gb,months,enabled FROM representative_plans WHERE id=?",
                (plan_id,),
            ).fetchone()
        self.assertEqual(row, ("Custom 20G", 120000, 20, 3, 0))

    def test_representative_per_gb_plan_accepts_zero_maximum_volume(self):
        from unittest.mock import patch
        inbound_rows = [{"id": 4, "protocol": "vless", "remark": "Allowed", "enable": True}]
        with patch("app.web_representatives.load_config", return_value=None), patch(
            "app.web_representatives.list_representative_inbounds",
            new_callable=AsyncMock, return_value=inbound_rows
        ):
            page = self.client.get("/rep/plans")
            self.assertEqual(page.status_code, 200)
            self.assertIn("صفر = بدون سقف".encode(), page.data)
            created = self.client.post("/rep/plans", data={
                "_csrf": "test-csrf", "name": "Unlimited Volume",
                "description": "بدون حداکثر حجم", "protocol": "vless",
                "inbound_id": "4", "volume_gb": "0", "min_gb": "5",
                "max_gb": "0", "months": "2", "pricing_mode": "per_gb",
                "price": "15000",
            })
        self.assertEqual(created.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT min_gb,max_gb,volume_gb FROM representative_plans WHERE name='Unlimited Volume'"
            ).fetchone()
        self.assertEqual(row, (5, 0, 0))

    def test_rep_can_delete_own_plan_without_deleting_historical_orders(self):
        with sqlite3.connect(self.path) as conn:
            cur = conn.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,months,pricing_mode,price)
                VALUES(?, 'Delete Me', 'vless', 4, 10, 1, 'fixed', 10000)
            """, (self.rep_a,))
            plan_id = cur.lastrowid
            conn.execute("""
                INSERT INTO orders
                (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,amount,
                 representative_id,representative_plan_id)
                VALUES(1001, ?, 'historical-user', 'vless', 4, 10, 1, 10000, ?, ?)
            """, (f"rep-{plan_id}", self.rep_a, plan_id))
            conn.commit()
        response = self.client.post(
            f"/rep/plans/{plan_id}/delete", data={"_csrf": "test-csrf"}
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            plan = conn.execute(
                "SELECT 1 FROM representative_plans WHERE id=?", (plan_id,)
            ).fetchone()
            order = conn.execute(
                "SELECT representative_plan_id,username FROM orders WHERE representative_plan_id=?",
                (plan_id,),
            ).fetchone()
            audit = conn.execute(
                "SELECT action FROM representative_audit WHERE entity_id=? ORDER BY id DESC LIMIT 1",
                (str(plan_id),),
            ).fetchone()
        self.assertIsNone(plan)
        self.assertEqual(order, (plan_id, "historical-user"))
        self.assertEqual(audit[0], "plan_deleted")

    def test_rep_cannot_delete_another_representatives_plan(self):
        with sqlite3.connect(self.path) as conn:
            cur = conn.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,months,pricing_mode,price)
                VALUES(?, 'Other Rep Plan', 'vless', 4, 10, 1, 'fixed', 10000)
            """, (self.rep_b,))
            plan_id = cur.lastrowid
            conn.commit()
        response = self.client.post(
            f"/rep/plans/{plan_id}/delete", data={"_csrf": "test-csrf"}
        )
        self.assertEqual(response.status_code, 404)
        with sqlite3.connect(self.path) as conn:
            plan = conn.execute(
                "SELECT representative_id FROM representative_plans WHERE id=?", (plan_id,)
            ).fetchone()
        self.assertEqual(plan[0], self.rep_b)

    def test_rep_can_create_plan_for_any_inbound_visible_in_own_panel(self):
        from unittest.mock import patch
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "UPDATE representatives SET allowed_inbounds_json='[9]' WHERE id=?",
                (self.rep_a,),
            )
            conn.commit()
        with patch("app.web_representatives.load_config", return_value=None), patch("app.web_representatives.list_representative_inbounds", new_callable=AsyncMock, return_value=[
            {"id": 4, "protocol": "vless", "enable": True},
        ]):
            response = self.client.post("/rep/plans", data={
                "_csrf": "test-csrf", "name": "Visible Inbound", "description": "",
                "protocol": "vless", "inbound_id": "4", "volume_gb": "10",
                "months": "1", "pricing_mode": "fixed", "price": "10000",
            })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM representative_plans WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()[0]
        self.assertEqual(count, 1)


    def test_rep_can_manage_own_card_payment_method(self):
        first = self.client.post("/rep/payments", data={
            "_csrf": "test-csrf", "label": "کارت اصلی",
            "card_number": "6037-9900-1234-5678",
            "cardholder": "صاحب کارت", "instructions": "مبلغ دقیق واریز شود",
        })
        self.assertEqual(first.status_code, 302)
        second = self.client.post("/rep/payments", data={
            "_csrf": "test-csrf", "label": "کارت دوم",
            "card_number": "5892 1000 0000 0000",
            "cardholder": "صاحب کارت دوم", "instructions": "",
        })
        self.assertEqual(second.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            rows = conn.execute(
                "SELECT id,card_number,active FROM representative_payment_methods WHERE representative_id=? ORDER BY id",
                (self.rep_a,),
            ).fetchall()
        self.assertEqual(rows[0][1:], ("6037990012345678", 1))
        self.assertEqual(rows[1][1:], ("5892100000000000", 0))
        activate = self.client.post(
            f"/rep/payments/{rows[1][0]}/activate", data={"_csrf": "test-csrf"}
        )
        self.assertEqual(activate.status_code, 302)
        page = self.client.get("/rep/payments")
        self.assertEqual(page.status_code, 200)
        self.assertIn("روش فعال".encode(), page.data)
        self.assertNotIn(b"6037990012345678", page.data)
        with sqlite3.connect(self.path) as conn:
            active = conn.execute(
                "SELECT card_number FROM representative_payment_methods WHERE representative_id=? AND active=1",
                (self.rep_a,),
            ).fetchone()[0]
        self.assertEqual(active, "5892100000000000")

    def test_rep_cannot_activate_another_representatives_card(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("""
                INSERT INTO representative_payment_methods
                (representative_id,card_number,cardholder,active)
                VALUES(?,?,?,1)
            """, (self.rep_b, "6037990012345678", "Other Rep"))
            conn.commit()
            method_id = conn.execute(
                "SELECT id FROM representative_payment_methods WHERE representative_id=?",
                (self.rep_b,),
            ).fetchone()[0]
        response = self.client.post(
            f"/rep/payments/{method_id}/activate", data={"_csrf": "test-csrf"}
        )
        self.assertEqual(response.status_code, 404)
        with sqlite3.connect(self.path) as conn:
            active = conn.execute(
                "SELECT active FROM representative_payment_methods WHERE id=?",
                (method_id,),
            ).fetchone()[0]
        self.assertEqual(active, 1)


    def test_admin_can_view_and_disable_representative_payment_method(self):
        self._login_as_admin()
        with sqlite3.connect(self.path) as conn:
            conn.execute("""
                INSERT INTO representative_payment_methods
                (representative_id,label,card_number,cardholder,active)
                VALUES(?,?,?,?,1)
            """, (self.rep_a, "Card", "6037990012345678", "Rep A"))
            conn.commit()
            method_id = conn.execute(
                "SELECT id FROM representative_payment_methods WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()[0]
        page = self.client.get(f"/representatives/{self.rep_a}/payments")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"6037990012345678", page.data)
        response = self.client.post(
            f"/representatives/{self.rep_a}/payments/{method_id}/disable",
            data={"_csrf": "test-csrf"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            active = conn.execute(
                "SELECT active FROM representative_payment_methods WHERE id=?",
                (method_id,),
            ).fetchone()[0]
        self.assertEqual(active, 0)


    def test_admin_can_create_contract_plans_and_assign_account_quantity(self):
        self._login_as_admin()
        created = self.client.post("/representative-contract-plans/create", data={
            "_csrf": "test-csrf", "name": "پایه ماهانه", "description": "تست",
            "plan_type": "monthly", "duration_months": "3", "price": "3000000",
            "price_per_account": "0", "min_accounts": "1", "max_accounts": "1",
        })
        self.assertEqual(created.status_code, 302)
        created2 = self.client.post("/representative-contract-plans/create", data={
            "_csrf": "test-csrf", "name": "بسته ۵ تا ۱۰۰۰", "description": "",
            "plan_type": "per_account", "duration_months": "2", "price": "0",
            "price_per_account": "150000", "min_accounts": "5", "max_accounts": "1000",
        })
        self.assertEqual(created2.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            plan_id = conn.execute(
                "SELECT id FROM representative_contract_plans WHERE name=?",
                ("بسته ۵ تا ۱۰۰۰",),
            ).fetchone()[0]
        assigned = self.client.post("/representative-contracts/assign", data={
            "_csrf": "test-csrf", "representative_id": str(self.rep_a),
            "plan_id": str(plan_id), "quantity": "10", "note": "آزمایشی",
        })
        self.assertEqual(assigned.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT quantity,amount,status FROM representative_contracts WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()
        self.assertEqual(row, (10, 1500000, "active"))

    def test_account_contract_rejects_quantity_outside_plan_bounds(self):
        self._login_as_admin()
        self.client.post("/representative-contract-plans/create", data={
            "_csrf": "test-csrf", "name": "محدود", "description": "",
            "plan_type": "per_account", "duration_months": "1", "price": "0",
            "price_per_account": "100000", "min_accounts": "5", "max_accounts": "20",
        })
        with sqlite3.connect(self.path) as conn:
            plan_id = conn.execute(
                "SELECT id FROM representative_contract_plans WHERE name='محدود'"
            ).fetchone()[0]
        self.client.post("/representative-contracts/assign", data={
            "_csrf": "test-csrf", "representative_id": str(self.rep_a),
            "plan_id": str(plan_id), "quantity": "4",
        })
        with sqlite3.connect(self.path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM representative_contracts WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()[0]
        self.assertEqual(count, 0)


    def test_admin_can_edit_representative_contract_plan(self):
        self._login_as_admin()
        self.client.post("/representative-contract-plans/create", data={
            "_csrf": "test-csrf", "name": "Original", "description": "Old",
            "plan_type": "monthly", "duration_months": "1", "price": "100000",
        })
        with sqlite3.connect(self.path) as conn:
            plan_id = conn.execute(
                "SELECT id FROM representative_contract_plans WHERE name='Original'"
            ).fetchone()[0]
        page = self.client.get(f"/representative-contract-plans/{plan_id}/edit")
        self.assertEqual(page.status_code, 200)
        response = self.client.post(f"/representative-contract-plans/{plan_id}/edit", data={
            "_csrf": "test-csrf", "name": "Updated", "description": "New",
            "plan_type": "per_account", "duration_months": "6", "price": "0",
            "price_per_account": "150000", "min_accounts": "5", "max_accounts": "1000",
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT name,plan_type,duration_months,price_per_account,min_accounts,max_accounts FROM representative_contract_plans WHERE id=?",
                (plan_id,),
            ).fetchone()
        self.assertEqual(row, ("Updated", "per_account", 6, 150000, 5, 1000))


    def test_rep_can_add_and_manage_supported_crypto_wallet(self):
        response = self.client.post("/rep/crypto-payments", data={
            "_csrf": "test-csrf", "asset": "USDT", "network": "TRC20",
            "label": "USDT Wallet", "wallet_address": "TXLAQ63Xg1NAzckPwKHvzw7CSEmLMEqcdj",
            "toman_per_coin": "90000", "confirmations": "20",
        })
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT asset,network,decimals,confirmations,active FROM representative_crypto_methods WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()
        self.assertEqual(row, ("USDT", "TRC20", 6, 20, 1))
        with sqlite3.connect(self.path) as conn:
            method_id = conn.execute(
                "SELECT id FROM representative_crypto_methods WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()[0]
        page = self.client.get("/rep/payments")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"USDT Wallet", page.data)
        toggled = self.client.post(
            f"/rep/crypto-payments/{method_id}/toggle", data={"_csrf": "test-csrf"}
        )
        self.assertEqual(toggled.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            active = conn.execute(
                "SELECT active FROM representative_crypto_methods WHERE id=?", (method_id,)
            ).fetchone()[0]
        self.assertEqual(active, 0)

    def test_admin_can_inspect_and_disable_representative_crypto_wallet(self):
        self._login_as_admin()
        from app.representative_crypto import ensure_schema, save_method
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            ensure_schema(conn)
            method_id = save_method(conn, self.rep_a, "BTC Main", "BTC", "BITCOIN",
                "1BoatSLRHtKNngkdXEeobR76b53LETtpyT", "3000000000", 8, 2)
            conn.commit()
        page = self.client.get(f"/representatives/{self.rep_a}/payments")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"BTC Main", page.data)
        response = self.client.post(
            f"/representatives/{self.rep_a}/crypto-payments/{method_id}/disable",
            data={"_csrf": "test-csrf"},
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            active = conn.execute(
                "SELECT active FROM representative_crypto_methods WHERE id=?", (method_id,)
            ).fetchone()[0]
        self.assertEqual(active, 0)



    def test_admin_can_create_and_assign_volume_representative_contract(self):
        self._login_as_admin()
        created = self.client.post("/representative-contract-plans/create", data={
            "_csrf": "test-csrf", "name": "بسته حجمی ۱۰۰۰", "description": "سه ماهه",
            "plan_type": "volume", "duration_months": "3", "price": "0",
            "price_per_account": "0", "min_accounts": "0", "max_accounts": "0",
            "price_per_gb_month": "10000", "min_gb": "500", "max_gb": "2000",
        })
        self.assertEqual(created.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT id,plan_type,price_per_gb_month,min_gb,max_gb FROM representative_contract_plans WHERE name='بسته حجمی ۱۰۰۰'"
            ).fetchone()
        self.assertEqual(row[1:], ("volume", 10000, 500, 2000))
        assigned = self.client.post("/representative-contracts/assign", data={
            "_csrf": "test-csrf", "representative_id": str(self.rep_a),
            "plan_id": str(row[0]), "quantity": "1000", "note": "قرارداد حجمی",
        })
        self.assertEqual(assigned.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            contract = conn.execute(
                "SELECT quantity,amount,status FROM representative_contracts WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()
        self.assertEqual(contract, (1000, 30000000, "active"))

        # Volume plans are independent of account-count bounds in both create and edit flows.
        edited = self.client.post(f"/representative-contract-plans/{row[0]}/edit", data={
            "_csrf": "test-csrf", "name": "بسته حجمی ۱۰۰۰", "description": "سه ماهه",
            "plan_type": "volume", "duration_months": "3", "price": "0",
            "price_per_account": "0", "min_accounts": "0", "max_accounts": "0",
            "price_per_gb_month": "10000", "min_gb": "500", "max_gb": "2000",
        })
        self.assertEqual(edited.status_code, 302)
        edit_page = self.client.get(f"/representative-contract-plans/{row[0]}/edit")
        self.assertEqual(edit_page.status_code, 200)
        self.assertIn(b'data-contract-account-fields hidden', edit_page.data)
        self.assertIn(b'const v=s.value==="per_account"', edit_page.data)
        with sqlite3.connect(self.path) as conn:
            bounds = conn.execute(
                "SELECT min_accounts,max_accounts FROM representative_contract_plans WHERE id=?",
                (row[0],),
            ).fetchone()
        self.assertEqual(bounds, (1, 1))

    def test_per_account_contract_accepts_zero_maximum_as_unlimited(self):
        self._login_as_admin()
        created = self.client.post("/representative-contract-plans/create", data={
            "_csrf": "test-csrf", "name": "بدون سقف تعداد", "description": "تست",
            "plan_type": "per_account", "duration_months": "2", "price": "0",
            "price_per_account": "10000", "min_accounts": "5", "max_accounts": "0",
            "price_per_gb_month": "0", "min_gb": "1", "max_gb": "0",
        })
        self.assertEqual(created.status_code, 302)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT id,min_accounts,max_accounts FROM representative_contract_plans WHERE name='بدون سقف تعداد'"
            ).fetchone()
        self.assertEqual(row[1:], (5, 0))
        page = self.client.get(f"/representative-contract-plans/{row[0]}/edit")
        self.assertEqual(page.status_code, 200)
        self.assertIn("۰ = بدون سقف".encode(), page.data)

    def test_volume_contract_rejects_quantity_above_optional_maximum(self):
        self._login_as_admin()
        self.client.post("/representative-contract-plans/create", data={
            "_csrf": "test-csrf", "name": "سقف حجمی", "description": "",
            "plan_type": "volume", "duration_months": "2", "price": "0",
            "price_per_account": "0", "min_accounts": "0", "max_accounts": "0",
            "price_per_gb_month": "5000", "min_gb": "100", "max_gb": "500",
        })
        with sqlite3.connect(self.path) as conn:
            plan_id = conn.execute(
                "SELECT id FROM representative_contract_plans WHERE name='سقف حجمی'"
            ).fetchone()[0]
        self.client.post("/representative-contracts/assign", data={
            "_csrf": "test-csrf", "representative_id": str(self.rep_a),
            "plan_id": str(plan_id), "quantity": "501",
        })
        with sqlite3.connect(self.path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM representative_contracts WHERE representative_id=?",
                (self.rep_a,),
            ).fetchone()[0]
        self.assertEqual(count, 0)

if __name__ == "__main__":
    unittest.main()
