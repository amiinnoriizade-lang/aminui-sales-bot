import os
import tempfile
import unittest

from app.db import connect, init_db
from app.renewals import (
    claim_renewal_reminder,
    complete_renewal_reminder,
    due_renewal_reminders,
    run_renewal_reminder_cycle,
)

DAY = 24 * 60 * 60 * 1000


class TestRenewalReminders(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        await init_db(self.path, [])
        self.now = 1_800_000_000_000

    async def asyncTearDown(self):
        os.unlink(self.path)

    async def add_account(self, account_id, expiry_ms, order_id=99, status="active"):
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO accounts
                (id,telegram_id,username,protocol,inbound_id,panel_identity,
                 credential_enc,email,volume_gb,expiry_ms,status,order_id)
                VALUES(?,?,?,'vless',1,'identity','encrypted',?,10,?,?,?)
            """, (
                account_id, 1000 + account_id, f"customer{account_id}",
                f"customer{account_id}@example.invalid", expiry_ms, status, order_id,
            ))
            await db.commit()

    async def test_nearest_threshold_is_sent_once_with_quick_renew_account_id(self):
        await self.add_account(1, self.now + 2 * DAY)
        messages = []

        async def sender(uid, message, account_id):
            messages.append((uid, message, account_id))

        first = await run_renewal_reminder_cycle(
            self.path, sender, now_ms=self.now, days=(3, 1)
        )
        second = await run_renewal_reminder_cycle(
            self.path, sender, now_ms=self.now, days=(3, 1)
        )
        self.assertEqual(first["sent"], 1)
        self.assertEqual(second["sent"], 0)
        self.assertEqual(second["skipped"], 1)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0][0], 1001)
        self.assertEqual(messages[0][2], 1)
        self.assertIn("before_3d", (
            await due_renewal_reminders(self.path, self.now, (3, 1))
        )[0]["reminder_key"])

    async def test_renewed_expiry_creates_a_new_reminder_cycle(self):
        old_expiry = self.now + 2 * DAY
        await self.add_account(2, old_expiry)
        async with connect(self.path) as db:
            await db.execute(
                "UPDATE accounts SET expiry_ms=? WHERE id=?",
                (self.now + 2 * DAY, 2),
            )
            await db.commit()
        calls = []

        async def sender(uid, message, account_id):
            calls.append(account_id)

        await run_renewal_reminder_cycle(self.path, sender, self.now, (3, 1))
        async with connect(self.path) as db:
            await db.execute(
                "UPDATE accounts SET expiry_ms=? WHERE id=?",
                (self.now + 10 * DAY, 2),
            )
            await db.commit()
        result = await run_renewal_reminder_cycle(
            self.path, sender, self.now + 8 * DAY, (3, 1)
        )
        self.assertEqual(result["sent"], 1)
        self.assertEqual(calls, [2, 2])

    async def test_trials_and_accounts_with_pending_renewal_are_skipped(self):
        await self.add_account(3, self.now + DAY, order_id=None)
        await self.add_account(4, self.now + DAY)
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO orders
                (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,
                 amount,status,renewal_account_id)
                VALUES(1004,'renew','customer4','vless',1,10,1,1000,'review',4)
            """)
            await db.commit()
        due = await due_renewal_reminders(self.path, self.now, (3, 1))
        self.assertEqual(due, [])

    async def test_expired_notice_is_limited_to_seven_days(self):
        await self.add_account(5, self.now - DAY)
        await self.add_account(6, self.now - 9 * DAY)
        due = await due_renewal_reminders(self.path, self.now, (3, 1))
        self.assertEqual(len(due), 1)
        self.assertTrue(due[0]["reminder_key"].startswith("expired:"))

    async def test_failed_delivery_can_retry_but_sent_reminder_cannot(self):
        await self.add_account(7, self.now + DAY)
        key = (await due_renewal_reminders(self.path, self.now, (3, 1)))[0]["reminder_key"]
        self.assertTrue(await claim_renewal_reminder(self.path, 7, key))
        await complete_renewal_reminder(self.path, 7, key, "Telegram unavailable")
        self.assertTrue(await claim_renewal_reminder(self.path, 7, key))
        await complete_renewal_reminder(self.path, 7, key)
        self.assertFalse(await claim_renewal_reminder(self.path, 7, key))


if __name__ == "__main__":
    unittest.main()
