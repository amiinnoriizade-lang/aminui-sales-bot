import asyncio
import json
import os
import tempfile
import unittest

from app.db import connect, init_db, attach_receipt, claim_order, finish_topup
from app.traffic_topups import create_topup_order, topup_price_per_gb
from app.service import topup_panel_account


class TestTrafficTopups(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        await init_db(self.path, [])

    async def asyncTearDown(self):
        os.unlink(self.path)

    async def seed_account(self, representative_id=None, volume=10):
        async with connect(self.path) as db:
            if representative_id is not None:
                await db.execute(
                    """INSERT INTO representatives
                    (id,username,password_hash,display_name,referral_code,price_rules_json)
                    VALUES(1,'rep','hash','Rep','rep-code',?)""",
                    (json.dumps({"topup_price_per_gb": 2500}),),
                )
            await db.execute(
                "INSERT INTO users(telegram_id,username,representative_id) VALUES(100,'buyer',?)",
                (representative_id,),
            )
            await db.execute(
                """INSERT INTO accounts
                (telegram_id,username,protocol,inbound_id,panel_identity,credential_enc,
                 email,volume_gb,expiry_ms,status,representative_id)
                VALUES(100,'buyer-vpn','vless',3,'client-uuid','enc',
                       'buyer-vpn@example.invalid',?,?, 'active',?)""",
                (volume, 1800000000000, representative_id),
            )
            if representative_id is None:
                await db.execute(
                    "INSERT INTO settings(key,value) VALUES('traffic_topup_price_per_gb','1500')"
                )
            await db.commit()

    async def test_manager_order_snapshots_arbitrary_quantity_and_price(self):
        await self.seed_account()
        order_id, quote = await create_topup_order(self.path, 100, 1, "7")
        async with connect(self.path) as db:
            row = await (await db.execute("SELECT * FROM orders WHERE id=?", (order_id,))).fetchone()
        self.assertEqual((quote["gigabytes"], quote["price_per_gb"], quote["amount"]), (7, 1500, 10500))
        self.assertEqual((row["order_type"], row["topup_gb"], row["price_per_gb"], row["months"]), ("topup", 7, 1500, 0))
        self.assertEqual(row["renewal_account_id"], 1)

    async def test_representative_uses_own_price_not_manager_price(self):
        await self.seed_account(representative_id=1)
        order_id, quote = await create_topup_order(self.path, 100, 1, 3)
        self.assertEqual(quote["amount"], 7500)
        self.assertEqual(quote["price_per_gb"], 2500)

    async def test_invalid_quantity_and_truly_unlimited_account_are_rejected(self):
        await self.seed_account()
        for value in ("0", "-2", "1.5", "abc"):
            with self.assertRaises(ValueError):
                await create_topup_order(self.path, 100, 1, value)
        async with connect(self.path) as db:
            await db.execute("UPDATE accounts SET volume_gb=0,expiry_ms=0 WHERE id=1")
            await db.commit()
        with self.assertRaisesRegex(ValueError, "فقط برای اکانت‌های حجمی"):
            await create_topup_order(self.path, 100, 1, 1)

    async def test_finalize_topup_increases_stored_quota_without_changing_expiry(self):
        await self.seed_account()
        order_id, _ = await create_topup_order(self.path, 100, 1, 4)
        self.assertTrue(await attach_receipt(self.path, order_id, 100, "receipt-id"))
        self.assertTrue(await claim_order(self.path, order_id))
        await finish_topup(self.path, order_id, 1, 4)
        async with connect(self.path) as db:
            account = await (await db.execute(
                "SELECT volume_gb,expiry_ms FROM accounts WHERE id=1"
            )).fetchone()
            order = await (await db.execute(
                "SELECT status,order_type FROM orders WHERE id=?", (order_id,)
            )).fetchone()
        self.assertEqual((account["volume_gb"], account["expiry_ms"]), (14, 1800000000000))
        self.assertEqual((order["status"], order["order_type"]), ("paid", "topup"))

    async def test_topup_order_is_allowed_before_existing_quota_is_exhausted(self):
        await self.seed_account()
        order_id, quote = await create_topup_order(self.path, 100, 1, 2)
        self.assertEqual(quote["gigabytes"], 2)
        self.assertEqual(quote["amount"], 3000)
        async with connect(self.path) as db:
            order = await (await db.execute(
                "SELECT order_type,topup_gb,renewal_account_id FROM orders WHERE id=?",
                (order_id,),
            )).fetchone()
        self.assertEqual(
            (order["order_type"], order["topup_gb"], order["renewal_account_id"]),
            ("topup", 2, 1),
        )

    async def test_missing_manager_price_is_rejected(self):
        await self.seed_account()
        async with connect(self.path) as db:
            await db.execute("DELETE FROM settings WHERE key='traffic_topup_price_per_gb'")
            await db.commit()
        with self.assertRaisesRegex(ValueError, "قیمت هر گیگ"):
            await topup_price_per_gb(self.path)

    async def test_account_owner_is_required(self):
        await self.seed_account()
        with self.assertRaisesRegex(ValueError, "متعلق به شما"):
            await create_topup_order(self.path, 999, 1, 2)


class TestTopupPanelMutation(unittest.IsolatedAsyncioTestCase):
    async def test_adds_quota_without_changing_expiry_usage_or_reset(self):
        client = {
            "id": "uuid-1", "enable": True, "expiryTime": 1900000000000,
            "totalGB": 10 * 1024**3, "up": 4 * 1024**3,
            "down": 6 * 1024**3, "reset": 2,
        }

        class FakePanel:
            updated = None

            async def get_inbound(self, inbound_id):
                return {"settings": {"clients": [client]}}

            async def update_client(self, inbound_id, identity, value):
                self.updated = (inbound_id, identity, dict(value))
                return {"success": True}

        panel = FakePanel()
        account = {
            "inbound_id": 3, "protocol": "vless",
            "panel_identity": "uuid-1", "volume_gb": 10, "expiry_ms": 1900000000000,
        }
        new_volume = await topup_panel_account(panel, account, 5)
        updated = panel.updated[2]
        self.assertEqual(new_volume, 15)
        self.assertEqual(updated["totalGB"], 15 * 1024**3)
        self.assertEqual(updated["expiryTime"], 1900000000000)
        self.assertEqual((updated["up"], updated["down"], updated["reset"]), (4 * 1024**3, 6 * 1024**3, 2))
        self.assertEqual(panel.updated[:2], (3, "uuid-1"))

    async def test_zero_quota_account_is_never_converted_to_metered(self):
        client = {"id": "uuid-1", "enable": True, "expiryTime": 1900000000000, "totalGB": 0, "up": 0, "down": 0, "reset": 0}
        class FakePanel:
            async def get_inbound(self, inbound_id):
                return {"settings": {"clients": [client]}}
            async def update_client(self, *args):
                raise AssertionError("zero-quota/unlimited account must never be modified")
        panel = FakePanel()
        account = {"inbound_id": 3, "protocol": "vless", "panel_identity": "uuid-1", "volume_gb": 0, "expiry_ms": 1900000000000}
        with self.assertRaisesRegex(Exception, "فقط برای اکانت‌های حجمی"):
            await topup_panel_account(panel, account, 5)

    async def test_unlimited_or_missing_client_is_not_modified(self):
        class FakePanel:
            async def get_inbound(self, inbound_id):
                return {"settings": {"clients": [{"id": "uuid-1", "totalGB": 0}]}}
            async def update_client(self, *args):
                raise AssertionError("must not write unlimited account")

        account = {"inbound_id": 3, "protocol": "vless", "panel_identity": "uuid-1", "volume_gb": 0, "expiry_ms": 0}
        with self.assertRaisesRegex(Exception, "فقط برای اکانت‌های حجمی"):
            await topup_panel_account(FakePanel(), account, 1)


if __name__ == "__main__":
    unittest.main()
