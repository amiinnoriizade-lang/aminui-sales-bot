import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("APP_ENCRYPTION_KEY", "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")

from app.payment_gateways import (
    encrypt_secret, decrypt_secret, ensure_payment_tables,
    save_provider_config, get_provider_config,
    create_gateway_payment, verify_gateway_payment,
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
    def post(self, url, json):
        self.calls.append((url, json))
        return self.response


class TestPaymentGateways(unittest.TestCase):
    def test_secret_is_encrypted_and_round_trips(self):
        secret = "merchant-secret-example"
        encrypted = encrypt_secret(secret)
        self.assertNotEqual(encrypted, secret)
        self.assertEqual(decrypt_secret(encrypted), secret)

    def test_provider_config_is_stored_encrypted(self):
        handle = tempfile.NamedTemporaryFile(delete=False)
        handle.close()
        try:
            with sqlite3.connect(handle.name) as conn:
                conn.row_factory = sqlite3.Row
                ensure_payment_tables(conn)
                save_provider_config(conn, "zibal", "zibal-test-key", True, True)
                conn.commit()
                raw = conn.execute("SELECT secret_enc FROM gateway_payment_configs").fetchone()[0]
                self.assertNotIn("zibal-test-key", raw)
                cfg = get_provider_config(conn, "zibal")
                self.assertEqual(cfg, {"secret": "zibal-test-key", "enabled": True, "sandbox": True})
        finally:
            os.unlink(handle.name)

    def test_zarinpal_request_converts_toman_to_rial(self):
        fake = FakeClient(FakeResponse({"data": {"code": 100, "authority": "A-test"}}))
        with patch("app.payment_gateways.httpx.Client", return_value=fake):
            authority, url = create_gateway_payment(
                "zarinpal", "merchant", True, 12000,
                "https://shop.example/payments/callback/zarinpal", 12, "order 12"
            )
        self.assertEqual(authority, "A-test")
        self.assertEqual(url, "https://sandbox.zarinpal.com/pg/StartPay/A-test")
        self.assertEqual(fake.calls[0][1]["amount"], 120000)

    def test_zibal_request_and_verify_require_success_codes_and_amount(self):
        request_client = FakeClient(FakeResponse({"result": 100, "trackId": 123456}))
        with patch("app.payment_gateways.httpx.Client", return_value=request_client):
            track, url = create_gateway_payment(
                "zibal", "merchant", False, 5000,
                "https://shop.example/payments/callback/zibal", 7, "order 7"
            )
        self.assertEqual(track, "123456")
        self.assertEqual(url, "https://gateway.zibal.ir/start/123456")
        self.assertEqual(request_client.calls[0][1]["amount"], 50000)

        verify_client = FakeClient(FakeResponse({"result": 100, "amount": 50000, "refNumber": "ref-7"}))
        with patch("app.payment_gateways.httpx.Client", return_value=verify_client):
            self.assertEqual(verify_gateway_payment("zibal", "merchant", False, 50000, "123456"), (True, "ref-7"))

        mismatch = FakeClient(FakeResponse({"result": 100, "amount": 49999, "refNumber": "ref-7"}))
        with patch("app.payment_gateways.httpx.Client", return_value=mismatch):
            self.assertEqual(verify_gateway_payment("zibal", "merchant", False, 50000, "123456"), (False, "verification_failed"))

    def test_zarinpal_verify_accepts_only_first_success(self):
        fake = FakeClient(FakeResponse({"data": {"code": 100, "ref_id": 987654}}))
        with patch("app.payment_gateways.httpx.Client", return_value=fake):
            self.assertEqual(verify_gateway_payment("zarinpal", "merchant", True, 99000, "A-test"), (True, "987654"))


if __name__ == "__main__":
    unittest.main()
