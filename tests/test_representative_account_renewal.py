import asyncio
import os
import tempfile
import unittest

from app.db import connect, init_db, get_order, add_representative_renewal_order


class TestRepresentativeAccountRenewal(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        await init_db(self.path, [])
        async with connect(self.path) as db:
            cur = await db.execute("""
                INSERT INTO representatives(username,password_hash,display_name,referral_code)
                VALUES('renew-rep','hash','Renew Rep','renew-ref')
            """)
            self.rep_id = int(cur.lastrowid)
            await db.execute(
                "INSERT INTO users(telegram_id,username,representative_id) VALUES(7001,'renew-customer',?)",
                (self.rep_id,),
            )
            await db.execute("""
                INSERT INTO accounts
                (telegram_id,username,protocol,inbound_id,panel_identity,credential_enc,email,
                 volume_gb,expiry_ms,status,representative_id)
                VALUES(7001,'old-client','vless',12,'uuid-old','enc','old-client',5,1900000000000,'active',?)
            """, (self.rep_id,))
            await db.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,months,pricing_mode,price)
                VALUES(?, 'Renew 5GB', 'vless', 12, 5, 2, 'fixed', 250000)
            """, (self.rep_id,))
            self.plan_id = int((await (await db.execute(
                "SELECT id FROM representative_plans WHERE representative_id=?",
                (self.rep_id,),
            )).fetchone())["id"])
            await db.commit()

    async def asyncTearDown(self):
        os.unlink(self.path)

    async def test_renewal_order_targets_same_existing_account(self):
        async with connect(self.path) as db:
            account_id = int((await (await db.execute(
                "SELECT id FROM accounts WHERE username='old-client'"
            )).fetchone())["id"])
        order_id, plan = await add_representative_renewal_order(
            self.path, 7001, account_id, self.plan_id
        )
        order = await get_order(self.path, order_id)
        self.assertEqual(order["renewal_account_id"], account_id)
        self.assertEqual(order["telegram_id"], 7001)
        self.assertEqual(order["representative_id"], self.rep_id)
        self.assertEqual(order["username"], "old-client")
        self.assertEqual(plan["price"], 250000)

    async def test_other_representative_cannot_renew_customer_account(self):
        with self.assertRaisesRegex(ValueError, "حساب یا پلن"):
            await add_representative_renewal_order(
                self.path, 7001, 99999, self.plan_id
            )


if __name__ == "__main__":
    unittest.main()
