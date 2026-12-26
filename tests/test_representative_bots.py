import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet
from app.representative_bots import save_bot, remove_bot, load_bots, ensure_schema

class RepresentativeTelegramBotTests(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        self.key = Fernet.generate_key().decode()
        with sqlite3.connect(self.path) as conn:
            conn.execute("""CREATE TABLE representatives(
                id INTEGER PRIMARY KEY, username TEXT NOT NULL, password_hash TEXT NOT NULL,
                display_name TEXT NOT NULL, referral_code TEXT NOT NULL UNIQUE,
                active INTEGER NOT NULL DEFAULT 1)""")
            conn.executemany(
                "INSERT INTO representatives(id,username,password_hash,display_name,referral_code) VALUES(?,?,?,?,?)",
                [(1,"rep1","hash","نماینده یک","ref-one"),(2,"rep2","hash","نماینده دو","ref-two")],
            )
            ensure_schema(conn)

    def tearDown(self):
        os.unlink(self.path)

    def test_token_is_encrypted_and_bot_metadata_is_stored(self):
        fake = SimpleNamespace(id=123456, username="rep_shop")
        with patch("app.representative_bots.Bot.get_me", new=AsyncMock(return_value=fake)):
            result = save_bot(self.path, self.key, 1, "123456:example-token", 999999)
        self.assertEqual(result["username"], "rep_shop")
        with sqlite3.connect(self.path) as conn:
            row = conn.execute("SELECT bot_id,bot_username,token_enc FROM representative_telegram_bots").fetchone()
        self.assertEqual(row[:2], (123456, "rep_shop"))
        self.assertNotEqual(row[2], "123456:example-token")

    def test_same_bot_cannot_be_assigned_to_two_representatives(self):
        fake = SimpleNamespace(id=123456, username="rep_shop")
        with patch("app.representative_bots.Bot.get_me", new=AsyncMock(return_value=fake)):
            save_bot(self.path, self.key, 1, "123456:example-token", 999999)
            with self.assertRaisesRegex(ValueError, "قبلاً"):
                save_bot(self.path, self.key, 2, "123456:example-token", 999999)

    def test_main_admin_bot_token_is_rejected(self):
        fake = SimpleNamespace(id=999999, username="main_bot")
        with patch("app.representative_bots.Bot.get_me", new=AsyncMock(return_value=fake)):
            with self.assertRaisesRegex(ValueError, "اصلی"):
                save_bot(self.path, self.key, 1, "999999:main-token", 999999)

    def test_referral_link_uses_the_representative_bot_username(self):
        from app.representative_bots import referral_link
        self.assertEqual(
            referral_link("@rep_shop", "REF123"),
            "https://t.me/rep_shop?start=ref_REF123",
        )
        self.assertIsNone(referral_link("", "REF123"))

    def test_referral_uses_main_bot_until_representative_bot_is_registered(self):
        from app.representative_bots import referral_bot_username, referral_link
        selected = referral_bot_username("", "@main_sales_bot")
        self.assertEqual(selected, "main_sales_bot")
        self.assertEqual(referral_link(selected, "REF123"), "https://t.me/main_sales_bot?start=ref_REF123")

    def test_referral_switches_to_representative_bot_after_registration(self):
        from app.representative_bots import referral_bot_username, referral_link
        selected = referral_bot_username("@rep_shop", "@main_sales_bot")
        self.assertEqual(selected, "rep_shop")
        self.assertEqual(referral_link(selected, "REF123"), "https://t.me/rep_shop?start=ref_REF123")

    def test_referral_link_prefers_registered_dedicated_bot_even_from_main_menu(self):
        import asyncio
        from app.representative_bots import representative_referral_link
        dedicated = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="dedicated_shop_bot")))
        main = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="main_sales_bot")))
        link = asyncio.run(representative_referral_link({7: dedicated}, 7, main, "REP-CODE-9"))
        self.assertEqual(link, "https://t.me/dedicated_shop_bot?start=ref_REP-CODE-9")
        fallback = asyncio.run(representative_referral_link({}, 7, main, "REP-CODE-9"))
        self.assertEqual(fallback, "https://t.me/main_sales_bot?start=ref_REP-CODE-9")

    def test_unlink_removes_only_bot_connection(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("INSERT INTO representative_telegram_bots(representative_id,bot_id,bot_username,token_enc) VALUES(1,123,'rep','encrypted')")
        remove_bot(self.path, 1)
        with sqlite3.connect(self.path) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM representative_telegram_bots WHERE representative_id=1").fetchone())
            self.assertIsNotNone(conn.execute("SELECT 1 FROM representatives WHERE id=1").fetchone())

if __name__ == "__main__":
    unittest.main()
