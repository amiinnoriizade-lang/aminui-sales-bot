import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("APP_ENCRYPTION_KEY", "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")

from app.tenant_gateways import (
    ensure_tenant_gateway_tables, save_tenant_gateway_config,
    get_tenant_gateway_config, list_tenant_gateway_configs,
    create_tenant_gateway_payment, verify_tenant_gateway_payment,
    create_tenant_checkout_link,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
    def raise_for_status(self):
        return None
    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


class TenantGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(delete=False)
        self.tmp.close()
        self.conn = sqlite3.connect(self.tmp.name)
        self.conn.row_factory = sqlite3.Row
        ensure_tenant_gateway_tables(self.conn)

    def tearDown(self):
        self.conn.close()
        os.unlink(self.tmp.name)

    def test_credentials_are_encrypted_and_scoped_by_owner(self):
        save_tenant_gateway_config(self.conn, "manager", 0, "idpay", "manager-key", True, False)
        save_tenant_gateway_config(self.conn, "representative", 17, "idpay", "rep-key", True, True)
        self.conn.commit()
        raw = self.conn.execute("SELECT secret_enc FROM tenant_gateway_configs ORDER BY owner_type").fetchall()
        self.assertNotIn("manager-key", raw[0]["secret_enc"])
        self.assertNotIn("rep-key", raw[1]["secret_enc"])
        self.assertEqual(get_tenant_gateway_config(self.conn, "manager", 0, "idpay")["secret"], "manager-key")
        self.assertEqual(get_tenant_gateway_config(self.conn, "representative", 17, "idpay")["secret"], "rep-key")
        self.assertIsNone(get_tenant_gateway_config(self.conn, "representative", 18, "idpay"))
        rows = list_tenant_gateway_configs(self.conn, "representative", 17)
        self.assertEqual(rows, [{"provider": "idpay", "enabled": 1, "sandbox": 1, "updated_at": rows[0]["updated_at"]}])
        self.assertNotIn("secret", rows[0])

    def test_checkout_link_is_bound_to_actual_order_owner(self):
        with sqlite3.connect(self.tmp.name) as conn:
            conn.execute("""CREATE TABLE orders(
                id INTEGER PRIMARY KEY, amount INTEGER, status TEXT, representative_id INTEGER
            )""")
            conn.execute("INSERT INTO orders VALUES(1,12000,'awaiting_receipt',NULL)")
            conn.execute("INSERT INTO orders VALUES(2,15000,'awaiting_receipt',17)")
            save_tenant_gateway_config(conn, "manager", 0, "idpay", "manager-key", True, False)
            save_tenant_gateway_config(conn, "representative", 17, "idpay", "rep-key", True, False)
            conn.commit()
        old_base = os.environ.get("WEB_PUBLIC_URL")
        os.environ["WEB_PUBLIC_URL"] = "https://shop.example"
        try:
            manager_link = create_tenant_checkout_link(self.tmp.name, 1, "idpay", "manager", 0)
            self.assertTrue(manager_link.startswith("https://shop.example/tenant-checkout/"))
            with self.assertRaises(ValueError):
                create_tenant_checkout_link(self.tmp.name, 1, "idpay", "manager", 0)
            with self.assertRaises(ValueError):
                create_tenant_checkout_link(self.tmp.name, 2, "idpay", "manager", 0)
            rep_link = create_tenant_checkout_link(self.tmp.name, 2, "idpay", "representative", 17)
            self.assertTrue(rep_link.startswith("https://shop.example/tenant-checkout/"))
            with sqlite3.connect(self.tmp.name) as conn:
                rows = conn.execute("SELECT order_id,owner_type,owner_id FROM tenant_gateway_payments ORDER BY order_id").fetchall()
            self.assertEqual(rows, [(1, "manager", 0), (2, "representative", 17)])
        finally:
            if old_base is None:
                os.environ.pop("WEB_PUBLIC_URL", None)
            else:
                os.environ["WEB_PUBLIC_URL"] = old_base

    def test_invalid_owner_and_provider_are_rejected(self):
        with self.assertRaises(ValueError):
            save_tenant_gateway_config(self.conn, "manager", 5, "idpay", "key", True)
        with self.assertRaises(ValueError):
            save_tenant_gateway_config(self.conn, "representative", 0, "idpay", "key", True)
        with self.assertRaises(ValueError):
            save_tenant_gateway_config(self.conn, "manager", 0, "paystar", "key", True)

    def test_idpay_create_uses_rial_and_sandbox_header(self):
        fake = FakeClient(FakeResponse({"id": "id-1", "link": "https://idpay.ir/p/ws-sandbox/id-1"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            token, url, metadata = create_tenant_gateway_payment(
                "idpay", "key", True, 12000, "https://shop.example/cb", 42, "order"
            )
        self.assertEqual(token, "id-1")
        self.assertEqual(url, "https://idpay.ir/p/ws-sandbox/id-1")
        self.assertEqual(metadata["order_id"], "42")
        call = fake.calls[0][1]
        self.assertEqual(call["json"]["amount"], 120000)
        self.assertEqual(call["headers"]["X-SANDBOX"], "1")

    def test_payping_create_uses_owner_api_key_and_amount(self):
        fake = FakeClient(FakeResponse({"paymentCode": "pc-1", "url": "https://api.payping.ir/v3/pay/start/pc-1"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            token, url, _ = create_tenant_gateway_payment(
                "payping", "rep-key", False, 12000, "https://shop.example/cb", 43, customer={"payer_identity":"09120000000","payer_name":"Test Buyer"}
            )
        self.assertEqual(token, "pc-1")
        self.assertIn("rep-key", fake.calls[0][1]["headers"]["Authorization"])
        self.assertEqual(fake.calls[0][1]["json"]["amount"], 12000)
        self.assertEqual(fake.calls[0][1]["json"]["payerIdentity"], "09120000000")

    def test_nextpay_create_uses_toman_currency(self):
        fake = FakeClient(FakeResponse({"code": 0, "trans_id": "tx-1"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            token, url, _ = create_tenant_gateway_payment(
                "nextpay", "api-key", False, 9000, "https://shop.example/cb", 44
            )
        self.assertEqual(token, "tx-1")
        self.assertEqual(url, "https://nextpay.org/nx/gateway/payment/tx-1")
        self.assertEqual(fake.calls[0][1]["data"]["currency"], "IRT")
        self.assertEqual(fake.calls[0][1]["data"]["amount"], 9000)

    def test_nextpay_verify_requires_success_amount_and_order_reference(self):
        fake = FakeClient(FakeResponse({"code": 0, "amount": 9000, "order_id": "44", "Shaparak_Ref_Id": "ref-44"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            self.assertEqual(
                verify_tenant_gateway_payment("nextpay", "key", False, 9000, "tx-1",
                    {"trans_id": "tx-1", "order_id": "44"}, 44),
                (True, "ref-44")
            )
        wrong = FakeClient(FakeResponse({"code": 0, "amount": 8999, "order_id": "44"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=wrong):
            self.assertEqual(
                verify_tenant_gateway_payment("nextpay", "key", False, 9000, "tx-1",
                    {"trans_id": "tx-1", "order_id": "44"}, 44),
                (False, "verification_failed")
            )

    def test_vandar_create_returns_server_token_and_ipg_url(self):
        fake = FakeClient(FakeResponse({"status": 1, "token": "v-1"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            token, url, _ = create_tenant_gateway_payment(
                "vandar", "api-key", False, 9000, "https://shop.example/cb", 45
            )
        self.assertEqual(token, "v-1")
        self.assertEqual(url, "https://ipg.vandar.io/v3/v-1")
        self.assertEqual(fake.calls[0][1]["json"]["amount"], 90000)

    def test_vandar_verify_requires_exact_rial_amount_and_factor(self):
        fake = FakeClient(FakeResponse({"status": 1, "amount": "95000", "realAmount": 90000, "factorNumber": "45", "transId": 555}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            self.assertEqual(
                verify_tenant_gateway_payment("vandar", "key", False, 9000, "v-1",
                    {"token": "v-1", "payment_status": "OK"}, 45),
                (True, "555")
            )
        wrong = FakeClient(FakeResponse({"status": 1, "amount": "95000", "realAmount": 89999, "factorNumber": "45", "transId": 555}))
        with patch("app.tenant_gateways.httpx.Client", return_value=wrong):
            self.assertEqual(
                verify_tenant_gateway_payment("vandar", "key", False, 9000, "v-1",
                    {"token": "v-1", "payment_status": "OK"}, 45),
                (False, "verification_failed")
            )

    def test_payping_verification_uses_nested_callback_data_and_matches_order(self):
        fake = FakeClient(FakeResponse({"amount": 12000, "clientRefId": "43", "paymentRefId": 1234}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            self.assertEqual(
                verify_tenant_gateway_payment("payping", "key", False, 12000, "pc",
                    {"status": "1", "data": '{"paymentRefId":1234,"paymentCode":"pc","clientRefId":"43"}'}, 43),
                (True, "1234")
            )
        self.assertEqual(fake.calls[0][1]["headers"]["Authorization"], "Bearer key")

    def test_callback_order_mismatch_is_rejected_before_verify(self):
        fake = FakeClient(FakeResponse({"status": 100, "amount": "120000", "track_id": "ref"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            ok, reason = verify_tenant_gateway_payment(
                "idpay", "key", True, 12000, "id-1",
                {"id": "id-1", "order_id": "999"}, 42
            )
        self.assertFalse(ok)
        self.assertEqual(reason, "order_mismatch")
        self.assertEqual(fake.calls, [])

    def test_idpay_unsuccessful_callback_does_not_call_verify(self):
        fake = FakeClient(FakeResponse({"status": 100, "amount": "120000", "order_id": "42", "track_id": "track"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=fake):
            self.assertEqual(
                verify_tenant_gateway_payment("idpay", "key", False, 12000, "id-1",
                    {"id": "id-1", "status": "2"}, 42),
                (False, "payment_not_successful")
            )
        self.assertEqual(fake.calls, [])

    def test_idpay_verification_requires_success_and_exact_rial_amount(self):
        good = FakeClient(FakeResponse({"status": 100, "amount": "120000", "order_id": "42", "track_id": "track-1"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=good):
            self.assertEqual(
                verify_tenant_gateway_payment("idpay", "key", False, 12000, "id-1", {"id": "id-1"}, 42),
                (True, "track-1")
            )
        wrong = FakeClient(FakeResponse({"status": 100, "amount": "119999", "order_id": "42", "track_id": "track-1"}))
        with patch("app.tenant_gateways.httpx.Client", return_value=wrong):
            self.assertEqual(
                verify_tenant_gateway_payment("idpay", "key", False, 12000, "id-1", {"id": "id-1"}, 42),
                (False, "verification_failed")
            )


if __name__ == "__main__":
    unittest.main()
