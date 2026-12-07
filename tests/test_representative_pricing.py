import os
import tempfile
import unittest

from app.db import add_order, connect, init_db


class TestRepresentativePriceBooksAndQuotas(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
        self.path = handle.name
        handle.close()
        await init_db(self.path, [{
            "code": "basic",
            "protocol": "vless",
            "inbound_id": 5,
            "volume_gb": 10,
            "months": 1,
            "price": 10000,
        }])
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representatives(username,password_hash,display_name,referral_code)
                VALUES('rep_price','hash','Price Rep','PRICE_REP')
            """)
            await db.execute(
                "INSERT INTO users(telegram_id,username,representative_id) VALUES(500,'buyer',1)"
            )
            await db.commit()

    async def asyncTearDown(self):
        os.unlink(self.path)

    async def add_rule(self, scope_type, scope_key, price):
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representative_price_rules
                (representative_id,scope_type,scope_key,price)
                VALUES(1,?,?,?)
            """, (scope_type, str(scope_key), price))
            await db.commit()

    async def test_price_book_priority_is_plan_then_inbound_then_protocol(self):
        await self.add_rule("protocol", "vless", 7000)
        await self.add_rule("inbound", "5", 6000)
        await self.add_rule("plan", "basic", 5000)
        order_id, plan = await add_order(self.path, 500, "basic", "buyer-a", 5)
        self.assertEqual(plan["price"], 5000)
        async with connect(self.path) as db:
            amount = (await (await db.execute(
                "SELECT amount FROM orders WHERE id=?", (order_id,)
            )).fetchone())["amount"]
        self.assertEqual(amount, 5000)

    async def test_inbound_price_overrides_protocol_price(self):
        await self.add_rule("protocol", "vless", 7000)
        await self.add_rule("inbound", "5", 6000)
        _, plan = await add_order(self.path, 500, "basic", "buyer-b", 5)
        self.assertEqual(plan["price"], 6000)

    async def test_amount_and_pending_order_quotas_are_enforced_before_insert(self):
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO orders
                (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,
                 amount,base_amount,status,representative_id)
                VALUES(500,'basic','existing-order','vless',5,10,1,10000,10000,'review',1)
            """)
            await db.execute(
                "UPDATE representatives SET credit_limit=15000 WHERE id=1"
            )
            await db.commit()
        with self.assertRaisesRegex(ValueError, "اعتبار"):
            await add_order(self.path, 500, "basic", "buyer-credit", 5)
        async with connect(self.path) as db:
            await db.execute(
                "UPDATE representatives SET credit_limit=0,max_pending_orders=1 WHERE id=1"
            )
            await db.commit()
        with self.assertRaisesRegex(ValueError, "در انتظار"):
            await add_order(self.path, 500, "basic", "buyer-pending", 5)

    async def test_daily_monthly_and_per_order_amount_caps_are_enforced(self):
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO orders
                (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,
                 amount,base_amount,status,representative_id)
                VALUES(500,'basic','existing-order','vless',5,10,1,10000,10000,'paid',1)
            """)
            await db.execute(
                "UPDATE representatives SET daily_sales_amount_limit=15000 WHERE id=1"
            )
            await db.commit()
        with self.assertRaisesRegex(ValueError, "روزانه"):
            await add_order(self.path, 500, "basic", "buyer-daily", 5)
        async with connect(self.path) as db:
            await db.execute("""
                UPDATE representatives SET daily_sales_amount_limit=NULL,
                    monthly_sales_amount_limit=15000 WHERE id=1
            """)
            await db.commit()
        with self.assertRaisesRegex(ValueError, "ماهانه"):
            await add_order(self.path, 500, "basic", "buyer-monthly", 5)
        async with connect(self.path) as db:
            await db.execute("""
                UPDATE representatives SET monthly_sales_amount_limit=NULL,
                    max_order_amount=9000 WHERE id=1
            """)
            await db.commit()
        with self.assertRaisesRegex(ValueError, "سقف مجاز"):
            await add_order(self.path, 500, "basic", "buyer-max-order", 5)


if __name__ == "__main__":
    unittest.main()
