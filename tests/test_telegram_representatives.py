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

    def test_one_time_deep_link_binds_real_sender_and_cannot_be_reused(self):
        from app.telegram_representatives import (
            issue_representative_telegram_token, consume_representative_telegram_token,
        )
        token = issue_representative_telegram_token(self.path, 1, "admin")
        result = consume_representative_telegram_token(self.path, token, 7002)
        self.assertEqual(result["telegram_id"], 7002)
        self.assertIsNone(consume_representative_telegram_token(self.path, token, 7003))
        self.assertEqual(representative_for_telegram(self.path, 7002)["id"], 1)

    def test_deep_link_rejects_telegram_id_already_owned_by_another_rep(self):
        from app.telegram_representatives import (
            issue_representative_telegram_token, consume_representative_telegram_token,
        )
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
        token = issue_representative_telegram_token(self.path, second_id, "admin")
        with self.assertRaises(ValueError):
            consume_representative_telegram_token(self.path, token, 7001)
        # A rejected attempt must not consume the token.
        self.assertEqual(consume_representative_telegram_token(self.path, token, 7002)["telegram_id"], 7002)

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


    def test_application_approval_creates_linked_representative_and_audit(self):
        from app.telegram_representatives import (
            submit_representative_application, review_representative_application,
        )
        from app.resellers import verify_password
        application_id = submit_representative_application(
            self.path, 8123, "Applicant One", "09120000000", "درخواست تست"
        )
        result = review_representative_application(
            self.path, application_id, True, "admin-1"
        )
        self.assertEqual(result["telegram_id"], 8123)
        self.assertTrue(result["credentials"]["password"])
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        rep = conn.execute(
            "SELECT * FROM representatives WHERE telegram_id=8123"
        ).fetchone()
        self.assertIsNotNone(rep)
        self.assertEqual(rep["display_name"], "Applicant One")
        self.assertTrue(verify_password(result["credentials"]["password"], rep["password_hash"]))
        self.assertEqual(
            conn.execute(
                "SELECT status FROM representative_applications WHERE id=?",
                (application_id,),
            ).fetchone()["status"],
            "approved",
        )
        self.assertEqual(
            conn.execute(
                "SELECT COUNT(*) FROM representative_audit WHERE action='application_approved'"
            ).fetchone()[0],
            1,
        )
        conn.close()

    def test_application_selects_per_account_contract_and_assigns_capacity_on_approval(self):
        from app.telegram_representatives import (
            submit_representative_application, review_representative_application,
        )
        conn = sqlite3.connect(self.path)
        conn.execute("""INSERT INTO representative_contract_plans
            (name,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts)
            VALUES('Ten seats','per_account',1,0,150000,5,50)""")
        plan_id = conn.execute(
            "SELECT id FROM representative_contract_plans WHERE name='Ten seats'"
        ).fetchone()[0]
        conn.commit()
        conn.close()
        application_id = submit_representative_application(
            self.path, 8124, "Applicant Two", "", "", plan_id, 10
        )
        result = review_representative_application(
            self.path, application_id, True, "admin-1"
        )
        self.assertEqual(result["credentials"]["contract"]["amount"], 1500000)
        conn = sqlite3.connect(self.path)
        contract = conn.execute(
            """SELECT quantity,amount,status FROM representative_contracts
            WHERE representative_id=?""", (result["representative_id"],)
        ).fetchone()
        self.assertEqual(contract, (10, 1500000, "active"))
        conn.close()

    def test_per_account_contract_zero_maximum_is_unlimited(self):
        from app.telegram_representatives import (
            submit_representative_application, review_representative_application,
        )
        conn = sqlite3.connect(self.path)
        conn.execute("""INSERT INTO representative_contract_plans
            (name,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts)
            VALUES('No Account Ceiling','per_account',1,0,10000,5,0)""")
        plan_id = conn.execute(
            "SELECT id FROM representative_contract_plans WHERE name='No Account Ceiling'"
        ).fetchone()[0]
        conn.commit()
        conn.close()
        application_id = submit_representative_application(
            self.path, 8129, "No Ceiling Applicant", "", "", plan_id, 500
        )
        result = review_representative_application(
            self.path, application_id, True, "admin-1"
        )
        conn = sqlite3.connect(self.path)
        contract = conn.execute(
            "SELECT quantity,amount,status FROM representative_contracts WHERE representative_id=?",
            (result["representative_id"],),
        ).fetchone()
        self.assertEqual(contract, (500, 5000000, "active"))
        conn.close()

    def test_legacy_representative_limit_schemas_migrate_without_data_loss(self):
        conn = sqlite3.connect(self.path)
        conn.execute("DROP TABLE representative_contract_plans")
        conn.execute("""CREATE TABLE representative_contract_plans(
            id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            description TEXT NOT NULL DEFAULT '',
            plan_type TEXT NOT NULL CHECK(plan_type IN ('monthly','per_account')),
            duration_months INTEGER NOT NULL DEFAULT 1 CHECK(duration_months BETWEEN 1 AND 120),
            price INTEGER NOT NULL DEFAULT 0 CHECK(price>=0),
            price_per_account INTEGER NOT NULL DEFAULT 0 CHECK(price_per_account>=0),
            min_accounts INTEGER NOT NULL DEFAULT 1 CHECK(min_accounts>=1),
            max_accounts INTEGER NOT NULL DEFAULT 1 CHECK(max_accounts>=min_accounts),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""INSERT INTO representative_contract_plans
            (name,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts)
            VALUES('Legacy Contract','per_account',1,0,1000,1,10)""")
        conn.execute("DROP TABLE representative_plans")
        conn.execute("""CREATE TABLE representative_plans(
            id INTEGER PRIMARY KEY AUTOINCREMENT,representative_id INTEGER NOT NULL,name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',protocol TEXT NOT NULL,inbound_id INTEGER NOT NULL,
            volume_gb INTEGER NOT NULL CHECK(volume_gb>=0),months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 120),
            min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb>=1),
            max_gb INTEGER NOT NULL DEFAULT 10000 CHECK(max_gb>=min_gb),
            pricing_mode TEXT NOT NULL CHECK(pricing_mode IN ('fixed','per_gb')),
            price INTEGER NOT NULL CHECK(price>0),enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(representative_id,name COLLATE NOCASE))""")
        conn.execute("""INSERT INTO representative_plans
            (representative_id,name,protocol,inbound_id,volume_gb,months,min_gb,max_gb,pricing_mode,price)
            VALUES(1,'Legacy Rep Plan','vless',5,50,1,1,50,'per_gb',1000)""")
        conn.commit()
        ensure_schema(conn)
        conn.execute("""INSERT INTO representative_contract_plans
            (name,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts)
            VALUES('Unlimited Contract','per_account',1,0,1000,1,0)""")
        conn.execute("""INSERT INTO representative_plans
            (representative_id,name,protocol,inbound_id,volume_gb,months,min_gb,max_gb,pricing_mode,price)
            VALUES(1,'Unlimited Rep Plan','vless',5,0,1,1,0,'per_gb',1000)""")
        conn.commit()
        contract_rows = conn.execute(
            "SELECT name,max_accounts FROM representative_contract_plans ORDER BY id"
        ).fetchall()
        rep_rows = conn.execute(
            "SELECT name,max_gb FROM representative_plans ORDER BY id"
        ).fetchall()
        self.assertEqual(contract_rows, [("Legacy Contract", 10), ("Unlimited Contract", 0)])
        self.assertEqual(rep_rows, [("Legacy Rep Plan", 50), ("Unlimited Rep Plan", 0)])
        conn.close()

    def test_application_rejection_does_not_create_representative(self):
        from app.telegram_representatives import (
            submit_representative_application, review_representative_application,
        )
        application_id = submit_representative_application(
            self.path, 8124, "Applicant Two"
        )
        result = review_representative_application(
            self.path, application_id, False, "admin-1"
        )
        self.assertIsNone(result["credentials"])
        self.assertIsNone(representative_for_telegram(self.path, 8124))
        conn = sqlite3.connect(self.path)
        self.assertEqual(
            conn.execute(
                "SELECT status FROM representative_applications WHERE id=?",
                (application_id,),
            ).fetchone()[0],
            "rejected",
        )
        conn.close()

    def test_duplicate_pending_application_is_reused_and_second_review_rejected(self):
        from app.telegram_representatives import (
            submit_representative_application, review_representative_application,
        )
        first = submit_representative_application(self.path, 8125, "Applicant Three")
        second = submit_representative_application(self.path, 8125, "Applicant Three")
        self.assertEqual(first, second)
        review_representative_application(self.path, first, False, "admin-1")
        with self.assertRaises(ValueError):
            review_representative_application(self.path, first, True, "admin-1")


    def test_volume_contract_application_is_priced_by_gb_months_and_preserves_capacity(self):
        from app.telegram_representatives import (
            submit_representative_application, review_representative_application,
        )
        conn = sqlite3.connect(self.path)
        conn.execute("""INSERT INTO representative_contract_plans
            (name,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts,
             price_per_gb_month,min_gb,max_gb)
            VALUES('Volume 1000','volume',3,0,0,1,1,10000,500,2000)""")
        plan_id = conn.execute(
            "SELECT id FROM representative_contract_plans WHERE name='Volume 1000'"
        ).fetchone()[0]
        conn.commit()
        conn.close()
        application_id = submit_representative_application(
            self.path, 8126, "Volume Applicant", "", "", plan_id, 1000
        )
        result = review_representative_application(
            self.path, application_id, True, "admin-1"
        )
        self.assertEqual(result["credentials"]["contract"]["amount"], 30000000)
        conn = sqlite3.connect(self.path)
        contract = conn.execute(
            "SELECT quantity,amount,status FROM representative_contracts WHERE representative_id=?",
            (result["representative_id"],),
        ).fetchone()
        self.assertEqual(contract, (1000, 30000000, "active"))
        conn.close()

    def test_volume_application_rejects_quantity_above_plan_maximum(self):
        from app.telegram_representatives import submit_representative_application
        conn = sqlite3.connect(self.path)
        conn.execute("""INSERT INTO representative_contract_plans
            (name,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts,
             price_per_gb_month,min_gb,max_gb)
            VALUES('Volume Limited','volume',2,0,0,1,1,5000,100,500)""")
        plan_id = conn.execute(
            "SELECT id FROM representative_contract_plans WHERE name='Volume Limited'"
        ).fetchone()[0]
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            submit_representative_application(
                self.path, 8127, "Volume Applicant", "", "", plan_id, 501
            )


