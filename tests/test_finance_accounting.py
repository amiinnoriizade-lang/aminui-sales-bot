import os
import tempfile
import unittest

from app.db import add_order, attach_receipt, claim_order, connect, init_db


class TestPaymentReconciliation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        await init_db(self.path, [{
            "code": "basic", "protocol": "vless", "inbound_id": 5,
            "volume_gb": 10, "months": 1, "price": 25000,
        }])
        async with connect(self.path) as db:
            await db.execute(
                "INSERT INTO users(telegram_id,username) VALUES(500,'buyer')"
            )
            await db.commit()

    async def asyncTearDown(self):
        os.unlink(self.path)

    async def test_receipt_approval_creates_reconciliation_before_provisioning(self):
        order_id, _ = await add_order(self.path, 500, "basic", "buyer-vpn", 5)
        self.assertTrue(
            await attach_receipt(self.path, order_id, 500, "telegram-receipt-id")
        )
        self.assertTrue(await claim_order(self.path, order_id))
        async with connect(self.path) as db:
            row = await (await db.execute("""
                SELECT order_id,telegram_id,amount,receipt_file_id,status,reconciled_by
                FROM payment_reconciliations WHERE order_id=?
            """, (order_id,))).fetchone()
        self.assertEqual(
            tuple(row),
            (order_id, 500, 25000, "telegram-receipt-id", "matched", "receipt_approved"),
        )

    async def test_claim_without_receipt_is_flagged_for_manual_review(self):
        order_id, _ = await add_order(self.path, 500, "basic", "buyer-vpn", 5)
        async with connect(self.path) as db:
            await db.execute(
                "UPDATE orders SET status='review' WHERE id=?", (order_id,)
            )
            await db.commit()
        self.assertTrue(await claim_order(self.path, order_id))
        async with connect(self.path) as db:
            status = (await (await db.execute(
                "SELECT status FROM payment_reconciliations WHERE order_id=?",
                (order_id,),
            )).fetchone())["status"]
        self.assertEqual(status, "needs_review")


if __name__ == "__main__":
    unittest.main()
