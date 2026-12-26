import asyncio
import os
import sqlite3
import tempfile
import unittest

from app.account_linking import import_existing_panel_account


class FakePanel:
    async def get_inbound(self, inbound_id):
        return {
            "id": inbound_id,
            "protocol": "vless",
            "settings": {
                "clients": [{
                    "email": "old-customer",
                    "id": "uuid-123",
                    "enable": True,
                    "totalGB": 5 * 1024 ** 3,
                    "expiryTime": 1900000000000,
                    "tgId": 0,
                }]
            },
        }


class FakeSecretBox:
    def enc(self, value):
        return "encrypted:" + value


class TestImportExistingPanelAccount(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        with sqlite3.connect(self.path) as conn:
            conn.executescript("""
                CREATE TABLE users(telegram_id INTEGER PRIMARY KEY, representative_id INTEGER);
                CREATE TABLE accounts(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_id INTEGER NOT NULL, username TEXT NOT NULL UNIQUE,
                    protocol TEXT NOT NULL, inbound_id INTEGER NOT NULL,
                    panel_identity TEXT NOT NULL, credential_enc TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE, volume_gb INTEGER NOT NULL,
                    expiry_ms INTEGER NOT NULL, status TEXT NOT NULL,
                    order_id INTEGER, transport TEXT NOT NULL,
                    representative_id INTEGER, panel_id INTEGER
                );
                CREATE TABLE orders(id INTEGER PRIMARY KEY, renewal_account_id INTEGER, status TEXT);
            """)
            conn.executemany(
                "INSERT INTO users(telegram_id,representative_id) VALUES(?,?)",
                [(501, None), (701, 7), (801, 8)],
            )

    def tearDown(self):
        os.unlink(self.path)

    def test_imports_exact_existing_client_and_preserves_panel_identity(self):
        message = asyncio.run(import_existing_panel_account(
            self.path, FakePanel(), FakeSecretBox(), 9, "old-customer", 501,
            panel_id=3,
        ))
        self.assertIn("با موفقیت", message)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT telegram_id,username,protocol,inbound_id,panel_identity,credential_enc,"
                "email,volume_gb,expiry_ms,status,panel_id FROM accounts"
            ).fetchone()
        self.assertEqual(row, (
            501, "old-customer", "vless", 9, "uuid-123", "encrypted:uuid-123",
            "old-customer", 5, 1900000000000, "active", 3,
        ))

    def test_representative_import_is_tenant_scoped(self):
        with self.assertRaisesRegex(ValueError, "متعلق به نمایندگی"):
            asyncio.run(import_existing_panel_account(
                self.path, FakePanel(), FakeSecretBox(), 9, "old-customer", 801,
                representative_id=7,
            ))
        message = asyncio.run(import_existing_panel_account(
            self.path, FakePanel(), FakeSecretBox(), 9, "old-customer", 701,
            representative_id=7,
        ))
        self.assertIn("با موفقیت", message)

    def test_panel_telegram_id_mismatch_is_rejected(self):
        class OwnedPanel(FakePanel):
            async def get_inbound(self, inbound_id):
                result = await super().get_inbound(inbound_id)
                result["settings"]["clients"][0]["tgId"] = 999
                return result
        with self.assertRaisesRegex(ValueError, "Telegram ID دیگری"):
            asyncio.run(import_existing_panel_account(
                self.path, OwnedPanel(), FakeSecretBox(), 9, "old-customer", 501
            ))

    def test_duplicate_import_is_rejected(self):
        async def run():
            await import_existing_panel_account(
                self.path, FakePanel(), FakeSecretBox(), 9, "old-customer", 501
            )
            with self.assertRaisesRegex(ValueError, "قبلاً به دیتابیس"):
                await import_existing_panel_account(
                    self.path, FakePanel(), FakeSecretBox(), 9, "old-customer", 501
                )
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
