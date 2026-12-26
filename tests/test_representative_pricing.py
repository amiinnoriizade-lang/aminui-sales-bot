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


    async def test_representative_price_rule_cannot_target_legacy_rep_only_plan(self):
        from app.telegram_representatives import set_representative_price_rule
        async with connect(self.path) as db:
            await db.execute("UPDATE representatives SET telegram_id=500 WHERE id=1")
            await db.execute("""
                INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport)
                VALUES('rep-dyn-legacy','vless',5,20,1,20000,1,'udp')
            """)
            await db.execute("""
                INSERT INTO orders(telegram_id,plan_code,username,protocol,inbound_id,volume_gb,
                    months,amount,base_amount,status,representative_id)
                VALUES(500,'rep-dyn-legacy','legacy-rep-user','vless',5,20,1,20000,20000,'paid',1)
            """)
            await db.commit()
        with self.assertRaisesRegex(ValueError, "پلن‌های مدیر"):
            set_representative_price_rule(self.path,500,"plan","rep-dyn-legacy",25000)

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


    async def test_zero_representative_quota_caps_are_unlimited(self):
        from app.db import save_user
        async with connect(self.path) as db:
            await db.execute("""UPDATE representatives SET
                max_customers=0,max_active_accounts=0,daily_sales_limit=0,monthly_sales_limit=0,
                daily_sales_amount_limit=0,monthly_sales_amount_limit=0,max_pending_orders=0,
                max_order_amount=0,max_total_accounts=0,max_total_volume_gb=0,
                daily_volume_limit_gb=0,monthly_volume_limit_gb=0,max_actual_usage_gb=0,
                credit_limit=0 WHERE id=1""")
            await db.execute("""INSERT INTO orders
                (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,
                 amount,base_amount,status,representative_id)
                VALUES(500,'basic','pending-before-zero','vless',5,10,1,10000,10000,'review',1)""")
            await db.commit()
        order_id, _ = await add_order(self.path, 500, "basic", "zero-limits-allowed", 5)
        self.assertGreater(order_id, 0)
        from types import SimpleNamespace
        await save_user(self.path, SimpleNamespace(id=501, username="new-referral-user"), referral_code="PRICE_REP")
        async with connect(self.path) as db:
            row = await (await db.execute(
                "SELECT representative_id FROM users WHERE telegram_id=501"
            )).fetchone()
            self.assertEqual(row["representative_id"], 1)

    async def test_representative_plan_max_gb_zero_means_unlimited(self):
        from app.db import add_representative_plan_order
        async with connect(self.path) as db:
            await db.execute("""INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,min_gb,max_gb,
                 months,pricing_mode,price)
                VALUES(1,'No Max Volume','vless',5,0,10,0,2,'per_gb',15000)""")
            await db.commit()
        order_id, plan = await add_representative_plan_order(
            self.path, 500, 1, "unlimited-rep-volume", volume_gb=1500
        )
        self.assertEqual(plan["price"], 45000000)
        async with connect(self.path) as db:
            row = await (await db.execute(
                "SELECT volume_gb FROM orders WHERE id=?", (order_id,)
            )).fetchone()
            self.assertEqual(row["volume_gb"], 1500)

    async def test_custom_plan_isolated_to_its_representative(self):
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representatives(username,password_hash,display_name,referral_code)
                VALUES('rep_other','hash','Other Rep','OTHER_REP')
            """)
            await db.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,months,pricing_mode,price)
                VALUES(2,'Other Plan','vless',5,10,1,'fixed',50000)
            """)
            await db.commit()
        from app.db import add_representative_plan_order
        with self.assertRaisesRegex(ValueError, "در دسترس"):
            await add_representative_plan_order(self.path, 500, 1, "buyer-isolation")

    async def test_representative_plan_fixed_and_per_gb_prices_are_independent(self):
        from app.db import add_representative_plan_order
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,months,pricing_mode,price)
                VALUES(1,'Fixed Custom','vless',5,10,1,'fixed',100000)
            """)
            await db.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,months,pricing_mode,price)
                VALUES(1,'Rate Custom','vless',5,10,2,'per_gb',15000)
            """)
            await db.commit()
        fixed_id, fixed = await add_representative_plan_order(
            self.path, 500, 1, "fixed-customer"
        )
        rate_id, rate = await add_representative_plan_order(
            self.path, 500, 2, "rate-customer"
        )
        self.assertEqual(fixed["price"], 100000)
        self.assertEqual(rate["price"], 300000)
        async with connect(self.path) as db:
            fixed_row = await (await db.execute(
                "SELECT base_amount,representative_plan_id FROM orders WHERE id=?", (fixed_id,)
            )).fetchone()
            self.assertEqual((fixed_row["base_amount"], fixed_row["representative_plan_id"]), (0, 1))
            self.assertEqual(
                (await (await db.execute("SELECT representative_plan_id FROM orders WHERE id=?", (rate_id,))).fetchone())[0],
                2,
            )

    async def test_customer_can_choose_volume_for_representative_per_gb_plan(self):
        from app.db import add_representative_plan_order
        async with connect(self.path) as db:
            cur = await db.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,min_gb,max_gb,
                 months,pricing_mode,price)
                VALUES(1,'Choose Volume','vless',5,100,5,100,2,'per_gb',15000)
            """)
            plan_id = int(cur.lastrowid)
            await db.commit()
        order_id, plan = await add_representative_plan_order(
            self.path, 500, plan_id, "volume-customer", volume_gb=10
        )
        self.assertEqual(plan["volume_gb"], 10)
        self.assertEqual(plan["price"], 300000)
        async with connect(self.path) as db:
            row = await (await db.execute(
                "SELECT volume_gb,amount FROM orders WHERE id=?", (order_id,)
            )).fetchone()
        self.assertEqual((row["volume_gb"], row["amount"]), (10, 300000))
        with self.assertRaisesRegex(ValueError, "حجم باید بین"):
            await add_representative_plan_order(
                self.path, 500, plan_id, "too-small-volume", volume_gb=2
            )

    async def test_custom_plan_sale_uses_selected_live_inbound_not_legacy_allowlist(self):
        from app.db import add_representative_plan_order
        async with connect(self.path) as db:
            await db.execute("UPDATE representatives SET allowed_inbounds_json='[5]' WHERE id=1")
            await db.commit()
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,months,pricing_mode,price)
                VALUES(1,'Visible Inbound','vless',99,10,1,'fixed',100000)
            """)
            await db.commit()
        order_id, _ = await add_representative_plan_order(
            self.path, 500, 1, "visible-inbound"
        )
        async with connect(self.path) as db:
            row = await (await db.execute(
                "SELECT inbound_id FROM orders WHERE id=?", (order_id,)
            )).fetchone()
        self.assertEqual(row["inbound_id"], 99)

    async def test_custom_plan_sale_has_full_profit_and_no_commission(self):
        from app.db import add_representative_plan_order, attach_receipt, claim_order, finish_order
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representative_plans
                (representative_id,name,protocol,inbound_id,volume_gb,months,pricing_mode,price)
                VALUES(1,'Full Profit','vless',5,10,1,'fixed',100000)
            """)
            await db.commit()
        order_id, plan = await add_representative_plan_order(
            self.path, 500, 1, "full-profit-customer"
        )
        self.assertTrue(await attach_receipt(self.path, order_id, 500, "receipt"))
        self.assertTrue(await claim_order(self.path, order_id))
        account_values = (
            500, "full-profit-customer", "vless", 5, "remote-id", "encrypted",
            "full-profit@example.invalid", 10, 9999999999999, "active",
            order_id, "udp",
        )
        await finish_order(self.path, order_id, "remote-id", account_values)
        async with connect(self.path) as db:
            ledger = await (await db.execute(
                "SELECT base_amount,sale_amount,profit FROM representative_ledger WHERE order_id=?",
                (order_id,),
            )).fetchone()
            commissions = (await (await db.execute(
                "SELECT COUNT(*) n FROM representative_finance_ledger WHERE order_id=? AND entry_type='commission'",
                (order_id,),
            )).fetchone())["n"]
        self.assertEqual((ledger["base_amount"], ledger["sale_amount"], ledger["profit"]),
                         (0, plan["price"], plan["price"]))
        self.assertEqual(commissions, 0)


    async def test_active_representative_card_is_returned_for_referred_customer(self):
        from app.db import representative_payment_method
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representative_payment_methods
                (representative_id,label,card_number,cardholder,active)
                VALUES(1,'Main Card','6037990012345678','Rep One',1)
            """)
            await db.commit()
        method = await representative_payment_method(self.path, 500)
        self.assertEqual(method["representative_id"], 1)
        self.assertEqual(method["card_number"], "6037990012345678")
        self.assertIsNone(await representative_payment_method(self.path, 999))


    async def test_expired_representative_contract_blocks_new_sales(self):
        from app.db import _validate_representative_sale
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representative_contract_plans
                (name,plan_type,duration_months,price,min_accounts,max_accounts)
                VALUES('Monthly','monthly',1,100000,1,1)
            """)
            plan_id = (await (await db.execute(
                "SELECT id FROM representative_contract_plans WHERE name='Monthly'"
            )).fetchone())["id"]
            await db.execute("""
                INSERT INTO representative_contracts
                (representative_id,plan_id,quantity,amount,status,starts_at,expires_at)
                VALUES(1,?,1,100000,'active','2020-01-01','2020-02-01')
            """,(plan_id,))
            await db.commit()
            with self.assertRaisesRegex(ValueError, "اعتبار پلن"):
                await _validate_representative_sale(db,500,"vless",5,amount=10000)

    async def test_per_account_contract_enforces_active_account_capacity(self):
        from app.db import _validate_representative_sale
        async with connect(self.path) as db:
            await db.execute("""
                INSERT INTO representative_contract_plans
                (name,plan_type,duration_months,price_per_account,min_accounts,max_accounts)
                VALUES('Five accounts','per_account',1,100000,1,5)
            """)
            plan_id = (await (await db.execute(
                "SELECT id FROM representative_contract_plans WHERE name='Five accounts'"
            )).fetchone())["id"]
            await db.execute("""
                INSERT INTO representative_contracts
                (representative_id,plan_id,quantity,amount,status,starts_at,expires_at)
                VALUES(1,?,1,500000,'active','2026-01-01','2099-01-01')
            """,(plan_id,))
            await db.execute("""
                INSERT INTO accounts(telegram_id,username,protocol,inbound_id,panel_identity,
                  credential_enc,email,volume_gb,expiry_ms,status,representative_id)
                VALUES(500,'active-a','vless',5,'panel-id','encrypted','active@example.invalid',
                  10,9999999999999,'active',1)
            """)
            await db.commit()
            with self.assertRaisesRegex(ValueError, "ظرفیت اکانت"):
                await _validate_representative_sale(db,500,"vless",5,amount=10000)


if __name__ == "__main__":
    unittest.main()
