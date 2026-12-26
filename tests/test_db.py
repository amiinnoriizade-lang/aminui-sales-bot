import asyncio,tempfile,unittest,os
from app.db import init_db,add_order,claim_test,add_dynamic_service,delete_dynamic_service,dynamic_services
class TestDB(unittest.TestCase):
 def test_unique_trial_and_order_username(self):
  async def go():
   f=tempfile.mktemp(); await init_db(f,[{'code':'x','protocol':'vless','volume_gb':1,'months':1,'price':10}])
   self.assertTrue(await claim_test(f,1)); self.assertFalse(await claim_test(f,1))
   oid,_=await add_order(f,1,'x','sample',2)
   with self.assertRaises(ValueError): await add_order(f,2,'x','SAMPLE',2)
   os.unlink(f)
  asyncio.run(go())
 def test_representative_volume_quotas_and_additive_columns(self):
  async def go():
   from app.db import connect
   f=tempfile.mktemp()
   await init_db(f,[{'code':'ten','protocol':'vless','volume_gb':10,'months':1,'price':100}])
   async with connect(f) as db:
    cols={x['name'] for x in await (await db.execute("PRAGMA table_info(representatives)")).fetchall()}
    self.assertTrue({'max_total_accounts','max_total_volume_gb','daily_volume_limit_gb','monthly_volume_limit_gb','max_actual_usage_gb'} <= cols)
    await db.execute("""INSERT INTO representatives
     (username,password_hash,display_name,referral_code,max_total_volume_gb,daily_volume_limit_gb)
     VALUES('quota-rep','hash','Quota Rep','quota-code',15,15)""")
    await db.execute("INSERT INTO users(telegram_id,username,representative_id) VALUES(9001,'quota-user',1)")
    await db.commit()
   await add_order(f,9001,'ten','quotauser1',2)
   with self.assertRaises(ValueError):
    await add_order(f,9001,'ten','quotauser2',2)
   os.unlink(f)
  asyncio.run(go())

 def test_delete_dynamic_service_preserves_record_as_disabled(self):
  async def go():
   f=tempfile.mktemp()
   await init_db(f,[])
   await add_dynamic_service(f,'keep-me','vless',1,100,1,20)
   self.assertEqual(await delete_dynamic_service(f,'keep-me'),1)
   self.assertEqual(len(await dynamic_services(f)),0)
   rows=await dynamic_services(f,False)
   self.assertEqual(len(rows),1)
   self.assertEqual(rows[0]['enabled'],0)
   os.unlink(f)
  asyncio.run(go())
 def test_provisioning_failure_is_not_automatically_retryable(self):
  async def go():
   f=tempfile.mktemp()
   await init_db(f,[{'code':'x','protocol':'vless','volume_gb':1,'months':1,'price':10}])
   oid,_=await add_order(f,1,'x','safeuser',2)
   from app.db import attach_receipt, claim_order, fail_order, get_order
   self.assertTrue(await attach_receipt(f,oid,1,'receipt'))
   self.assertTrue(await claim_order(f,oid))
   await fail_order(f,oid,'timeout after panel request')
   order=await get_order(f,oid)
   self.assertEqual(order['status'],'provisioning_unknown')
   self.assertFalse(await claim_order(f,oid))
   os.unlink(f)
  asyncio.run(go())

 def test_renewal_order_keeps_account_and_marks_paid(self):
  async def go():
   f=tempfile.mktemp()
   await init_db(f,[{'code':'x','protocol':'vless','volume_gb':5,'months':2,'price':100}])
   from app.db import add_order,add_renewal_order,finish_renewal,get_order,attach_receipt,claim_order
   oid,_=await add_order(f,7,'x','renewme',2)
   # Seed the original account as if the first sale had completed.
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    await db.execute("INSERT INTO accounts(telegram_id,username,protocol,inbound_id,panel_identity,credential_enc,email,volume_gb,expiry_ms,status,order_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(7,'renewme','vless',2,'uuid','enc','renewme',1,1000,'active',oid))
    await db.commit()
    aid=(await (await db.execute("SELECT id FROM accounts WHERE username='renewme'")).fetchone())['id']
   roid,_=await add_renewal_order(f,7,aid,'x')
   await attach_receipt(f,roid,7,'receipt2'); self.assertTrue(await claim_order(f,roid))
   await finish_renewal(f,roid,aid,999999,5)
   order=await get_order(f,roid)
   self.assertEqual(order['status'],'paid')
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    row=await (await db.execute('SELECT volume_gb,expiry_ms FROM accounts WHERE id=?',(aid,))).fetchone()
    self.assertEqual((row['volume_gb'],row['expiry_ms']),(5,999999))
   os.unlink(f)
  asyncio.run(go())


 def test_dynamic_service_is_bound_to_selected_inbound(self):
  async def go():
   f=tempfile.mktemp(); await init_db(f,[])
   await add_dynamic_service(f,'inbound-nine','openvpn',1,100,1,20,9,'tcp')
   oid,plan=await __import__('app.db',fromlist=['add_custom_order']).add_custom_order(f,11,'inbound-nine',2,'newuser',9)
   order=await __import__('app.db',fromlist=['get_order']).get_order(f,oid)
   self.assertEqual(order['inbound_id'],9)
   self.assertEqual(order['protocol'],'openvpn')
   self.assertEqual(order['transport'],'tcp')
   self.assertEqual(plan['price'],200)
   with self.assertRaises(ValueError):
    await __import__('app.db',fromlist=['add_custom_order']).add_custom_order(f,12,'inbound-nine',2,'otheruser',2)
   os.unlink(f)
  asyncio.run(go())


 def test_representative_dynamic_sales_do_not_publish_plans_to_admin_catalog(self):
  async def go():
   from app.db import connect,add_custom_order,plans,all_plans
   f=tempfile.mktemp()
   await init_db(f,[])
   await add_dynamic_service(f,'shared-volume','vless',1,100,1,20,7)
   async with connect(f) as db:
    await db.execute("""INSERT INTO representatives
     (username,password_hash,display_name,referral_code,allowed_protocols_json,allowed_inbounds_json)
     VALUES('isolated-rep','hash','Isolated Rep','isolated-code','[]','[]')""")
    await db.execute("INSERT INTO users(telegram_id,username,representative_id) VALUES(7001,'rep-customer',1)")
    await db.commit()
   rep_order,rep_quote=await add_custom_order(f,7001,'shared-volume',2,'repvolumeuser',7)
   self.assertEqual(rep_quote['price'],200)
   self.assertEqual(len(await plans(f)),0)
   self.assertEqual(len(await all_plans(f)),0)
   async with connect(f) as db:
    rep_order_row=await (await db.execute("SELECT representative_id,plan_code FROM orders WHERE id=?",(rep_order,))).fetchone()
    self.assertEqual(rep_order_row['representative_id'],1)
    # A manager's independent sale of the same dynamic package keeps it in
    # the main catalog; the representative's sale alone must not expose it.
   await add_custom_order(f,7002,'shared-volume',2,'adminvolumeuser',7)
   visible=await plans(f)
   self.assertEqual(len(visible),1)
   self.assertEqual(visible[0]['code'],rep_order_row['plan_code'])
   os.unlink(f)
  asyncio.run(go())


 def test_dedicated_representative_bot_sale_is_attributed_without_prior_user_assignment(self):
  async def go():
   from app.db import connect,add_custom_order,all_plans
   f=tempfile.mktemp(); await init_db(f,[])
   await add_dynamic_service(f,'rep-storefront','vless',1,100,1,20,7)
   async with connect(f) as db:
    await db.execute("""INSERT INTO representatives
     (username,password_hash,display_name,referral_code,allowed_protocols_json,allowed_inbounds_json)
     VALUES('bot-rep','hash','Bot Rep','bot-rep-code','[]','[]')""")
    await db.execute("INSERT INTO users(telegram_id,username) VALUES(8100,'new-bot-customer')")
    await db.commit()
   oid,_=await add_custom_order(f,8100,'rep-storefront',2,'repbotuser',7,representative_id=1)
   async with connect(f) as db:
    order=await (await db.execute("SELECT representative_id FROM orders WHERE id=?",(oid,))).fetchone()
    user=await (await db.execute("SELECT representative_id FROM users WHERE telegram_id=8100")).fetchone()
    self.assertEqual(order['representative_id'],1)
    self.assertEqual(user['representative_id'],1)
   self.assertEqual(len(await all_plans(f)),0)
   os.unlink(f)
  asyncio.run(go())

 def test_legacy_representative_order_is_hidden_using_customer_assignment(self):
  async def go():
   from app.db import connect,all_plans,plans
   f=tempfile.mktemp(); await init_db(f,[])
   async with connect(f) as db:
    await db.execute("""INSERT INTO representatives
     (username,password_hash,display_name,referral_code)
     VALUES('legacy-rep','hash','Legacy Rep','legacy-rep-code')""")
    await db.execute("INSERT INTO users(telegram_id,username,representative_id) VALUES(8200,'legacy-customer',1)")
    await db.execute("""INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price)
     VALUES('dyn-legacy-rep','vless',7,2,1,200)""")
    # Old releases could leave representative_id NULL on an order even when
    # the customer was already assigned to a representative.
    await db.execute("""INSERT INTO orders(telegram_id,plan_code,username,protocol,inbound_id,
     volume_gb,months,amount,base_amount,status,representative_id)
     VALUES(8200,'dyn-legacy-rep','legacy-user','vless',7,2,1,200,200,'paid',NULL)""")
    await db.commit()
   self.assertEqual(len(await all_plans(f)),0)
   self.assertEqual(len(await plans(f)),0)
   os.unlink(f)
  asyncio.run(go())

 def test_legacy_dynamic_services_migrate_without_losing_rows(self):
  async def go():
   f=tempfile.mktemp()
   import sqlite3
   c=sqlite3.connect(f)
   c.execute("CREATE TABLE dynamic_services(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, protocol TEXT NOT NULL CHECK(protocol IN ('vless','l2tp')), months INTEGER NOT NULL, rate INTEGER NOT NULL, min_gb INTEGER NOT NULL DEFAULT 1, max_gb INTEGER NOT NULL DEFAULT 1000, enabled INTEGER NOT NULL DEFAULT 1)")
   c.execute("INSERT INTO dynamic_services(code,protocol,months,rate,min_gb,max_gb) VALUES('legacy','l2tp',1,100,1,50)")
   c.commit(); c.close()
   await init_db(f,[],{'l2tp':32})
   rows=await dynamic_services(f,False)
   self.assertEqual(len(rows),1)
   self.assertEqual(rows[0]['code'],'legacy')
   self.assertEqual(rows[0]['inbound_id'],32)
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    await db.execute("UPDATE dynamic_services SET max_gb=0 WHERE code='legacy'")
    await db.commit()
    row=await (await db.execute("SELECT max_gb FROM dynamic_services WHERE code='legacy'")).fetchone()
    self.assertEqual(row['max_gb'],0)
   os.unlink(f)
  asyncio.run(go())


 def test_dynamic_service_zero_max_gb_means_unlimited(self):
  async def go():
   from app.db import add_custom_order,connect
   f=tempfile.mktemp()
   await init_db(f,[])
   await add_dynamic_service(f,'unlimited-volume','vless',1,100,1,0,7)
   oid,_=await add_custom_order(f,7001,'unlimited-volume',1500,'largevolume',7)
   async with connect(f) as db:
    row=await (await db.execute("SELECT volume_gb FROM orders WHERE id=?",(oid,))).fetchone()
    self.assertEqual(row['volume_gb'],1500)
   os.unlink(f)
  asyncio.run(go())

 def test_legacy_representative_plan_max_gb_migrates_zero_as_unlimited(self):
  async def go():
   import sqlite3
   f=tempfile.mktemp()
   c=sqlite3.connect(f)
   c.execute("""CREATE TABLE representative_plans(
    id INTEGER PRIMARY KEY AUTOINCREMENT,representative_id INTEGER NOT NULL,name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',protocol TEXT NOT NULL,inbound_id INTEGER NOT NULL,
    volume_gb INTEGER NOT NULL CHECK(volume_gb>=0),months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 120),
    min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb>=1),max_gb INTEGER NOT NULL DEFAULT 10000 CHECK(max_gb>=min_gb),
    pricing_mode TEXT NOT NULL CHECK(pricing_mode IN ('fixed','per_gb')),price INTEGER NOT NULL CHECK(price>0),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(representative_id,name COLLATE NOCASE))""")
   c.execute("""INSERT INTO representative_plans
    (representative_id,name,protocol,inbound_id,volume_gb,months,min_gb,max_gb,pricing_mode,price)
    VALUES(1,'Legacy Plan','vless',5,50,1,1,50,'per_gb',1000)""")
   c.commit();c.close()
   await init_db(f,[])
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    await db.execute("""INSERT INTO representative_plans
     (representative_id,name,protocol,inbound_id,volume_gb,months,min_gb,max_gb,pricing_mode,price)
     VALUES(1,'Unlimited Plan','vless',5,0,1,1,0,'per_gb',1000)""")
    await db.commit()
    rows=await (await db.execute("SELECT name,max_gb FROM representative_plans ORDER BY id")).fetchall()
    self.assertEqual([(x['name'],x['max_gb']) for x in rows],[('Legacy Plan',50),('Unlimited Plan',0)])
   os.unlink(f)
  asyncio.run(go())

 def test_zero_promotion_usage_limit_is_unlimited(self):
  async def go():
   from app.db import connect
   f=tempfile.mktemp()
   await init_db(f,[{'code':'basic','protocol':'vless','volume_gb':10,'months':1,'price':100000}])
   async with connect(f) as db:
    await db.execute("INSERT INTO promotion_codes(code,discount_type,discount_value,max_uses) VALUES('ZERO-USES','fixed',1000,0)")
    await db.commit()
   first,_=await add_order(f,7101,'basic','zero-promo-one',1,'ZERO-USES')
   second,_=await add_order(f,7102,'basic','zero-promo-two',1,'ZERO-USES')
   async with connect(f) as db:
    count=await (await db.execute("SELECT COUNT(*) n FROM promotion_redemptions WHERE code='ZERO-USES'")).fetchone()
    self.assertEqual(count['n'],2)
   os.unlink(f)
  asyncio.run(go())

 def test_seeded_plans_are_bound_to_default_inbounds(self):
  async def go():
   f=tempfile.mktemp()
   await init_db(f,[{'code':'l2tp-default','protocol':'l2tp','volume_gb':0,'months':1,'price':500}],{'l2tp':32})
   rows=await __import__('app.db',fromlist=['all_plans']).all_plans(f)
   self.assertEqual(rows[0]['inbound_id'],32)
   oid,_=await add_order(f,9,'l2tp-default','customer',32)
   order=await __import__('app.db',fromlist=['get_order']).get_order(f,oid)
   self.assertEqual(order['inbound_id'],32)
   os.unlink(f)
  asyncio.run(go())


 def test_promotion_codes_apply_once_and_respect_usage_limit(self):
  async def go():
   f=tempfile.mktemp()
   await init_db(f,[{'code':'basic','protocol':'vless','volume_gb':10,'months':1,'price':100000}])
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    await db.execute("INSERT INTO promotion_codes(code,discount_type,discount_value,max_uses) VALUES('SAVE20','percent',20,1)")
    await db.commit()
   oid,plan=await add_order(f,41,'basic','couponuser',2,'SAVE20')
   self.assertEqual(plan['price'],80000)
   self.assertEqual(plan['discount_amount'],20000)
   with self.assertRaises(ValueError):
    await add_order(f,41,'basic','couponuser2',2,'SAVE20')
   with self.assertRaises(ValueError):
    await add_order(f,42,'basic','couponuser3',2,'SAVE20')
   os.unlink(f)
  asyncio.run(go())

 def test_expired_promotion_code_is_rejected(self):
  async def go():
   f=tempfile.mktemp()
   await init_db(f,[{'code':'basic','protocol':'vless','volume_gb':10,'months':1,'price':100000}])
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    await db.execute("INSERT INTO promotion_codes(code,discount_type,discount_value,ends_at) VALUES('OLD','fixed',10000,'2000-01-01 00:00:00')")
    await db.commit()
   with self.assertRaises(ValueError):
    await add_order(f,43,'basic','expireduser',2,'OLD')
   os.unlink(f)
  asyncio.run(go())


 def test_customer_referral_rewards_only_after_first_paid_order(self):
  async def go():
   from types import SimpleNamespace
   from app.db import save_user,customer_referral_code,customer_referral_stats,attach_receipt,claim_order,finish_order
   f=tempfile.mktemp()
   await init_db(f,[{'code':'basic','protocol':'vless','volume_gb':5,'months':1,'price':50000}])
   referrer=SimpleNamespace(id=1001,username='referrer')
   invited=SimpleNamespace(id=1002,username='invited')
   await save_user(f,referrer)
   code=await customer_referral_code(f,1001)
   await save_user(f,invited,customer_referral_code=code)
   self.assertEqual((await customer_referral_stats(f,1001))['total'],1)
   oid,_=await add_order(f,1002,'basic','frienduser',2)
   await attach_receipt(f,oid,1002,'receipt')
   self.assertTrue(await claim_order(f,oid))
   await finish_order(f,oid,'panel-id',(1002,'frienduser','vless',2,'panel-id','encrypted','frienduser',5,9999999999999,'active',oid,'udp'))
   stats=await customer_referral_stats(f,1001)
   self.assertEqual(stats['rewarded'],1)
   self.assertEqual(stats['balance'],10000)
   os.unlink(f)
  asyncio.run(go())

 def test_customer_cannot_refer_themselves(self):
  async def go():
   from types import SimpleNamespace
   from app.db import save_user,customer_referral_code,customer_referral_stats
   f=tempfile.mktemp()
   await init_db(f,[])
   user=SimpleNamespace(id=2001,username='self')
   await save_user(f,user)
   code=await customer_referral_code(f,2001)
   await save_user(f,user,customer_referral_code=code)
   stats=await customer_referral_stats(f,2001)
   self.assertEqual(stats['total'],0)
   os.unlink(f)
  asyncio.run(go())


 def test_customer_portal_token_rotation_and_revocation(self):
  async def go():
   from app.db import save_customer_portal_token,revoke_customer_portal_tokens,connect
   f=tempfile.mktemp()
   await init_db(f,[])
   await save_customer_portal_token(f,9876,"old-hash","2099-01-01 00:00:00")
   await save_customer_portal_token(f,9876,"new-hash","2099-01-01 00:00:00")
   async with connect(f) as db:
    rows=await (await db.execute("SELECT token_hash,revoked_at FROM customer_portal_tokens ORDER BY token_hash")).fetchall()
   self.assertIsNotNone(next(x for x in rows if x["token_hash"]=="old-hash")["revoked_at"])
   self.assertIsNone(next(x for x in rows if x["token_hash"]=="new-hash")["revoked_at"])
   self.assertEqual(await revoke_customer_portal_tokens(f,9876),1)
   async with connect(f) as db:
    row=await (await db.execute("SELECT revoked_at FROM customer_portal_tokens WHERE token_hash='new-hash'")).fetchone()
   self.assertIsNotNone(row["revoked_at"])
   os.unlink(f)
  asyncio.run(go())


 def test_rejected_order_releases_coupon_for_same_customer_retry(self):
  async def go():
   f=tempfile.mktemp()
   await init_db(f,[{'code':'basic','protocol':'vless','volume_gb':10,'months':1,'price':100000}])
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    await db.execute("INSERT INTO promotion_codes(code,discount_type,discount_value,max_uses) VALUES('RETRY20','percent',20,2)")
    await db.commit()
   first,_=await add_order(f,77,'basic','retryuser1',2,'RETRY20')
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    await db.execute("UPDATE promotion_redemptions SET status='released' WHERE order_id=?",(first,))
    await db.execute("UPDATE orders SET status='rejected' WHERE id=?",(first,))
    await db.commit()
   second,plan=await add_order(f,77,'basic','retryuser2',2,'RETRY20')
   self.assertNotEqual(first,second)
   self.assertEqual(plan['discount_amount'],20000)
   async with __import__('app.db',fromlist=['connect']).connect(f) as db:
    rows=await (await db.execute("SELECT order_id,status FROM promotion_redemptions WHERE code='RETRY20' AND telegram_id=77")).fetchall()
   self.assertEqual([(x['order_id'],x['status']) for x in rows],[(second,'reserved')])
   os.unlink(f)
  asyncio.run(go())

 def test_dynamic_volume_discount_applies_7500_from_50_gb(self):
  async def go():
   from app.db import add_custom_order
   f=tempfile.mktemp()
   await init_db(f,[])
   await add_dynamic_service(f,'l2tp-tier','l2tp',1,10000,1,100,9,'udp','',50,7500)
   _,below=await add_custom_order(f,8101,'l2tp-tier',49,'belowtier',9)
   _,at=await add_custom_order(f,8102,'l2tp-tier',50,'attier',9)
   _,above=await add_custom_order(f,8103,'l2tp-tier',60,'abovetier',9)
   self.assertEqual(below['base_price'],490000)
   self.assertEqual(at['base_price'],375000)
   self.assertEqual(above['base_price'],450000)
   self.assertEqual(at['rate'],7500)
   self.assertEqual(at['base_rate'],10000)
   os.unlink(f)
  asyncio.run(go())

if __name__=='__main__': unittest.main()
