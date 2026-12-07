import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("APP_ENCRYPTION_KEY", "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")

from app.payment_hub import (
    ensure_hub_tables,save_hosted_method,get_hosted_method,
    save_wallet_method,list_wallet_methods,wallet_quote,
    verify_coino_signature,create_coino_payment,fetch_coino_payment,
    create_custom_rest_payment,verify_custom_rest_payment,
)


class FakeResponse:
    def __init__(self,payload):
        self.payload=payload
    def raise_for_status(self): return None
    def json(self): return self.payload


class FakeClient:
    def __init__(self,response):
        self.response=response
        self.calls=[]
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def post(self,url,headers=None,json=None):
        self.calls.append(("POST",url,headers,json))
        return self.response
    def get(self,url,headers=None):
        self.calls.append(("GET",url,headers,None))
        return self.response


class TestPaymentHub(unittest.TestCase):
    def setUp(self):
        handle=tempfile.NamedTemporaryFile(delete=False)
        self.path=handle.name; handle.close()
        self.conn=sqlite3.connect(self.path)
        self.conn.row_factory=sqlite3.Row
        ensure_hub_tables(self.conn)

    def tearDown(self):
        self.conn.close()
        os.unlink(self.path)

    def test_hosted_credentials_are_encrypted_at_rest(self):
        config={"api_key":"secret-api-key","webhook_secret":"secret-signature",
                "currency":"USD","toman_per_unit":"90000"}
        save_hosted_method(self.conn,"coino_live","coino_live","Coino Live",config,True)
        raw=self.conn.execute("SELECT config_enc FROM payment_methods WHERE method_key='coino_live'").fetchone()[0]
        self.assertNotIn("secret-api-key",raw)
        self.assertNotIn("secret-signature",raw)
        self.assertEqual(get_hosted_method(self.conn,"coino_live")["config"],config)

    def test_wallet_method_and_quote_support_multiple_assets(self):
        save_wallet_method(self.conn,"usdt_trc20","USDT","TRC20","TWalletAddress",
            "90000",6,20,"Use TRC20 only",True,"USDT-CONTRACT")
        methods=list_wallet_methods(self.conn,enabled_only=True)
        self.assertEqual(methods[0]["network"],"TRC20")
        self.assertEqual(wallet_quote(180000,"90000",6),"2.000000")
        self.assertEqual(wallet_quote(100000,"3000000000",8),"0.00003334")

    def test_coino_signature_is_timestamped_and_constant_time_checked(self):
        import hashlib,hmac
        timestamp="1761696953"
        secret="webhook-secret"
        body=b'{"id":"payment-1"}'
        signature=hmac.new(secret.encode(),timestamp.encode()+b"."+body,hashlib.sha256).hexdigest()
        header=f"t={timestamp},v1={signature}"
        self.assertTrue(verify_coino_signature(body,header,secret,now=int(timestamp)))
        self.assertFalse(verify_coino_signature(body,header,secret,now=int(timestamp)+301))
        self.assertFalse(verify_coino_signature(body,header,"wrong-secret",now=int(timestamp)))

    def test_coino_payment_creation_uses_idempotency_and_secure_checkout(self):
        fake=FakeClient(FakeResponse({"data":{"id":"pay-1","checkout_url":"https://coino.live/pay/pay-1"}}))
        with patch("app.payment_hub._http_client",return_value=fake):
            data=create_coino_payment("api-key","2.50","USD",17,"idem-17",
                "https://shop.example/success","https://shop.example/cancel",
                "https://shop.example/webhook","usdt-tron")
        self.assertEqual(data["id"],"pay-1")
        self.assertEqual(fake.calls[0][3]["asset"],"usdt-tron")
        self.assertEqual(fake.calls[0][2]["Idempotency-Key"],"idem-17")

    def test_coino_fetch_reads_server_side_payment(self):
        fake=FakeClient(FakeResponse({"data":{"id":"pay-1","status":"paid","order_id":"17"}}))
        with patch("app.payment_hub._http_client",return_value=fake):
            data=fetch_coino_payment("api-key","pay-1")
        self.assertEqual(data["status"],"paid")
        self.assertIn("/payments/pay-1",fake.calls[0][1])

    def test_custom_gateway_requires_exact_paid_order_amount_and_currency(self):
        config={"api_key":"secret","create_url":"https://gateway.example/create",
                "verify_url":"https://gateway.example/payments/{payment_id}"}
        created=FakeClient(FakeResponse({"data":{"id":"g-1","checkout_url":"https://gateway.example/checkout/g-1"}}))
        with patch("app.payment_hub._validate_public_https",side_effect=lambda u:u), patch("app.payment_hub._http_client",return_value=created):
            data=create_custom_rest_payment(config,"5.00","USD",17,"idem",
                "https://shop.example/callback","https://shop.example/success","https://shop.example/cancel")
        self.assertEqual(data["id"],"g-1")
        paid=FakeClient(FakeResponse({"data":{"status":"paid","order_id":"17","amount":"5.00","currency":"USD","reference":"tx-1"}}))
        with patch("app.payment_hub._validate_public_https",side_effect=lambda u:u), patch("app.payment_hub._http_client",return_value=paid):
            ok,_=verify_custom_rest_payment(config,config["verify_url"],"g-1",17,"5.00","USD")
        self.assertTrue(ok)
        mismatch=FakeClient(FakeResponse({"data":{"status":"paid","order_id":"17","amount":"4.99","currency":"USD"}}))
        with patch("app.payment_hub._validate_public_https",side_effect=lambda u:u), patch("app.payment_hub._http_client",return_value=mismatch):
            ok,_=verify_custom_rest_payment(config,config["verify_url"],"g-1",17,"5.00","USD")
        self.assertFalse(ok)


if __name__=="__main__":
    unittest.main()
