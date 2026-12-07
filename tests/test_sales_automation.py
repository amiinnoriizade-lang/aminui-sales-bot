import os
import tempfile
import unittest

from app.db import add_order, attach_receipt, connect, init_db
from app.sales_automation import run_sales_reminder_cycle


class TestSalesAutomation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        await init_db(self.path, [{
            "code": "basic", "protocol": "vless", "inbound_id": 5,
            "volume_gb": 10, "months": 1, "price": 10000,
        }])
        async with connect(self.path) as db:
            await db.execute(
                "INSERT INTO users(telegram_id,username) VALUES(500,'buyer')"
            )
            await db.execute(
                "INSERT INTO settings(key,value) VALUES('sales_reminder_hours','1,2')"
            )
            await db.commit()

    async def asyncTearDown(self):
        os.unlink(self.path)

    async def make_order(self):
        return (await add_order(self.path, 500, "basic", "buyer-vpn", 5))[0]

    async def make_due(self, order_id, event_key="payment_1h"):
        async with connect(self.path) as db:
            await db.execute("""
                UPDATE sales_automation_jobs SET due_at=datetime('now','-1 minute')
                WHERE order_id=? AND event_key=?
            """, (order_id, event_key))
            await db.commit()

    async def test_order_creation_schedules_configured_followups(self):
        order_id = await self.make_order()
        async with connect(self.path) as db:
            rows = await (await db.execute("""
                SELECT event_key,status FROM sales_automation_jobs
                WHERE order_id=? ORDER BY event_key
            """, (order_id,))).fetchall()
        self.assertEqual(
            [(row["event_key"], row["status"]) for row in rows],
            [("payment_1h", "pending"), ("payment_2h", "pending")],
        )

    async def test_payment_reminder_is_sent_once_and_receipt_cancels_remaining_jobs(self):
        order_id = await self.make_order()
        await self.make_due(order_id)
        sent = []

        async def sender(uid, message, oid):
            sent.append((uid, message, oid))

        first = await run_sales_reminder_cycle(self.path, sender)
        second = await run_sales_reminder_cycle(self.path, sender)
        self.assertEqual(first["sent"], 1)
        self.assertEqual(second["sent"], 0)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], 500)
        self.assertIn(f"#{order_id}", sent[0][1])
        self.assertEqual(sent[0][2], order_id)
        self.assertTrue(await attach_receipt(self.path, order_id, 500, "receipt-file"))
        async with connect(self.path) as db:
            statuses = await (await db.execute(
                "SELECT status FROM sales_automation_jobs WHERE order_id=?",
                (order_id,),
            )).fetchall()
        values = [row["status"] for row in statuses]
        self.assertEqual(values.count("sent"), 1)
        self.assertEqual(values.count("cancelled"), 1)

    async def test_failed_delivery_can_retry_and_success_is_final(self):
        order_id = await self.make_order()
        await self.make_due(order_id)
        async def fail_sender(uid, message, oid):
            raise RuntimeError("Telegram temporary failure")
        failed = await run_sales_reminder_cycle(self.path, fail_sender)
        self.assertEqual(failed["failed"], 1)
        async with connect(self.path) as db:
            await db.execute(
                "UPDATE sales_automation_jobs SET due_at=datetime('now','-1 minute') WHERE order_id=? AND event_key='payment_1h'",
                (order_id,),
            )
            await db.commit()
        sent = []
        async def success_sender(uid, message, oid):
            sent.append(oid)
        retried = await run_sales_reminder_cycle(self.path, success_sender)
        self.assertEqual(retried["sent"], 1)
        self.assertEqual(sent, [order_id])
        async with connect(self.path) as db:
            row = await (await db.execute(
                "SELECT status,attempts FROM sales_automation_jobs WHERE order_id=? AND event_key='payment_1h'",
                (order_id,),
            )).fetchone()
        self.assertEqual((row["status"], row["attempts"]), ("sent", 2))

    async def test_disabled_automation_does_not_schedule_jobs(self):
        async with connect(self.path) as db:
            await db.execute(
                "INSERT INTO settings(key,value) VALUES('sales_reminders_enabled','0')"
            )
            await db.commit()
        order_id = await self.make_order()
        async with connect(self.path) as db:
            count = await (await db.execute(
                "SELECT COUNT(*) FROM sales_automation_jobs WHERE order_id=?",
                (order_id,),
            )).fetchone()
        self.assertEqual(count[0], 0)


if __name__ == "__main__":
    unittest.main()
