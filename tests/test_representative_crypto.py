import sqlite3
import unittest
from unittest.mock import patch

from app.representative_crypto import (
    ensure_schema, save_method, list_methods, quote_crypto,
    verify_bitcoin, verify_usdt_trc20, USDT_TRC20_CONTRACT,
)


class FakeResponse:
    def __init__(self, payload=None, text=""):
        self.payload = payload
        self.text = text
    def raise_for_status(self):
        return None
    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, gets, posts=None):
        self.gets = list(gets)
        self.posts = list(posts or [])
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def get(self, *args, **kwargs):
        return self.gets.pop(0)
    def post(self, *args, **kwargs):
        return self.posts.pop(0)


class TestRepresentativeCrypto(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        ensure_schema(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_only_supported_networks_can_be_saved_and_latest_method_is_active(self):
        first = save_method(self.conn, 7, "USDT wallet", "USDT", "TRC20",
            USDT_TRC20_CONTRACT, "90000", 6, 20)
        second = save_method(self.conn, 7, "BTC wallet", "BTC", "BITCOIN",
            "1BoatSLRHtKNngkdXEeobR76b53LETtpyT", "3000000000", 8, 2)
        rows = list_methods(self.conn, 7)
        self.assertEqual(len(rows), 2)
        self.assertEqual([x["active"] for x in rows], [1, 1])
        self.assertEqual(rows[0]["id"], second)
        with self.assertRaisesRegex(ValueError, "فقط Bitcoin"):
            save_method(self.conn, 7, "ETH", "ETH", "ERC20",
                "0xabc", "1000", 18, 12)

    def test_quote_rounds_up_to_network_precision(self):
        self.assertEqual(quote_crypto(100000, "90000", 6), "1.111112")
        self.assertEqual(quote_crypto(100000, "3000000000", 8), "0.00003334")

    def test_bitcoin_verification_checks_destination_amount_and_confirmations(self):
        tx = {"status": {"confirmed": True, "block_height": 100},
              "vout": [{"scriptpubkey_address": "bc1qmerchant", "value": 150000},
                       {"scriptpubkey_address": "bc1qother", "value": 900000}]}
        fake = FakeClient([FakeResponse(tx), FakeResponse(text="105")])
        with patch("app.representative_crypto._client", return_value=fake):
            result = verify_bitcoin("a" * 64, "bc1qmerchant", "0.001", 5)
        self.assertTrue(result["valid"])
        self.assertEqual(result["confirmations"], 6)
        self.assertEqual(result["amount"], "0.0015")

    def test_bitcoin_does_not_accept_unconfirmed_or_wrong_amount(self):
        tx = {"status": {"confirmed": False}, "vout": []}
        fake = FakeClient([FakeResponse(tx), FakeResponse(text="100")])
        with patch("app.representative_crypto._client", return_value=fake):
            result = verify_bitcoin("b" * 64, "bc1qmerchant", "0.001", 1)
        self.assertFalse(result["valid"])
        self.assertEqual(result["reason"], "unconfirmed")

    def test_trc20_verification_checks_contract_recipient_amount_and_solidified_depth(self):
        events = {"data": [{
            "event_name": "Transfer",
            "contract_address": "41ea51342dabbb928ae1e576bd39eff8aaf070a8c6",
            "result": {"to": "41" + "a" * 40, "value": "2500000"},
        }]}
        info = {"blockNumber": 100, "receipt": {"result": "SUCCESS"}}
        tip = {"block_header": {"raw_data": {"number": 125}}}
        fake = FakeClient([FakeResponse(events), FakeResponse(tip)],
                          [FakeResponse(info)])
        with patch("app.representative_crypto._client", return_value=fake):
            result = verify_usdt_trc20("c" * 64, "41" + "a" * 40, "2", 20)
        self.assertTrue(result["valid"])
        self.assertEqual(result["confirmations"], 26)
        self.assertEqual(result["amount"], "2.5")

    def test_trc20_wrong_contract_or_recipient_is_not_accepted(self):
        events = {"data": [{
            "event_name": "Transfer",
            "contract_address": "TWrongContract",
            "result": {"to": "41" + "a" * 40, "value": "5000000"},
        }]}
        info = {"blockNumber": 100, "receipt": {"result": "SUCCESS"}}
        tip = {"block_header": {"raw_data": {"number": 125}}}
        fake = FakeClient([FakeResponse(events), FakeResponse(tip)],
                          [FakeResponse(info)])
        with patch("app.representative_crypto._client", return_value=fake):
            result = verify_usdt_trc20("d" * 64, "41" + "a" * 40, "2", 20)
        self.assertFalse(result["valid"])
        self.assertEqual(result["reason"], "amount_mismatch")


if __name__ == "__main__":
    unittest.main()