class TestTelegramBotIdentity(unittest.TestCase):
    def test_resolves_username_from_bot_api_instead_of_stale_env(self):
        from unittest.mock import patch, Mock
        from app.telegram_identity import resolve_bot_username

        response = Mock()
        response.json.return_value = {"ok": True, "result": {"username": "ActualBot_123"}}
        response.raise_for_status.return_value = None
        with patch("app.telegram_identity.httpx.get", return_value=response) as get:
            self.assertEqual(
                resolve_bot_username("OldBot", "123456:secret"),
                "ActualBot_123",
            )
        get.assert_called_once()
        self.assertIn("/bot123456:secret/getMe", get.call_args.args[0])

    def test_uses_configured_username_only_when_bot_api_is_unavailable(self):
        from unittest.mock import patch
        import httpx
        from app.telegram_identity import resolve_bot_username

        with patch("app.telegram_identity.httpx.get", side_effect=httpx.TimeoutException("timeout")):
            self.assertEqual(resolve_bot_username("@Configured_Bot", "123:secret"), "Configured_Bot")

    def test_rejects_invalid_username_when_api_and_config_are_unusable(self):
        from unittest.mock import patch
        import httpx
        from app.telegram_identity import resolve_bot_username

        with patch("app.telegram_identity.httpx.get", side_effect=httpx.ConnectError("offline")):
            self.assertEqual(resolve_bot_username("bad username", "123:secret"), "")



if __name__ == "__main__":
    unittest.main()
