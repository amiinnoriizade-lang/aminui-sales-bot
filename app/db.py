from .protocols import SUPPORTED_PROTOCOLS, normalize_protocol
from pathlib import Path
from contextlib import asynccontextmanager
import aiosqlite, json
SCHEMA='''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(telegram_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, last_name TEXT, first_seen TEXT DEFAULT CURRENT_TIMESTAMP, last_seen TEXT, representative_id INTEGER);
CREATE TABLE IF NOT EXISTS plans(code TEXT PRIMARY KEY, protocol TEXT NOT NULL, inbound_id INTEGER NOT NULL DEFAULT 0, volume_gb INTEGER NOT NULL CHECK(volume_gb>=0), months INTEGER NOT NULL CHECK(months>=1), price INTEGER NOT NULL CHECK(price>=0), enabled INTEGER NOT NULL DEFAULT 1, transport TEXT NOT NULL DEFAULT 'udp', description TEXT NOT NULL DEFAULT '', show_description INTEGER NOT NULL DEFAULT 1 CHECK(show_description IN (0,1)), catalog_owner_representative_id INTEGER, sort_order INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL, plan_code TEXT NOT NULL, username TEXT NOT NULL, protocol TEXT NOT NULL, inbound_id INTEGER NOT NULL, volume_gb INTEGER NOT NULL, months INTEGER NOT NULL, amount INTEGER NOT NULL, base_amount INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'awaiting_receipt', receipt_file_id TEXT, panel_client_id TEXT, error TEXT, renewal_account_id INTEGER, transport TEXT NOT NULL DEFAULT 'udp', created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP, representative_id INTEGER, paid_at TEXT, representative_plan_id INTEGER);
CREATE TABLE IF NOT EXISTS sales_automation_jobs(
 id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, telegram_id INTEGER NOT NULL,
 event_key TEXT NOT NULL, due_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
 CHECK(status IN ('pending','sending','sent','cancelled','failed')),
 attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 sent_at TEXT, UNIQUE(order_id,event_key));
CREATE INDEX IF NOT EXISTS idx_sales_automation_due ON sales_automation_jobs(status,due_at);
CREATE TABLE IF NOT EXISTS payment_reconciliations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL UNIQUE,
 telegram_id INTEGER NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
 method TEXT NOT NULL DEFAULT 'manual_receipt', reference TEXT NOT NULL DEFAULT '',
 receipt_file_id TEXT, status TEXT NOT NULL DEFAULT 'needs_review'
 CHECK(status IN ('matched','needs_review','disputed')),
 reconciled_by TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 reconciled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_payment_reconciliation_status ON payment_reconciliations(status,reconciled_at);
CREATE TABLE IF NOT EXISTS telegram_star_payments(
 order_id INTEGER PRIMARY KEY, telegram_id INTEGER NOT NULL,
 payload TEXT NOT NULL UNIQUE, currency TEXT NOT NULL DEFAULT 'XTR' CHECK(currency='XTR'),
 amount_stars INTEGER NOT NULL CHECK(amount_stars>0),
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','refunded','failed')),
 telegram_charge_id TEXT UNIQUE, provider_charge_id TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, paid_at TEXT,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);

CREATE TABLE IF NOT EXISTS finance_expenses(
 id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL,
 amount INTEGER NOT NULL CHECK(amount>0), expense_date TEXT NOT NULL,
 vendor TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
 created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_finance_expenses_date ON finance_expenses(expense_date,id DESC);
CREATE TABLE IF NOT EXISTS finance_adjustments(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 entry_type TEXT NOT NULL CHECK(entry_type IN ('other_income','refund')),
 category TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
 reference TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
 created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_finance_adjustments_type ON finance_adjustments(entry_type,created_at);

CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL, username TEXT NOT NULL COLLATE NOCASE UNIQUE, protocol TEXT NOT NULL, inbound_id INTEGER NOT NULL, panel_identity TEXT NOT NULL, credential_enc TEXT NOT NULL, email TEXT NOT NULL UNIQUE, volume_gb INTEGER NOT NULL, expiry_ms INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'active', order_id INTEGER, transport TEXT NOT NULL DEFAULT 'udp', created_at TEXT DEFAULT CURRENT_TIMESTAMP, representative_id INTEGER);
CREATE TABLE IF NOT EXISTS test_claims(telegram_id INTEGER PRIMARY KEY, claimed_at TEXT DEFAULT CURRENT_TIMESTAMP, account_id INTEGER);
CREATE TABLE IF NOT EXISTS dynamic_services(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, protocol TEXT NOT NULL, inbound_id INTEGER NOT NULL DEFAULT 0, months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 36), rate INTEGER NOT NULL CHECK(rate BETWEEN 1 AND 100000000), min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb BETWEEN 1 AND 10000), max_gb INTEGER NOT NULL DEFAULT 1000 CHECK(max_gb = 0 OR max_gb BETWEEN min_gb AND 10000), enabled INTEGER NOT NULL DEFAULT 1, transport TEXT NOT NULL DEFAULT 'udp', description TEXT NOT NULL DEFAULT '', show_description INTEGER NOT NULL DEFAULT 1 CHECK(show_description IN (0,1)), discount_from_gb INTEGER NOT NULL DEFAULT 0, discount_rate INTEGER NOT NULL DEFAULT 0, sort_order INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS support_messages(
 id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL, message TEXT NOT NULL,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP, status TEXT NOT NULL DEFAULT 'open',
 priority TEXT NOT NULL DEFAULT 'normal', category TEXT NOT NULL DEFAULT 'general',
 assigned_to TEXT NOT NULL DEFAULT '', admin_reply TEXT, replied_at TEXT,
 sla_due_at TEXT, first_response_at TEXT, closed_at TEXT,
 satisfaction_score INTEGER, satisfaction_comment TEXT,
 satisfaction_requested_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS support_replies(
 id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL,
 actor_type TEXT NOT NULL CHECK(actor_type IN ('customer','admin','system')),
 actor_id TEXT NOT NULL DEFAULT '', message TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_support_replies_ticket ON support_replies(ticket_id,id);
CREATE TABLE IF NOT EXISTS support_macros(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
 body TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS customer_portal_tokens(token_hash TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_customer_portal_user ON customer_portal_tokens(telegram_id);
CREATE TABLE IF NOT EXISTS promotion_codes(
 code TEXT PRIMARY KEY COLLATE NOCASE, discount_type TEXT NOT NULL CHECK(discount_type IN ('percent','fixed')),
 discount_value INTEGER NOT NULL CHECK(discount_value>0), max_uses INTEGER, starts_at TEXT, ends_at TEXT,
 enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS promotion_redemptions(
 id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL COLLATE NOCASE,
 telegram_id INTEGER NOT NULL, order_id INTEGER NOT NULL UNIQUE,
 discount_amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'reserved',
 created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(code,telegram_id));
CREATE INDEX IF NOT EXISTS idx_promotion_redemptions_code ON promotion_redemptions(code,status);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customer_referral_codes(telegram_id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE COLLATE NOCASE, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS customer_referrals(invited_telegram_id INTEGER PRIMARY KEY, referrer_telegram_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', reward_amount INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP, rewarded_at TEXT);
CREATE TABLE IF NOT EXISTS customer_wallets(telegram_id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS customer_wallet_ledger(id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL, amount INTEGER NOT NULL, reason TEXT NOT NULL, referral_user_id INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(reason,referral_user_id));
CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(telegram_id);
CREATE TABLE IF NOT EXISTS representative_telegram_bots(
 representative_id INTEGER PRIMARY KEY,
 bot_id INTEGER NOT NULL UNIQUE,
 bot_username TEXT NOT NULL,
 token_enc TEXT NOT NULL,
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 connected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS representative_plans(
 id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
 name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
 protocol TEXT NOT NULL, inbound_id INTEGER NOT NULL,
 volume_gb INTEGER NOT NULL CHECK(volume_gb>=0),
 months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 120),
 min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb>=1), max_gb INTEGER NOT NULL DEFAULT 10000 CHECK(max_gb=0 OR max_gb>=min_gb),
 pricing_mode TEXT NOT NULL CHECK(pricing_mode IN ('fixed','per_gb')),
 price INTEGER NOT NULL CHECK(price>0),
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, sort_order INTEGER NOT NULL DEFAULT 0,
 UNIQUE(representative_id,name COLLATE NOCASE));
CREATE INDEX IF NOT EXISTS idx_rep_plans_catalog
 ON representative_plans(representative_id,enabled,id);
CREATE TABLE IF NOT EXISTS representative_payment_methods(
 id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
 method_type TEXT NOT NULL DEFAULT 'card' CHECK(method_type IN ('card')),
 label TEXT NOT NULL DEFAULT 'کارت بانکی',
 card_number TEXT NOT NULL, cardholder TEXT NOT NULL,
 instructions TEXT NOT NULL DEFAULT '',
 active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_rep_payment_methods_rep
 ON representative_payment_methods(representative_id,id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_rep_payment_methods_one_active
 ON representative_payment_methods(representative_id) WHERE active=1;
CREATE TABLE IF NOT EXISTS representative_contract_plans(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
 description TEXT NOT NULL DEFAULT '', plan_type TEXT NOT NULL CHECK(plan_type IN ('monthly','per_account','volume')),
 duration_months INTEGER NOT NULL DEFAULT 1 CHECK(duration_months BETWEEN 1 AND 120),
 price INTEGER NOT NULL DEFAULT 0 CHECK(price>=0),
 price_per_account INTEGER NOT NULL DEFAULT 0 CHECK(price_per_account>=0),
 min_accounts INTEGER NOT NULL DEFAULT 1 CHECK(min_accounts>=1),
 max_accounts INTEGER NOT NULL DEFAULT 1 CHECK(max_accounts=0 OR max_accounts>=min_accounts),
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS representative_contracts(
 id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
 plan_id INTEGER NOT NULL, quantity INTEGER NOT NULL DEFAULT 1,
 amount INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'active'
 CHECK(status IN ('active','suspended','cancelled','expired')),
 starts_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,expires_at TEXT NOT NULL,
 assigned_by TEXT NOT NULL DEFAULT '',note TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_rep_contracts_rep_status
 ON representative_contracts(representative_id,status,expires_at);
CREATE TABLE IF NOT EXISTS representative_applications(
 id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL,
 full_name TEXT NOT NULL, contact TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
 representative_id INTEGER, reviewed_by TEXT NOT NULL DEFAULT '',
 contract_plan_id INTEGER, requested_quantity INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reviewed_at TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS idx_rep_application_pending_user
 ON representative_applications(telegram_id) WHERE status='pending';
CREATE TABLE IF NOT EXISTS representative_crypto_methods(
 id INTEGER PRIMARY KEY AUTOINCREMENT,representative_id INTEGER NOT NULL,
 label TEXT NOT NULL DEFAULT '',asset TEXT NOT NULL,network TEXT NOT NULL,
 wallet_address TEXT NOT NULL,token_contract TEXT NOT NULL DEFAULT '',
 toman_per_coin TEXT NOT NULL,decimals INTEGER NOT NULL,confirmations INTEGER NOT NULL DEFAULT 1,
 active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS representative_crypto_payments(
 id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER NOT NULL UNIQUE,
 representative_id INTEGER NOT NULL,method_id INTEGER NOT NULL,txid TEXT NOT NULL UNIQUE,
 expected_amount TEXT NOT NULL,verified_amount TEXT NOT NULL DEFAULT '',
 confirmations INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL DEFAULT 'submitted'
 CHECK(status IN ('submitted','verified','paid','rejected')),
 reviewed_by TEXT NOT NULL DEFAULT '',reviewed_at TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_rep_crypto_payments_rep
 ON representative_crypto_payments(representative_id,status,id DESC);
'''
@asynccontextmanager
async def connect(path):
 db=await aiosqlite.connect(path)
 db.row_factory=aiosqlite.Row
 await db.execute('PRAGMA foreign_keys=ON')
 await db.execute('PRAGMA busy_timeout=5000')
 try:
  yield db
 finally:
  await db.close()

async def init_db(path,plans,inbounds=None):
 Path(path).parent.mkdir(parents=True,exist_ok=True)
 async with connect(path) as db:
  await db.executescript(SCHEMA)
  from .user_analytics import ensure_user_analytics_schema
  await ensure_user_analytics_schema(db)
  # Add independent manual display order to each sales catalog.
  for table in ('plans','dynamic_services','representative_plans'):
   cols={r['name'] for r in await (await db.execute('PRAGMA table_info('+table+')')).fetchall()}
   if 'sort_order' not in cols:
    await db.execute('ALTER TABLE '+table+' ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0')
    if table=='plans':
     rows=await (await db.execute('SELECT code FROM plans ORDER BY protocol,months,volume_gb,code')).fetchall()
     for index,row in enumerate(rows,1): await db.execute('UPDATE plans SET sort_order=? WHERE code=?',(index,row['code']))
    elif table=='dynamic_services':
     rows=await (await db.execute('SELECT code FROM dynamic_services ORDER BY protocol,months,code')).fetchall()
     for index,row in enumerate(rows,1): await db.execute('UPDATE dynamic_services SET sort_order=? WHERE code=?',(index,row['code']))
    else:
     rows=await (await db.execute('SELECT id FROM representative_plans ORDER BY representative_id,id')).fetchall()
     for index,row in enumerate(rows,1): await db.execute('UPDATE representative_plans SET sort_order=? WHERE id=?',(index,row['id']))
  await db.executescript("""
   CREATE TRIGGER IF NOT EXISTS trg_plans_order_append AFTER INSERT ON plans
   WHEN NEW.sort_order=0 BEGIN
    UPDATE plans SET sort_order=COALESCE((SELECT MAX(sort_order) FROM plans WHERE code<>NEW.code),0)+1 WHERE code=NEW.code;
   END;
   CREATE TRIGGER IF NOT EXISTS trg_dynamic_services_order_append AFTER INSERT ON dynamic_services
   WHEN NEW.sort_order=0 BEGIN
    UPDATE dynamic_services SET sort_order=COALESCE((SELECT MAX(sort_order) FROM dynamic_services WHERE code<>NEW.code),0)+1 WHERE code=NEW.code;
   END;
   CREATE TRIGGER IF NOT EXISTS trg_representative_plans_order_append AFTER INSERT ON representative_plans
   WHEN NEW.sort_order=0 BEGIN
    UPDATE representative_plans SET sort_order=COALESCE((SELECT MAX(sort_order) FROM representative_plans WHERE representative_id=NEW.representative_id AND id<>NEW.id),0)+1 WHERE id=NEW.id;
   END;
  """)
  for table in ('plans','dynamic_services','representative_plans'):
   cols={r['name'] for r in await (await db.execute('PRAGMA table_info('+table+')')).fetchall()}
   if 'show_description' not in cols:
    await db.execute('ALTER TABLE '+table+' ADD COLUMN show_description INTEGER NOT NULL DEFAULT 1 CHECK(show_description IN (0,1))')
  rep_plan_sql_row=await (await db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='representative_plans'")).fetchone()
  rep_plan_sql="".join(str(rep_plan_sql_row[0] if rep_plan_sql_row else "").split()).lower()
  rep_plan_cols={r['name'] for r in await (await db.execute("PRAGMA table_info(representative_plans)")).fetchall()}
  if "description" not in rep_plan_cols:
   await db.execute("ALTER TABLE representative_plans ADD COLUMN description TEXT NOT NULL DEFAULT ''")
  if "min_gb" not in rep_plan_cols:
   await db.execute("ALTER TABLE representative_plans ADD COLUMN min_gb INTEGER NOT NULL DEFAULT 1")
  if "max_gb" not in rep_plan_cols:
   await db.execute("ALTER TABLE representative_plans ADD COLUMN max_gb INTEGER NOT NULL DEFAULT 10000")
  if rep_plan_sql and "max_gb=0or" not in rep_plan_sql:
   rep_plan_cols={r['name'] for r in await (await db.execute("PRAGMA table_info(representative_plans)")).fetchall()}
   await db.execute("ALTER TABLE representative_plans RENAME TO representative_plans_legacy")
   await db.execute("""CREATE TABLE representative_plans(
    id INTEGER PRIMARY KEY AUTOINCREMENT,representative_id INTEGER NOT NULL,
    name TEXT NOT NULL,description TEXT NOT NULL DEFAULT '',show_description INTEGER NOT NULL DEFAULT 1 CHECK(show_description IN (0,1)),protocol TEXT NOT NULL,inbound_id INTEGER NOT NULL,
    volume_gb INTEGER NOT NULL CHECK(volume_gb>=0),months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 120),
    min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb>=1),max_gb INTEGER NOT NULL DEFAULT 10000 CHECK(max_gb=0 OR max_gb>=min_gb),
    pricing_mode TEXT NOT NULL CHECK(pricing_mode IN ('fixed','per_gb')),price INTEGER NOT NULL CHECK(price>0),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(representative_id,name COLLATE NOCASE))""")
   copy_columns=("id","representative_id","name","description","show_description","protocol","inbound_id","volume_gb","months",
                 "min_gb","max_gb","pricing_mode","price","enabled","created_at","updated_at")
   defaults={"description":"''","show_description":"1","min_gb":"1","max_gb":"10000","enabled":"1",
             "created_at":"CURRENT_TIMESTAMP","updated_at":"CURRENT_TIMESTAMP"}
   select_expr=[column if column in rep_plan_cols else defaults[column] for column in copy_columns]
   await db.execute("INSERT INTO representative_plans ("+",".join(copy_columns)+") SELECT "+",".join(select_expr)+" FROM representative_plans_legacy")
   await db.execute("DROP TABLE representative_plans_legacy")
   await db.execute("CREATE INDEX IF NOT EXISTS idx_rep_plans_catalog ON representative_plans(representative_id,enabled,id)")
  # Recreate the representative ordering column after legacy table rebuilds.
  rep_order_cols={r['name'] for r in await (await db.execute('PRAGMA table_info(representative_plans)')).fetchall()}
  if 'sort_order' not in rep_order_cols:
   await db.execute('ALTER TABLE representative_plans ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0')
   rows=await (await db.execute('SELECT id FROM representative_plans ORDER BY representative_id,id')).fetchall()
   for index,row in enumerate(rows,1): await db.execute('UPDATE representative_plans SET sort_order=? WHERE id=?',(index,row['id']))
  await db.executescript("""
   CREATE TRIGGER IF NOT EXISTS trg_representative_plans_order_append AFTER INSERT ON representative_plans
   WHEN NEW.sort_order=0 BEGIN
    UPDATE representative_plans SET sort_order=COALESCE((SELECT MAX(sort_order) FROM representative_plans WHERE representative_id=NEW.representative_id AND id<>NEW.id),0)+1 WHERE id=NEW.id;
   END;
  """)
  # Expand legacy representative contract plans to include volume contracts.
  contract_sql_row = await (await db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='representative_contract_plans'")).fetchone()
  contract_sql = "".join(str(contract_sql_row[0] if contract_sql_row else "").split()).lower()
  if contract_sql and ("'volume'" not in contract_sql or "max_accounts=0ormax_accounts>=min_accounts" not in contract_sql):
   legacy_columns = {r['name'] for r in await (await db.execute("PRAGMA table_info(representative_contract_plans)")).fetchall()}
   await db.execute("ALTER TABLE representative_contract_plans RENAME TO representative_contract_plans_legacy")
   await db.execute("""CREATE TABLE representative_contract_plans(
    id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',plan_type TEXT NOT NULL CHECK(plan_type IN ('monthly','per_account','volume')),
    duration_months INTEGER NOT NULL DEFAULT 1 CHECK(duration_months BETWEEN 1 AND 120),
    price INTEGER NOT NULL DEFAULT 0 CHECK(price>=0),price_per_account INTEGER NOT NULL DEFAULT 0 CHECK(price_per_account>=0),
    min_accounts INTEGER NOT NULL DEFAULT 1 CHECK(min_accounts>=1),max_accounts INTEGER NOT NULL DEFAULT 1 CHECK(max_accounts=0 OR max_accounts>=min_accounts),
    price_per_gb_month INTEGER NOT NULL DEFAULT 0 CHECK(price_per_gb_month>=0),
    min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb>=1),max_gb INTEGER NOT NULL DEFAULT 0 CHECK(max_gb=0 OR max_gb>=min_gb),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
   copy_columns=("id","name","description","plan_type","duration_months","price","price_per_account",
                 "min_accounts","max_accounts","price_per_gb_month","min_gb","max_gb","enabled","created_at","updated_at")
   defaults={"description":"''","duration_months":"1","price":"0","price_per_account":"0",
             "min_accounts":"1","max_accounts":"1","price_per_gb_month":"0","min_gb":"1",
             "max_gb":"0","enabled":"1","created_at":"CURRENT_TIMESTAMP","updated_at":"CURRENT_TIMESTAMP"}
   select_expr=[column if column in legacy_columns else defaults[column] for column in copy_columns]
   await db.execute("INSERT INTO representative_contract_plans ("+",".join(copy_columns)+") SELECT "+",".join(select_expr)+" FROM representative_contract_plans_legacy")
   await db.execute("DROP TABLE representative_contract_plans_legacy")
  # Additive migration: preserve existing volume services and their order history.
  service_cols={r['name'] for r in await (await db.execute('PRAGMA table_info(dynamic_services)')).fetchall()}
  if 'inbound_id' not in service_cols:
   await db.execute("ALTER TABLE dynamic_services ADD COLUMN inbound_id INTEGER NOT NULL DEFAULT 0")
  if 'transport' not in service_cols:
   await db.execute("ALTER TABLE dynamic_services ADD COLUMN transport TEXT NOT NULL DEFAULT 'udp'")
  if 'description' not in service_cols:
   await db.execute("ALTER TABLE dynamic_services ADD COLUMN description TEXT NOT NULL DEFAULT ''")
  if 'discount_from_gb' not in service_cols:
   await db.execute("ALTER TABLE dynamic_services ADD COLUMN discount_from_gb INTEGER NOT NULL DEFAULT 0")
  if 'discount_rate' not in service_cols:
   await db.execute("ALTER TABLE dynamic_services ADD COLUMN discount_rate INTEGER NOT NULL DEFAULT 0")
  dynamic_sql_row=await (await db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='dynamic_services'")).fetchone()
  dynamic_sql="".join(str(dynamic_sql_row[0] if dynamic_sql_row else "").split()).lower()
  if dynamic_sql and "max_gb=0or" not in dynamic_sql:
   await db.execute("ALTER TABLE dynamic_services RENAME TO dynamic_services_legacy")
   await db.execute("""CREATE TABLE dynamic_services(
    id INTEGER PRIMARY KEY AUTOINCREMENT,code TEXT NOT NULL UNIQUE,protocol TEXT NOT NULL,
    inbound_id INTEGER NOT NULL DEFAULT 0,months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 36),
    rate INTEGER NOT NULL CHECK(rate BETWEEN 1 AND 100000000),min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb BETWEEN 1 AND 10000),
    max_gb INTEGER NOT NULL DEFAULT 1000 CHECK(max_gb=0 OR max_gb BETWEEN min_gb AND 10000),
    enabled INTEGER NOT NULL DEFAULT 1,transport TEXT NOT NULL DEFAULT 'udp',description TEXT NOT NULL DEFAULT '')""")
   await db.execute("""INSERT INTO dynamic_services
    (id,code,protocol,inbound_id,months,rate,min_gb,max_gb,enabled,transport,description)
    SELECT id,code,protocol,inbound_id,months,rate,min_gb,max_gb,enabled,transport,description
    FROM dynamic_services_legacy""")
   await db.execute("DROP TABLE dynamic_services_legacy")
  # The legacy-table rebuild above can replace the table; ensure tier columns exist afterwards.
  service_cols={r['name'] for r in await (await db.execute('PRAGMA table_info(dynamic_services)')).fetchall()}
  if 'discount_from_gb' not in service_cols:
   await db.execute("ALTER TABLE dynamic_services ADD COLUMN discount_from_gb INTEGER NOT NULL DEFAULT 0")
  if 'discount_rate' not in service_cols:
   await db.execute("ALTER TABLE dynamic_services ADD COLUMN discount_rate INTEGER NOT NULL DEFAULT 0")
  await db.execute("UPDATE dynamic_services SET discount_from_gb=50,discount_rate=7500 WHERE rate=10000 AND discount_from_gb=0 AND discount_rate=0")
  service_order_cols={r['name'] for r in await (await db.execute('PRAGMA table_info(dynamic_services)')).fetchall()}
  if 'sort_order' not in service_order_cols:
   await db.execute('ALTER TABLE dynamic_services ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0')
   rows=await (await db.execute('SELECT code FROM dynamic_services ORDER BY protocol,months,code')).fetchall()
   for index,row in enumerate(rows,1): await db.execute('UPDATE dynamic_services SET sort_order=? WHERE code=?',(index,row['code']))
  await db.executescript("""
   CREATE TRIGGER IF NOT EXISTS trg_dynamic_services_order_append AFTER INSERT ON dynamic_services
   WHEN NEW.sort_order=0 BEGIN
    UPDATE dynamic_services SET sort_order=COALESCE((SELECT MAX(sort_order) FROM dynamic_services WHERE code<>NEW.code),0)+1 WHERE code=NEW.code;
   END;
  """)
  if inbounds:
   for proto,iid in inbounds.items():
    if proto in ('vless','l2tp') and int(iid)>0:
     await db.execute("UPDATE dynamic_services SET inbound_id=? WHERE protocol=? AND inbound_id=0",(int(iid),proto))
  # Additive multi-VPN-UI migration: old rows remain attached to the legacy configured panel (NULL).
  await db.execute("""CREATE TABLE IF NOT EXISTS vpnui_panels(
   id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL UNIQUE COLLATE NOCASE,
   base_url TEXT NOT NULL,username TEXT NOT NULL,password_enc TEXT NOT NULL,
   verify_tls INTEGER NOT NULL DEFAULT 1,enabled INTEGER NOT NULL DEFAULT 1,
   inbound_ids_json TEXT NOT NULL DEFAULT '[]',
   created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
  await db.execute("CREATE INDEX IF NOT EXISTS idx_vpnui_panels_enabled ON vpnui_panels(enabled,id)")
  for table in ('orders','accounts'):
   existing={r['name'] for r in await (await db.execute('PRAGMA table_info('+table+')')).fetchall()}
   if 'panel_id' not in existing:
    await db.execute('ALTER TABLE '+table+' ADD COLUMN panel_id INTEGER')
  order_cols={r['name'] for r in await (await db.execute('PRAGMA table_info(orders)')).fetchall()}
  for col,definition in (("order_type","TEXT NOT NULL DEFAULT 'sale'"),("topup_gb","INTEGER NOT NULL DEFAULT 0"),("price_per_gb","INTEGER NOT NULL DEFAULT 0")):
   if col not in order_cols:
    await db.execute('ALTER TABLE orders ADD COLUMN '+col+' '+definition)
  # Additive migrations for representative self-service plans and applications.
  for table, definitions in (
   ('representative_plans', (('min_gb','INTEGER NOT NULL DEFAULT 1'),('max_gb','INTEGER NOT NULL DEFAULT 10000'))),
   ('representative_applications', (('contract_plan_id','INTEGER'),('requested_quantity','INTEGER NOT NULL DEFAULT 1'))),
  ):
   cols={r['name'] for r in await (await db.execute('PRAGMA table_info('+table+')')).fetchall()}
   for col,definition in definitions:
    if col not in cols: await db.execute('ALTER TABLE '+table+' ADD COLUMN '+col+' '+definition)
  await db.execute("UPDATE representative_plans SET min_gb=CASE WHEN pricing_mode='fixed' THEN MAX(1,volume_gb) ELSE 1 END WHERE min_gb=1")
  await db.execute("UPDATE representative_plans SET max_gb=CASE WHEN pricing_mode='fixed' THEN MAX(1,volume_gb) ELSE 10000 END WHERE max_gb=10000")
  # Representative tables are local to this installation; no fixed server IDs.
  await db.execute("""CREATE TABLE IF NOT EXISTS representatives(
   id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
   password_hash TEXT NOT NULL, display_name TEXT NOT NULL, brand_name TEXT NOT NULL DEFAULT '', support_contact TEXT NOT NULL DEFAULT '', welcome_message TEXT NOT NULL DEFAULT '', telegram_id INTEGER, referral_code TEXT NOT NULL UNIQUE,
   active INTEGER NOT NULL DEFAULT 1, permissions_json TEXT NOT NULL DEFAULT '{}',
   allowed_protocols_json TEXT NOT NULL DEFAULT '[]', allowed_inbounds_json TEXT NOT NULL DEFAULT '[]',
   price_rules_json TEXT NOT NULL DEFAULT '{}', max_customers INTEGER, max_active_accounts INTEGER,
   daily_sales_limit INTEGER, monthly_sales_limit INTEGER,
   daily_sales_amount_limit INTEGER, monthly_sales_amount_limit INTEGER,
   max_pending_orders INTEGER, max_order_amount INTEGER,
   max_total_accounts INTEGER, max_total_volume_gb INTEGER, daily_volume_limit_gb INTEGER,
   monthly_volume_limit_gb INTEGER, max_actual_usage_gb INTEGER,
   wallet_balance INTEGER NOT NULL DEFAULT 0,
   credit_limit INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
   updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
  await db.execute("""CREATE TABLE IF NOT EXISTS representative_audit(
   id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER, actor_type TEXT NOT NULL,
   actor_id TEXT, action TEXT NOT NULL, entity_type TEXT, entity_id TEXT,
   detail TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
  repcols={r['name'] for r in await (await db.execute('PRAGMA table_info(representatives)')).fetchall()}
  for col,definition in (('brand_name',"TEXT NOT NULL DEFAULT ''"),('support_contact',"TEXT NOT NULL DEFAULT ''"),('welcome_message',"TEXT NOT NULL DEFAULT ''"),('telegram_id','INTEGER'),('daily_sales_amount_limit','INTEGER'),('monthly_sales_amount_limit','INTEGER'),('max_pending_orders','INTEGER'),('max_order_amount','INTEGER'),('max_total_accounts','INTEGER'),('max_total_volume_gb','INTEGER'),('daily_volume_limit_gb','INTEGER'),('monthly_volume_limit_gb','INTEGER'),('max_actual_usage_gb','INTEGER')):
   if col not in repcols: await db.execute('ALTER TABLE representatives ADD COLUMN '+col+' '+definition)
  await db.execute("""CREATE TABLE IF NOT EXISTS representative_ledger(
   id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
   order_id INTEGER NOT NULL UNIQUE, base_amount INTEGER NOT NULL DEFAULT 0,
   sale_amount INTEGER NOT NULL DEFAULT 0, profit INTEGER NOT NULL DEFAULT 0,
   status TEXT NOT NULL DEFAULT 'paid', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
  for table in ('users','orders','accounts'):
   cols={r['name'] for r in await (await db.execute('PRAGMA table_info('+table+')')).fetchall()}
   if 'representative_id' not in cols:
    await db.execute('ALTER TABLE '+table+' ADD COLUMN representative_id INTEGER')
  await db.execute('CREATE INDEX IF NOT EXISTS idx_users_representative ON users(representative_id)')
  await db.execute('CREATE INDEX IF NOT EXISTS idx_orders_representative ON orders(representative_id)')
  await db.execute('CREATE INDEX IF NOT EXISTS idx_accounts_representative ON accounts(representative_id)')
  await db.execute("""CREATE TABLE IF NOT EXISTS representative_price_rules(
   id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
   scope_type TEXT NOT NULL CHECK(scope_type IN ('plan','protocol','inbound')),
   scope_key TEXT NOT NULL COLLATE NOCASE, price INTEGER NOT NULL CHECK(price>0),
   enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
   updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
   UNIQUE(representative_id,scope_type,scope_key))""")
  await db.execute('CREATE INDEX IF NOT EXISTS idx_rep_price_rules_lookup ON representative_price_rules(representative_id,scope_type,scope_key,enabled)')


  # Auditable representative wallet and settlement ledger.
  repcols={r['name'] for r in await (await db.execute('PRAGMA table_info(representatives)')).fetchall()}
  if 'commission_percent' not in repcols:
   await db.execute("ALTER TABLE representatives ADD COLUMN commission_percent REAL NOT NULL DEFAULT 0")
  await db.execute("""CREATE TABLE IF NOT EXISTS representative_finance_ledger(
   id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
   entry_type TEXT NOT NULL CHECK(entry_type IN ('opening_balance','commission','admin_credit','admin_debit','settlement')),
   amount INTEGER NOT NULL CHECK(amount != 0), order_id INTEGER, settlement_id INTEGER,
   entry_key TEXT NOT NULL UNIQUE, description TEXT NOT NULL DEFAULT '',
   actor TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
  await db.execute("""CREATE TABLE IF NOT EXISTS representative_settlements(
   id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
   amount INTEGER NOT NULL CHECK(amount > 0),
   status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','rejected')),
   note TEXT NOT NULL DEFAULT '', admin_note TEXT NOT NULL DEFAULT '',
   processed_by TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
   processed_at TEXT)""")
  await db.execute('CREATE INDEX IF NOT EXISTS idx_rep_finance_ledger_rep ON representative_finance_ledger(representative_id,id DESC)')
  await db.execute('CREATE INDEX IF NOT EXISTS idx_rep_settlements_status ON representative_settlements(status,id DESC)')
  legacy=await (await db.execute('SELECT id,wallet_balance FROM representatives WHERE wallet_balance != 0')).fetchall()
  for rep in legacy:
   await db.execute("""INSERT OR IGNORE INTO representative_finance_ledger
    (representative_id,entry_type,amount,entry_key,description,actor)
    VALUES(?,'opening_balance',?,?,'موجودی اولیه منتقل‌شده از نسخه قبلی','migration')""",
    (int(rep['id']),int(rep['wallet_balance']),"opening:"+str(int(rep['id']))))

  pcols={r['name'] for r in await (await db.execute('PRAGMA table_info(plans)')).fetchall()}
  if pcols and 'inbound_id' not in pcols:
   await db.execute('ALTER TABLE plans ADD COLUMN inbound_id INTEGER NOT NULL DEFAULT 0')
  if pcols and 'transport' not in pcols:
   await db.execute("ALTER TABLE plans ADD COLUMN transport TEXT NOT NULL DEFAULT 'udp'")
  if pcols and 'description' not in pcols:
   await db.execute("ALTER TABLE plans ADD COLUMN description TEXT NOT NULL DEFAULT ''")
  supportcols={r['name'] for r in await (await db.execute('PRAGMA table_info(support_messages)')).fetchall()}
  for col,definition in (
   ('status',"TEXT NOT NULL DEFAULT 'open'"),('priority',"TEXT NOT NULL DEFAULT 'normal'"),
   ('category',"TEXT NOT NULL DEFAULT 'general'"),('assigned_to',"TEXT NOT NULL DEFAULT ''"),
   ('admin_reply','TEXT'),('replied_at','TEXT'),('sla_due_at','TEXT'),
   ('first_response_at','TEXT'),('closed_at','TEXT'),('satisfaction_score','INTEGER'),
   ('satisfaction_comment','TEXT'),('satisfaction_requested_at','TEXT'),('updated_at','TEXT')
  ):
   if col not in supportcols: await db.execute(f'ALTER TABLE support_messages ADD COLUMN {col} {definition}')
  ocols={r['name'] for r in await (await db.execute('PRAGMA table_info(orders)')).fetchall()}
  if ocols and 'representative_plan_id' not in ocols:
   await db.execute('ALTER TABLE orders ADD COLUMN representative_plan_id INTEGER')
  if ocols and 'base_amount' not in ocols:
   await db.execute('ALTER TABLE orders ADD COLUMN base_amount INTEGER NOT NULL DEFAULT 0')
  if ocols and 'transport' not in ocols:
   await db.execute("ALTER TABLE orders ADD COLUMN transport TEXT NOT NULL DEFAULT 'udp'")
  if ocols and 'paid_at' not in ocols:
   await db.execute("ALTER TABLE orders ADD COLUMN paid_at TEXT")
  await db.execute("""UPDATE orders SET paid_at=COALESCE(paid_at,updated_at,created_at)
   WHERE status='paid' AND paid_at IS NULL""")
  await db.execute("""INSERT OR IGNORE INTO payment_reconciliations
   (order_id,telegram_id,amount,method,reference,receipt_file_id,status,reconciled_by,reconciled_at)
   SELECT id,telegram_id,amount,'legacy_import','',receipt_file_id,
    CASE WHEN receipt_file_id IS NULL THEN 'needs_review' ELSE 'matched' END,
    'migration',COALESCE(paid_at,updated_at,created_at)
   FROM orders WHERE status='paid' AND amount>0""")
  acols={r['name'] for r in await (await db.execute('PRAGMA table_info(accounts)')).fetchall()}
  if acols and 'transport' not in acols:
   await db.execute("ALTER TABLE accounts ADD COLUMN transport TEXT NOT NULL DEFAULT 'udp'")
  # Migrate legacy dynamic services to retain the selected Inbound per service.
  dcols={r['name'] for r in await (await db.execute('PRAGMA table_info(dynamic_services)')).fetchall()}
  if dcols and 'transport' not in dcols:
   await db.execute("ALTER TABLE dynamic_services ADD COLUMN transport TEXT NOT NULL DEFAULT 'udp'")
  if dcols and 'inbound_id' not in dcols:
   await db.execute('ALTER TABLE dynamic_services RENAME TO dynamic_services_legacy')
   await db.execute("CREATE TABLE dynamic_services(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, protocol TEXT NOT NULL, inbound_id INTEGER NOT NULL DEFAULT 0, months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 36), rate INTEGER NOT NULL CHECK(rate BETWEEN 1 AND 100000000), min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb BETWEEN 1 AND 10000), max_gb INTEGER NOT NULL DEFAULT 1000 CHECK(max_gb = 0 OR max_gb BETWEEN min_gb AND 10000), enabled INTEGER NOT NULL DEFAULT 1, transport TEXT NOT NULL DEFAULT 'udp')")
   await db.execute('INSERT INTO dynamic_services(id,code,protocol,inbound_id,months,rate,min_gb,max_gb,enabled) SELECT id,code,protocol,0,months,rate,min_gb,max_gb,enabled FROM dynamic_services_legacy')
   await db.execute('DROP TABLE dynamic_services_legacy')
  if inbounds:
   for proto,iid in inbounds.items():
    if proto in ('vless','l2tp') and int(iid)>0:
     await db.execute('UPDATE dynamic_services SET inbound_id=? WHERE protocol=? AND inbound_id=0',(int(iid),proto))
     await db.execute('UPDATE plans SET inbound_id=? WHERE protocol=? AND inbound_id=0',(int(iid),proto))
  cols={r['name'] for r in await (await db.execute('PRAGMA table_info(orders)')).fetchall()}
  if 'renewal_account_id' not in cols:
   await db.execute('ALTER TABLE orders ADD COLUMN renewal_account_id INTEGER')
  if 'representative_plan_id' not in cols:
   await db.execute('ALTER TABLE orders ADD COLUMN representative_plan_id INTEGER')
  plan_cols={r['name'] for r in await (await db.execute('PRAGMA table_info(plans)')).fetchall()}
  if 'catalog_owner_representative_id' not in plan_cols:
   await db.execute('ALTER TABLE plans ADD COLUMN catalog_owner_representative_id INTEGER')
  await db.execute("""UPDATE plans AS p SET catalog_owner_representative_id=(
    SELECT COALESCE(ro.representative_id,ru.representative_id) FROM orders ro
    LEFT JOIN users ru ON ru.telegram_id=ro.telegram_id WHERE ro.plan_code=p.code
    AND (ro.representative_id IS NOT NULL OR ro.representative_plan_id IS NOT NULL OR ru.representative_id IS NOT NULL OR EXISTS (SELECT 1 FROM accounts ra WHERE ra.order_id=ro.id AND ra.representative_id IS NOT NULL))
    ORDER BY ro.id DESC LIMIT 1) WHERE p.catalog_owner_representative_id IS NULL
    AND EXISTS(SELECT 1 FROM orders ro LEFT JOIN users ru ON ru.telegram_id=ro.telegram_id
      WHERE ro.plan_code=p.code AND (ro.representative_id IS NOT NULL OR ro.representative_plan_id IS NOT NULL OR ru.representative_id IS NOT NULL OR EXISTS (SELECT 1 FROM accounts ra WHERE ra.order_id=ro.id AND ra.representative_id IS NOT NULL)))
    AND NOT EXISTS(SELECT 1 FROM orders mo LEFT JOIN users mu ON mu.telegram_id=mo.telegram_id
      WHERE mo.plan_code=p.code AND mo.representative_id IS NULL AND mo.representative_plan_id IS NULL AND mu.representative_id IS NULL AND NOT EXISTS (SELECT 1 FROM accounts ma WHERE ma.order_id=mo.id AND ma.representative_id IS NOT NULL))""")
  cur=await db.execute('SELECT COUNT(*) n FROM plans'); n=(await cur.fetchone())['n']
  if not n:
   for p in plans:
    if p.get('protocol') in SUPPORTED_PROTOCOLS and int(p.get('months',0))>0 and int(p.get('volume_gb',-1))>=0:
     await db.execute('INSERT OR IGNORE INTO plans(code,protocol,inbound_id,volume_gb,months,price) VALUES(?,?,?,?,?,?)',(p['code'],p['protocol'],int((inbounds or {}).get(p['protocol'],0)),int(p['volume_gb']),int(p['months']),int(p['price'])))
  await db.commit()
async def save_user(path,user,referral_code=None,customer_referral_code=None):
 async with connect(path) as db:
  await db.execute('''INSERT INTO users(telegram_id,username,first_name,last_name,first_seen,last_seen) VALUES(?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) ON CONFLICT(telegram_id) DO UPDATE SET username=excluded.username,first_name=excluded.first_name,last_name=excluded.last_name,last_seen=CURRENT_TIMESTAMP''',(user.id,user.username,getattr(user,'first_name',None),getattr(user,'last_name',None)))
  # First valid referral is immutable; only an explicit admin transfer may change it.
  if referral_code:
   await db.execute("""UPDATE users SET representative_id=(
    SELECT id FROM representatives WHERE referral_code=? AND active=1
   ) WHERE telegram_id=? AND representative_id IS NULL
   AND EXISTS(SELECT 1 FROM representatives r WHERE r.referral_code=? AND r.active=1
    AND (r.max_customers IS NULL OR r.max_customers=0 OR
     (SELECT COUNT(*) FROM users WHERE representative_id=r.id)<r.max_customers))""",
   (str(referral_code)[:64],user.id,str(referral_code)[:64]))
  if customer_referral_code:
   ref=await (await db.execute("SELECT telegram_id FROM customer_referral_codes WHERE code=? COLLATE NOCASE",(str(customer_referral_code)[:32],))).fetchone()
   if ref and int(ref['telegram_id'])!=int(user.id):
    await db.execute("INSERT OR IGNORE INTO customer_referrals(invited_telegram_id,referrer_telegram_id) VALUES(?,?)",(user.id,ref['telegram_id']))
  await db.commit()
async def customer_referral_code(path,uid):
 import secrets
 async with connect(path) as db:
  row=await (await db.execute("SELECT code FROM customer_referral_codes WHERE telegram_id=?",(uid,))).fetchone()
  if row: return row['code']
  for _ in range(5):
   code=secrets.token_urlsafe(6).replace('-','A').replace('_','B').upper()[:10]
   try:
    await db.execute("INSERT INTO customer_referral_codes(telegram_id,code) VALUES(?,?)",(uid,code))
    await db.commit()
    return code
   except aiosqlite.IntegrityError:
    continue
  raise RuntimeError("ساخت کد معرفی ناموفق بود.")
async def customer_referral_stats(path,uid):
 async with connect(path) as db:
  row=await (await db.execute("SELECT COUNT(*) total,SUM(CASE WHEN status='rewarded' THEN 1 ELSE 0 END) rewarded FROM customer_referrals WHERE referrer_telegram_id=?",(uid,))).fetchone()
  wallet=await (await db.execute("SELECT balance FROM customer_wallets WHERE telegram_id=?",(uid,))).fetchone()
  earned=await (await db.execute("SELECT COALESCE(SUM(amount),0) total FROM customer_wallet_ledger WHERE telegram_id=?",(uid,))).fetchone()
  return {"total":int(row['total'] or 0),"rewarded":int(row['rewarded'] or 0),"balance":int(wallet['balance'] if wallet else 0),"earned":int(earned['total'] or 0)}
async def plans(path):
 async with connect(path) as db:
  return await (await db.execute("""SELECT p.* FROM plans p WHERE p.enabled=1
   AND p.catalog_owner_representative_id IS NULL AND (
   NOT EXISTS (SELECT 1 FROM orders ro LEFT JOIN users ru ON ru.telegram_id=ro.telegram_id
    WHERE ro.plan_code=p.code AND (ro.representative_id IS NOT NULL OR ro.representative_plan_id IS NOT NULL OR ru.representative_id IS NOT NULL OR EXISTS (SELECT 1 FROM accounts ra WHERE ra.order_id=ro.id AND ra.representative_id IS NOT NULL)))
   OR EXISTS (SELECT 1 FROM orders mo LEFT JOIN users mu ON mu.telegram_id=mo.telegram_id
    WHERE mo.plan_code=p.code AND mo.representative_id IS NULL AND mo.representative_plan_id IS NULL AND mu.representative_id IS NULL AND NOT EXISTS (SELECT 1 FROM accounts ma WHERE ma.order_id=mo.id AND ma.representative_id IS NOT NULL))
   ) ORDER BY p.sort_order,p.code""")).fetchall()
async def _representative_price(db,uid,base_amount,plan_code=None,protocol=None,inbound_id=None):
 row=await (await db.execute('SELECT representative_id FROM users WHERE telegram_id=?',(uid,))).fetchone()
 rid=row['representative_id'] if row else None
 if rid is None: return int(base_amount)
 if plan_code or protocol or inbound_id:
  override=await (await db.execute("""SELECT price FROM representative_price_rules
   WHERE representative_id=? AND enabled=1 AND (
    (scope_type='plan' AND scope_key=? COLLATE NOCASE) OR
    (scope_type='inbound' AND scope_key=?) OR
    (scope_type='protocol' AND scope_key=? COLLATE NOCASE))
   ORDER BY CASE scope_type WHEN 'plan' THEN 0 WHEN 'inbound' THEN 1 ELSE 2 END
   LIMIT 1""",(rid,str(plan_code or ''),str(int(inbound_id or 0)),str(protocol or '').lower()))).fetchone()
  if override:
   amount=int(override['price'])
   if not 0<amount<=10**12: raise ValueError('قیمت اختصاصی نماینده خارج از محدوده مجاز است.')
   return amount
 rep=await (await db.execute('SELECT price_rules_json FROM representatives WHERE id=?',(rid,))).fetchone()
 try: rules=json.loads(rep['price_rules_json'] or '{}') if rep else {}
 except (TypeError,ValueError): rules={}
 markup=float(rules.get('markup_percent',0) or 0)
 discount=float(rules.get('discount_percent',0) or 0)
 if not 0<=markup<=500 or not 0<=discount<=100:
  raise ValueError('قانون قیمت‌گذاری نماینده نامعتبر است.')
 amount=int(round(int(base_amount)*(1+markup/100)*(1-discount/100)))
 if not 0<=amount<=10**12: raise ValueError('مبلغ نهایی خارج از محدوده مجاز است.')
 return amount


async def _validate_representative_sale(db,uid,protocol,inbound_id,renewal=False,amount=0,volume_gb=0,ignore_protocol_inbound_allowlists=False):
 row=await (await db.execute('SELECT representative_id FROM users WHERE telegram_id=?',(uid,))).fetchone()
 rid=row['representative_id'] if row else None
 if rid is None: return
 rep=await (await db.execute('SELECT * FROM representatives WHERE id=?',(rid,))).fetchone()
 if not rep or not rep['active']: raise ValueError('دسترسی نمایندگی غیرفعال است.')
 try: permissions=json.loads(rep['permissions_json'] or '{}')
 except (TypeError,ValueError): permissions={}
 if permissions.get('sales') is False: raise ValueError('اجازه ثبت فروش برای این نماینده فعال نیست.')
 # Legacy representatives without a contract remain unaffected. Once a contract
 # has been assigned, at least one valid active contract is required for sales.
 await db.execute("""UPDATE representative_contracts SET status='expired',updated_at=CURRENT_TIMESTAMP
  WHERE representative_id=? AND status='active' AND julianday(expires_at)<=julianday('now')""",(rid,))
 contract_count=(await (await db.execute(
  "SELECT COUNT(*) n FROM representative_contracts WHERE representative_id=?",(rid,)
 )).fetchone())['n']
 if contract_count:
  contract=await (await db.execute("""SELECT c.quantity,p.plan_type FROM representative_contracts c
   JOIN representative_contract_plans p ON p.id=c.plan_id
   WHERE c.representative_id=? AND c.status='active' AND julianday(c.expires_at)>julianday('now')
   ORDER BY c.expires_at DESC LIMIT 1""",(rid,))).fetchone()
  if not contract: raise ValueError('اعتبار پلن نمایندگی پایان یافته یا تعلیق شده است.')
  if contract['plan_type']=='per_account' and not renewal:
   active_used=(await (await db.execute("""SELECT COUNT(*) n FROM accounts
    WHERE representative_id=? AND status='active'""",(rid,))).fetchone())['n']
   reserved=(await (await db.execute("""SELECT COUNT(*) n FROM orders
    WHERE representative_id=? AND status IN
    ('awaiting_receipt','review','processing','provisioning_unknown')""",(rid,))).fetchone())['n']
   if int(active_used)+int(reserved)>=int(contract['quantity']):
    raise ValueError('ظرفیت اکانت‌های پلن نمایندگی تکمیل شده است.')
 if not ignore_protocol_inbound_allowlists:
  try: protocols=json.loads(rep['allowed_protocols_json'] or '[]')
  except (TypeError,ValueError): protocols=[]
  try: inbounds=json.loads(rep['allowed_inbounds_json'] or '[]')
  except (TypeError,ValueError): inbounds=[]
  if protocols and normalize_protocol(protocol) not in {normalize_protocol(x) for x in protocols}:
   raise ValueError('این پروتکل در دسترسی نماینده مجاز نیست.')
  if inbounds and not (str(protocol).lower() == 'openvpn' and int(inbound_id) == 0) and int(inbound_id) not in {int(x) for x in inbounds}:
   raise ValueError('این Inbound در دسترسی نماینده مجاز نیست.')
 if rep['max_customers'] is not None and int(rep['max_customers'] or 0)>0:
  n=(await (await db.execute('SELECT COUNT(*) n FROM users WHERE representative_id=?',(rid,))).fetchone())['n']
  if n>int(rep['max_customers']): raise ValueError('سقف مشتریان نماینده تکمیل شده است.')
 if not renewal and rep['max_active_accounts'] is not None and int(rep['max_active_accounts'] or 0)>0:
  active=(await (await db.execute("SELECT COUNT(*) n FROM accounts WHERE representative_id=? AND status='active'",(rid,))).fetchone())['n']
  reserved=(await (await db.execute("SELECT COUNT(*) n FROM orders WHERE representative_id=? AND status IN ('awaiting_receipt','review','processing','provisioning_unknown') AND renewal_account_id IS NULL",(rid,))).fetchone())['n']
  if int(active)+int(reserved)>=int(rep['max_active_accounts']): raise ValueError('سقف اشتراک‌های فعال نماینده تکمیل شده است.')
 if not renewal and rep['max_total_accounts'] is not None and int(rep['max_total_accounts'] or 0)>0:
  total=(await (await db.execute("SELECT (SELECT COUNT(*) FROM accounts WHERE representative_id=?)+(SELECT COUNT(*) FROM orders WHERE representative_id=? AND renewal_account_id IS NULL AND status IN ('awaiting_receipt','review','processing','provisioning_unknown')) n",(rid,rid))).fetchone())['n']
  if int(total)>=int(rep['max_total_accounts']): raise ValueError('سقف کل تعداد اکانت‌های فروخته‌شده نماینده تکمیل شده است.')
 volume=max(0,int(volume_gb or 0))
 if rep['max_total_volume_gb'] is not None and int(rep['max_total_volume_gb'] or 0)>0 and not renewal:
  used=(await (await db.execute("SELECT COALESCE(SUM(volume_gb),0) n FROM orders WHERE representative_id=? AND renewal_account_id IS NULL AND status IN ('awaiting_receipt','review','processing','provisioning_unknown','paid')",(rid,))).fetchone())['n']
  if int(used or 0)+volume>int(rep['max_total_volume_gb']): raise ValueError('سقف کل حجم فروخته‌شده نماینده تکمیل می‌شود.')
 for field,period,label in (
  ('daily_volume_limit_gb',"date(created_at)=date('now')",'روزانه'),
  ('monthly_volume_limit_gb',"strftime('%Y-%m',created_at)=strftime('%Y-%m','now')",'ماهانه'),
 ):
  limit=rep[field]
  if limit is not None and int(limit or 0)>0 and not renewal:
   used=(await (await db.execute(f"SELECT COALESCE(SUM(volume_gb),0) n FROM orders WHERE representative_id=? AND renewal_account_id IS NULL AND {period} AND status IN ('awaiting_receipt','review','processing','provisioning_unknown','paid')",(rid,))).fetchone())['n']
   if int(used or 0)+volume>int(limit):
    raise ValueError('سقف حجم فروش '+label+' نماینده تکمیل می‌شود.')
 if rep['daily_sales_limit'] is not None and int(rep['daily_sales_limit'] or 0)>0:
  n=(await (await db.execute("""SELECT COUNT(*) n FROM orders WHERE representative_id=?
   AND date(created_at)=date('now') AND status IN ('awaiting_receipt','review','processing','paid')""",(rid,))).fetchone())['n']
  if n>=int(rep['daily_sales_limit']): raise ValueError('سقف فروش روزانه نماینده تکمیل شده است.')
 if rep['monthly_sales_limit'] is not None and int(rep['monthly_sales_limit'] or 0)>0:
  n=(await (await db.execute("""SELECT COUNT(*) n FROM orders WHERE representative_id=?
   AND strftime('%Y-%m',created_at)=strftime('%Y-%m','now')
   AND status IN ('awaiting_receipt','review','processing','paid')""",(rid,))).fetchone())['n']
  if n>=int(rep['monthly_sales_limit']): raise ValueError('سقف فروش ماهانه نماینده تکمیل شده است.')
 pending_statuses="'awaiting_receipt','review','processing','provisioning_unknown'"
 if rep['max_pending_orders'] is not None and int(rep['max_pending_orders'] or 0)>0:
  pending=(await (await db.execute(f"SELECT COUNT(*) n FROM orders WHERE representative_id=? AND status IN ({pending_statuses})",(rid,))).fetchone())['n']
  if pending>=int(rep['max_pending_orders']): raise ValueError('سقف سفارش‌های در انتظار نماینده تکمیل شده است.')
 if rep['max_order_amount'] is not None and int(rep['max_order_amount'] or 0)>0 and int(amount)>int(rep['max_order_amount']):
  raise ValueError('مبلغ سفارش از سقف مجاز این نماینده بیشتر است.')
 if int(rep['credit_limit'] or 0)>0:
  exposure=(await (await db.execute(f"SELECT COALESCE(SUM(amount),0) total FROM orders WHERE representative_id=? AND status IN ({pending_statuses})",(rid,))).fetchone())['total']
  if int(exposure or 0)+int(amount)>int(rep['credit_limit']):
   raise ValueError('سقف اعتبار باز نماینده تکمیل شده است.')
 for field,period,label in (
  ('daily_sales_amount_limit',"date(created_at)=date('now')",'روزانه'),
  ('monthly_sales_amount_limit',"strftime('%Y-%m',created_at)=strftime('%Y-%m','now')",'ماهانه'),
 ):
  limit=rep[field]
  if limit is not None and int(limit or 0)>0:
   total=(await (await db.execute(f"SELECT COALESCE(SUM(amount),0) total FROM orders WHERE representative_id=? AND {period} AND status IN ('awaiting_receipt','review','processing','paid')",(rid,))).fetchone())['total']
   if int(total or 0)+int(amount)>int(limit):
    raise ValueError('سقف مبلغ فروش '+label+' نماینده تکمیل شده است.')


async def _promotion_price(db,uid,base_amount,code):
 code=(code or '').strip().upper()
 if not code: return int(base_amount),None
 if len(code)>40: raise ValueError('کد تخفیف نامعتبر است.')
 promo=await (await db.execute("SELECT * FROM promotion_codes WHERE code=? COLLATE NOCASE AND enabled=1",(code,))).fetchone()
 if not promo: raise ValueError('کد تخفیف معتبر یا فعال نیست.')
 now=await (await db.execute("SELECT datetime('now','localtime') n")).fetchone()
 if promo['starts_at'] and promo['starts_at']>now['n']: raise ValueError('زمان شروع این کمپین نرسیده است.')
 if promo['ends_at'] and promo['ends_at']<now['n']: raise ValueError('مهلت استفاده از این کد تمام شده است.')
 existing=await (await db.execute("SELECT id,status FROM promotion_redemptions WHERE code=? COLLATE NOCASE AND telegram_id=?",(code,uid))).fetchone()
 if existing and existing['status'] in ('reserved','used'):
  raise ValueError('این کد قبلاً برای حساب شما استفاده یا رزرو شده است.')
 # A rejected order releases its reservation. Remove that released row so the
 # UNIQUE(code, telegram_id) constraint still permits this customer to retry.
 if existing and existing['status']=='released':
  await db.execute("DELETE FROM promotion_redemptions WHERE id=? AND status='released'",(existing['id'],))
 if int(promo['max_uses'] or 0)>0:
  used=(await (await db.execute("SELECT COUNT(*) n FROM promotion_redemptions WHERE code=? COLLATE NOCASE AND status IN ('reserved','used')",(code,))).fetchone())['n']
  if used>=int(promo['max_uses']): raise ValueError('ظرفیت استفاده از این کد تکمیل شده است.')
 if promo['discount_type']=='percent':
  if int(promo['discount_value'])>90: raise ValueError('درصد تخفیف خارج از محدوده است.')
  discount=int(base_amount)*int(promo['discount_value'])//100
 else: discount=min(int(base_amount),int(promo['discount_value']))
 if discount<=0: raise ValueError('این کد تخفیف قابل اعمال نیست.')
 return max(0,int(base_amount)-discount),(code,discount)



async def _enqueue_payment_reminders(db,order_id,uid):
 enabled=await (await db.execute("SELECT value FROM settings WHERE key='sales_reminders_enabled'")).fetchone()
 if enabled and str(enabled['value'])=='0': return
 row=await (await db.execute("SELECT value FROM settings WHERE key='sales_reminder_hours'")).fetchone()
 raw=str(row['value']) if row else '2,24'
 try:
  hours=sorted({int(x.strip()) for x in raw.split(',') if x.strip()})
  if not hours or len(hours)>5 or any(x<1 or x>168 for x in hours): raise ValueError()
 except (TypeError,ValueError):
  hours=[2,24]
 for hour in hours:
  await db.execute("""INSERT OR IGNORE INTO sales_automation_jobs
   (order_id,telegram_id,event_key,due_at)
   VALUES(?,?,?,datetime('now',?))""",
   (int(order_id),int(uid),f'payment_{hour}h',f'+{hour} hours'))


async def _cancel_payment_reminders(db,order_id):
 await db.execute("""UPDATE sales_automation_jobs SET status='cancelled',
  updated_at=CURRENT_TIMESTAMP WHERE order_id=? AND status IN ('pending','sending')""",
  (int(order_id),))


async def add_order(path,uid,plan,username,inbound,promotion_code=None):
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE')
  cur=await db.execute('SELECT * FROM plans WHERE code=? AND enabled=1',(plan,)); p=await cur.fetchone()
  if not p: raise ValueError('پلن در دسترس نیست.')
  if p['inbound_id'] and int(p['inbound_id']) != int(inbound): raise ValueError('Inbound پلن تغییر کرده؛ دوباره خرید را شروع کنید')
  inbound=int(p['inbound_id'] or inbound)
  base_amount=int(p['price'])
  amount=await _representative_price(db,uid,base_amount,plan_code=plan,protocol=p['protocol'],inbound_id=inbound)
  amount,promo=await _promotion_price(db,uid,amount,promotion_code)
  await _validate_representative_sale(db,uid,p['protocol'],inbound,amount=amount,volume_gb=p['volume_gb'])
  cur=await db.execute('SELECT 1 FROM accounts WHERE username=? COLLATE NOCASE',(username,))
  if await cur.fetchone(): raise ValueError('این نام کاربری قبلاً استفاده شده است.')
  cur=await db.execute("SELECT 1 FROM orders WHERE username=? COLLATE NOCASE AND status IN ('awaiting_receipt','review','processing')",(username,))
  if await cur.fetchone(): raise ValueError('این نام کاربری در یک سفارش دیگر رزرو شده است.')
  cur=await db.execute('INSERT INTO orders(telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,amount,base_amount,transport,representative_id) VALUES(?,?,?,?,?,?,?,?,?,?,(SELECT representative_id FROM users WHERE telegram_id=?))',(uid,plan,username,p['protocol'],inbound,p['volume_gb'],p['months'],amount,base_amount,p['transport'],uid))
  if promo: await db.execute('INSERT INTO promotion_redemptions(code,telegram_id,order_id,discount_amount) VALUES(?,?,?,?)',(promo[0],uid,cur.lastrowid,promo[1]))
  await _enqueue_payment_reminders(db,cur.lastrowid,uid)
  await db.commit(); plan_data=dict(p); plan_data['price']=amount; plan_data['discount_amount']=promo[1] if promo else 0; return cur.lastrowid,plan_data
async def representative_catalog(path, uid):
 async with connect(path) as db:
  row=await (await db.execute("""SELECT r.id FROM users u JOIN representatives r
   ON r.id=u.representative_id WHERE u.telegram_id=? AND r.active=1""",(int(uid),))).fetchone()
  if not row: return None
  rows=await (await db.execute("""SELECT id,name,description,show_description,protocol,inbound_id,volume_gb,min_gb,max_gb,
   months,pricing_mode,price FROM representative_plans
   WHERE representative_id=? AND enabled=1 ORDER BY sort_order,id""",(int(row['id']),))).fetchall()
  return [dict(x) for x in rows]


async def representative_payment_method(path, uid):
 async with connect(path) as db:
  row=await (await db.execute("""SELECT pm.id,pm.label,pm.card_number,pm.cardholder,
   pm.instructions,pm.active,r.id AS representative_id
   FROM users u JOIN representatives r ON r.id=u.representative_id
   JOIN representative_payment_methods pm ON pm.representative_id=r.id
   WHERE u.telegram_id=? AND r.active=1 AND pm.active=1""",(int(uid),))).fetchone()
  return dict(row) if row else None


async def add_representative_plan_order(path, uid, plan_id, username, promotion_code=None, volume_gb=None):
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE')
  user=await (await db.execute("SELECT representative_id FROM users WHERE telegram_id=?",(int(uid),))).fetchone()
  rid=int(user['representative_id']) if user and user['representative_id'] is not None else None
  if not rid: raise ValueError('این حساب به نمایندگی متصل نیست.')
  plan=await (await db.execute("""SELECT * FROM representative_plans
   WHERE id=? AND representative_id=? AND enabled=1""",(int(plan_id),rid))).fetchone()
  if not plan: raise ValueError('پلن نماینده دیگر فعال یا در دسترس نیست.')
  protocol=str(plan['protocol']).lower()
  inbound=int(plan['inbound_id'])
  volume=int(plan['volume_gb'])
  months=int(plan['months'])
  if plan['pricing_mode']=='per_gb':
   try: volume=int(volume_gb if volume_gb is not None else plan['volume_gb'])
   except (TypeError,ValueError): raise ValueError('حجم انتخابی معتبر نیست.')
   minimum=int(plan['min_gb'] or 1); maximum=int(plan['max_gb'] or 0)
   if volume<minimum or volume>10**9 or (maximum and volume>maximum): raise ValueError(f'حجم باید بین حداقل {minimum} گیگابایت و '+(f'حداکثر {maximum} گیگابایت باشد.' if maximum else 'بدون سقف باشد (حداکثر ورودی یک میلیارد GB).'))
   base_amount=volume*int(plan['price'])*months
  else:
   base_amount=int(plan['price'])
  if base_amount<=0 or base_amount>10**12: raise ValueError('قیمت پلن نامعتبر است.')
  amount,promo=await _promotion_price(db,int(uid),base_amount,promotion_code)
  await _validate_representative_sale(db,int(uid),protocol,inbound,amount=amount,volume_gb=volume,ignore_protocol_inbound_allowlists=True)
  if not await (await db.execute("SELECT 1 FROM representatives WHERE id=? AND active=1",(rid,))).fetchone():
   raise ValueError('نمایندگی غیرفعال است.')
  if await (await db.execute("SELECT 1 FROM accounts WHERE username=? COLLATE NOCASE",(username,))).fetchone():
   raise ValueError('این نام کاربری قبلاً استفاده شده است.')
  if await (await db.execute("SELECT 1 FROM orders WHERE username=? COLLATE NOCASE AND status IN ('awaiting_receipt','review','processing')",(username,))).fetchone():
   raise ValueError('این نام کاربری در یک سفارش دیگر رزرو شده است.')
  cur=await db.execute("""INSERT INTO orders
   (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,amount,
    base_amount,transport,representative_id,representative_plan_id)
   VALUES(?,?,?,?,?,?,?,?,0,?, ?,?)""",
   (int(uid),f"rep-{int(plan_id)}",username,protocol,inbound,volume,months,
    amount,'tcp' if protocol=='openvpn' else 'udp',rid,int(plan_id)))
  oid=int(cur.lastrowid)
  if promo:
   await db.execute('INSERT INTO promotion_redemptions(code,telegram_id,order_id,discount_amount) VALUES(?,?,?,?)',(promo[0],int(uid),oid,promo[1]))
  await _enqueue_payment_reminders(db,oid,int(uid))
  await db.commit()
  result=dict(plan)
  result.update({"volume_gb":volume,"price":amount,"discount_amount":promo[1] if promo else 0})
  return oid,result


async def get_user_representative(path,uid):
 async with connect(path) as db:
  return await (await db.execute("""SELECT r.id,r.display_name,r.brand_name,r.support_contact,
   r.welcome_message,r.telegram_id,r.referral_code
   FROM users u JOIN representatives r ON r.id=u.representative_id
   WHERE u.telegram_id=? AND r.active=1""",(uid,))).fetchone()


async def attach_receipt(path,oid,uid,fileid):
 async with connect(path) as db:
  cur=await db.execute("UPDATE orders SET receipt_file_id=?,status='review',updated_at=CURRENT_TIMESTAMP WHERE id=? AND telegram_id=? AND status='awaiting_receipt'",(fileid,oid,uid))
  if cur.rowcount:
   await _cancel_payment_reminders(db,oid)
  await db.commit(); return cur.rowcount==1
async def claim_order(path,oid):
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE'); cur=await db.execute("UPDATE orders SET status='processing',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='review'",(oid,))
  if cur.rowcount:
   await _cancel_payment_reminders(db,oid)
   await db.execute("""INSERT OR IGNORE INTO payment_reconciliations
    (order_id,telegram_id,amount,method,receipt_file_id,status,reconciled_by)
    SELECT id,telegram_id,amount,'manual_receipt',receipt_file_id,
     CASE WHEN receipt_file_id IS NULL THEN 'needs_review' ELSE 'matched' END,'receipt_approved'
    FROM orders WHERE id=? AND status='processing' AND amount>0""",(oid,))
  await db.commit(); return cur.rowcount==1
async def finish_order(path,oid,identity,account_values):
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE')
  cur=await db.execute('SELECT * FROM orders WHERE id=?',(oid,)); o=await cur.fetchone()
  if not o or o['status']!='processing': raise ValueError('وضعیت سفارش تغییر کرده است.')
  await db.execute('INSERT INTO accounts(telegram_id,username,protocol,inbound_id,panel_identity,credential_enc,email,volume_gb,expiry_ms,status,order_id,transport,representative_id,panel_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,(SELECT representative_id FROM orders WHERE id=?),(SELECT panel_id FROM orders WHERE id=?))',tuple(account_values)+(oid,oid))
  await db.execute("UPDATE orders SET status='paid',panel_client_id=?,paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=?",(identity,oid))
  await _cancel_payment_reminders(db,oid)
  await db.execute("""INSERT OR IGNORE INTO payment_reconciliations
   (order_id,telegram_id,amount,method,receipt_file_id,status,reconciled_by)
   SELECT id,telegram_id,amount,'manual_receipt',receipt_file_id,
    CASE WHEN receipt_file_id IS NULL THEN 'needs_review' ELSE 'matched' END,
    'provisioning_success' FROM orders WHERE id=? AND status='paid'""",(oid,))
  await db.execute("UPDATE promotion_redemptions SET status='used' WHERE order_id=? AND status='reserved'",(oid,))
  ref=await (await db.execute("SELECT referrer_telegram_id FROM customer_referrals WHERE invited_telegram_id=? AND status='pending'",(o['telegram_id'],))).fetchone()
  if ref and int(ref['referrer_telegram_id'])!=int(o['telegram_id']):
   setting=await (await db.execute("SELECT value FROM settings WHERE key='referral_reward_amount'")).fetchone()
   try: reward_amount=max(0,min(100000000,int(setting['value']))) if setting else 10000
   except (TypeError,ValueError): reward_amount=10000
   if reward_amount:
    await db.execute("INSERT INTO customer_wallets(telegram_id,balance) VALUES(?,?) ON CONFLICT(telegram_id) DO UPDATE SET balance=balance+excluded.balance",(ref['referrer_telegram_id'],reward_amount))
    await db.execute("INSERT OR IGNORE INTO customer_wallet_ledger(telegram_id,amount,reason,referral_user_id) VALUES(?,?,'referral_reward',?)",(ref['referrer_telegram_id'],reward_amount,o['telegram_id']))
    await db.execute("UPDATE customer_referrals SET status='rewarded',reward_amount=?,rewarded_at=CURRENT_TIMESTAMP WHERE invited_telegram_id=? AND status='pending'",(reward_amount,o['telegram_id']))

  rep_fin=await (await db.execute("""SELECT o.representative_id,o.amount,o.representative_plan_id,r.commission_percent
   FROM orders o JOIN representatives r ON r.id=o.representative_id WHERE o.id=?""",(oid,))).fetchone()
  if rep_fin and rep_fin['representative_plan_id'] is None and float(rep_fin['commission_percent'] or 0)>0:
   commission=int(int(rep_fin['amount'])*float(rep_fin['commission_percent'])/100)
   if commission>0:
    await db.execute("""INSERT OR IGNORE INTO representative_finance_ledger
     (representative_id,entry_type,amount,order_id,entry_key,description,actor)
     VALUES(?,'commission',?,?,?,'کمیسیون فروش موفق','system')""",
     (int(rep_fin['representative_id']),commission,oid,"commission:order:"+str(oid)))
  await db.execute("""INSERT INTO representative_ledger(representative_id,order_id,base_amount,sale_amount,profit,status)
   SELECT representative_id,id,CASE WHEN representative_plan_id IS NOT NULL THEN 0 WHEN base_amount<=0 THEN amount ELSE base_amount END,
   amount,CASE WHEN representative_plan_id IS NOT NULL THEN amount ELSE amount-CASE WHEN base_amount<=0 THEN amount ELSE base_amount END END,'paid'
   FROM orders WHERE id=? AND representative_id IS NOT NULL
   ON CONFLICT(order_id) DO UPDATE SET representative_id=excluded.representative_id,
   base_amount=excluded.base_amount,sale_amount=excluded.sale_amount,profit=excluded.profit,status='paid'""",(oid,))
  await db.execute("UPDATE representative_crypto_payments SET status='paid',updated_at=CURRENT_TIMESTAMP WHERE order_id=? AND status='verified'",(oid,))
  await db.commit()
async def finish_topup(path, order_id, account_id, gigabytes):
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE')
  order=await (await db.execute(
   "SELECT * FROM orders WHERE id=? AND status='processing' AND order_type='topup' AND renewal_account_id=?",
   (int(order_id),int(account_id))
  )).fetchone()
  account=await (await db.execute(
   "SELECT * FROM accounts WHERE id=? AND telegram_id=? AND status='active'",
   (int(account_id),int(order['telegram_id']) if order else 0)
  )).fetchone()
  if not order or not account or int(order['topup_gb'] or 0)!=int(gigabytes):
   raise ValueError('وضعیت سفارش افزایش حجم یا حساب مقصد تغییر کرده است.')
  new_volume=int(account['volume_gb'] or 0)+int(gigabytes)
  await db.execute("UPDATE accounts SET volume_gb=? WHERE id=?",(new_volume,int(account_id)))
  await db.execute("UPDATE orders SET status='paid',panel_client_id='topped_up',paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=?",(int(order_id),))
  await _cancel_payment_reminders(db,int(order_id))
  await db.execute("""INSERT OR IGNORE INTO payment_reconciliations
   (order_id,telegram_id,amount,method,receipt_file_id,status,reconciled_by)
   SELECT id,telegram_id,amount,'manual_receipt',receipt_file_id,
    CASE WHEN receipt_file_id IS NULL THEN 'needs_review' ELSE 'matched' END,
    'topup_success' FROM orders WHERE id=?""",(int(order_id),))
  await db.execute("""INSERT INTO representative_ledger(representative_id,order_id,base_amount,sale_amount,profit,status)
   SELECT representative_id,id,amount,amount,0,'paid' FROM orders
   WHERE id=? AND representative_id IS NOT NULL
   ON CONFLICT(order_id) DO UPDATE SET sale_amount=excluded.sale_amount,status='paid'""",(int(order_id),))
  await db.execute("UPDATE representative_crypto_payments SET status='paid',updated_at=CURRENT_TIMESTAMP WHERE order_id=? AND status='verified'",(int(order_id),))
  await db.commit()


async def release_order_for_retry(path,oid,err):
 async with connect(path) as db:
  cur=await db.execute("UPDATE orders SET status='review',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='processing'",(err[:500],oid))
  if cur.rowcount: await _cancel_payment_reminders(db,oid)
  await db.commit(); return cur.rowcount==1
async def fail_order(path,oid,err):
 # Provisioning may have reached the remote panel; do not make it retryable.
 await mark_order_unknown(path,oid,err)
async def mark_order_unknown(path,oid,err):
 async with connect(path) as db:
  cur=await db.execute("UPDATE orders SET status='provisioning_unknown',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='processing'",(err[:500],oid))
  if cur.rowcount: await _cancel_payment_reminders(db,oid)
  await db.commit()
  return cur.rowcount == 1
async def claim_test(path,uid):
 async with connect(path) as db:
  try: await db.execute('INSERT INTO test_claims(telegram_id) VALUES(?)',(uid,)); await db.commit(); return True
  except aiosqlite.IntegrityError: return False
async def set_test_account(path,uid,aid):
 async with connect(path) as db: await db.execute('UPDATE test_claims SET account_id=? WHERE telegram_id=?',(aid,uid)); await db.commit()
async def user_accounts(path,uid):
 async with connect(path) as db: return await (await db.execute('SELECT * FROM accounts WHERE telegram_id=? ORDER BY id DESC',(uid,))).fetchall()
async def all_accounts(path):
 async with connect(path) as db: return await (await db.execute('SELECT * FROM accounts ORDER BY id DESC LIMIT 100')).fetchall()
async def get_order(path,oid):
 async with connect(path) as db: return await (await db.execute('SELECT * FROM orders WHERE id=?',(oid,))).fetchone()
async def orders_review(path):
 async with connect(path) as db: return await (await db.execute("SELECT * FROM orders WHERE status IN ('review','provisioning_unknown') ORDER BY id")).fetchall()
async def stats(path):
 async with connect(path) as db:
  a=await (await db.execute('SELECT COUNT(*) n FROM users')).fetchone(); b=await (await db.execute("SELECT COUNT(*) n FROM accounts WHERE status='active'")).fetchone(); c=await (await db.execute("SELECT COALESCE(SUM(amount),0) n FROM orders WHERE status='paid'")).fetchone(); d=await (await db.execute('SELECT COUNT(*) n FROM orders')).fetchone(); return a['n'],b['n'],c['n'],d['n']
async def set_price(path,code,price):
 async with connect(path) as db: cur=await db.execute('UPDATE plans SET price=? WHERE code=?',(price,code)); await db.commit(); return cur.rowcount
async def add_plan(path,code,protocol,vol,months,price):
 async with connect(path) as db: await db.execute('INSERT INTO plans(code,protocol,volume_gb,months,price) VALUES(?,?,?,?,?)',(code,protocol,vol,months,price)); await db.commit()
async def save_support(path,uid,msg):
 async with connect(path) as db:
  settings=await (await db.execute("SELECT value FROM settings WHERE key='support_sla_hours'")).fetchone()
  try:
   sla=json.loads(settings['value']) if settings else {}
   hours=int(sla.get('normal',24))
   if not 1<=hours<=720: hours=24
  except (TypeError,ValueError,AttributeError,json.JSONDecodeError):
   hours=24
  cur=await db.execute("""INSERT INTO support_messages(telegram_id,message,status,priority,category,sla_due_at,updated_at)
   VALUES(?,?,'open','normal','general',datetime('now',? ),CURRENT_TIMESTAMP)""",
   (uid,msg,f'+{hours} hours'))
  ticket_id=cur.lastrowid
  await db.execute("""INSERT INTO support_replies(ticket_id,actor_type,actor_id,message)
   VALUES(?,'customer',?,?)""",(ticket_id,str(uid),str(msg)))
  await db.commit()
  return ticket_id


async def get_support_ticket(path,ticket_id):
 async with connect(path) as db:
  return await (await db.execute('SELECT * FROM support_messages WHERE id=?',(ticket_id,))).fetchone()


async def save_support_reply(path,ticket_id,actor_type,actor_id,message):
 if actor_type not in ('customer','admin','system'):
  raise ValueError('نوع پاسخ پشتیبانی نامعتبر است.')
 async with connect(path) as db:
  cur=await db.execute("""INSERT INTO support_replies(ticket_id,actor_type,actor_id,message)
   VALUES(?,?,?,?)""",(ticket_id,actor_type,str(actor_id),str(message)))
  if actor_type=='admin':
   await db.execute("""UPDATE support_messages SET admin_reply=?,replied_at=COALESCE(replied_at,CURRENT_TIMESTAMP),
    first_response_at=COALESCE(first_response_at,CURRENT_TIMESTAMP),
    status=CASE WHEN status='closed' THEN status ELSE 'answered' END,
    updated_at=CURRENT_TIMESTAMP WHERE id=?""",(str(message),ticket_id))
  await db.commit()
  return cur.lastrowid


async def record_support_satisfaction(path,ticket_id,telegram_id,score):
 if int(score) not in range(1,6):
  return False
 async with connect(path) as db:
  cur=await db.execute("""UPDATE support_messages SET satisfaction_score=?,updated_at=CURRENT_TIMESTAMP
   WHERE id=? AND telegram_id=? AND status='closed' AND satisfaction_score IS NULL""",
   (int(score),int(ticket_id),int(telegram_id)))
  await db.commit()
  return cur.rowcount==1
async def recent_orders(path,uid):
 async with connect(path) as db: return await (await db.execute('SELECT * FROM orders WHERE telegram_id=? ORDER BY id DESC LIMIT 20',(uid,))).fetchall()

async def all_plans(path):
 async with connect(path) as db:
  return await (await db.execute("""SELECT p.* FROM plans p WHERE
   p.catalog_owner_representative_id IS NULL AND (
   NOT EXISTS (SELECT 1 FROM orders ro LEFT JOIN users ru ON ru.telegram_id=ro.telegram_id
    WHERE ro.plan_code=p.code AND (ro.representative_id IS NOT NULL OR ro.representative_plan_id IS NOT NULL OR ru.representative_id IS NOT NULL OR EXISTS (SELECT 1 FROM accounts ra WHERE ra.order_id=ro.id AND ra.representative_id IS NOT NULL)))
   OR EXISTS (SELECT 1 FROM orders mo LEFT JOIN users mu ON mu.telegram_id=mo.telegram_id
    WHERE mo.plan_code=p.code AND mo.representative_id IS NULL AND mo.representative_plan_id IS NULL AND mu.representative_id IS NULL AND NOT EXISTS (SELECT 1 FROM accounts ma WHERE ma.order_id=mo.id AND ma.representative_id IS NOT NULL))
    ) ORDER BY p.sort_order,p.code""")).fetchall()
async def set_plan_enabled(path,code,enabled):
 async with connect(path) as db:
  cur=await db.execute('UPDATE plans SET enabled=? WHERE code=?',(1 if enabled else 0,code)); await db.commit(); return cur.rowcount
async def delete_plan(path,code):
 # Orders store immutable protocol, volume, duration, amount and inbound snapshots;
 # deleting the catalog row must not erase or mutate historical orders.
 async with connect(path) as db:
  cur=await db.execute("DELETE FROM plans WHERE code=?",(code,)); await db.commit(); return cur.rowcount
async def update_plan(path,code,protocol,vol,months,price):
 async with connect(path) as db:
  cur=await db.execute('UPDATE plans SET protocol=?,volume_gb=?,months=?,price=? WHERE code=?',(protocol,vol,months,price,code)); await db.commit(); return cur.rowcount
async def get_setting(path,key,default=''):
 async with connect(path) as db:
  await db.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
  row=await (await db.execute('SELECT value FROM settings WHERE key=?',(key,))).fetchone()
  return row['value'] if row else default
async def set_setting(path,key,value):
 async with connect(path) as db:
  await db.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
  await db.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value)); await db.commit()
async def recent_users(path,limit=30):
 async with connect(path) as db:
  return await (await db.execute('SELECT u.telegram_id,u.username,COUNT(a.id) account_count FROM users u LEFT JOIN accounts a ON a.telegram_id=u.telegram_id GROUP BY u.telegram_id ORDER BY u.first_seen DESC LIMIT ?',(limit,))).fetchall()

async def dynamic_services(path, enabled_only=True):
 async with connect(path) as db:
  q='SELECT * FROM dynamic_services'+(' WHERE enabled=1' if enabled_only else '')+' ORDER BY sort_order,code'
  return await (await db.execute(q)).fetchall()
async def add_dynamic_service(path,code,protocol,months,rate,min_gb,max_gb,inbound_id=0,transport='udp',description='',discount_from_gb=0,discount_rate=0):
 description=str(description or '').strip(); discount_from_gb=int(discount_from_gb or 0); discount_rate=int(discount_rate or 0)
 if len(description)>1000: raise ValueError('توضیحات سرویس حداکثر ۱۰۰۰ نویسه است')
 if discount_from_gb<0 or discount_rate<0 or (discount_from_gb==0 and discount_rate!=0) or (discount_from_gb>0 and not 1<=discount_rate<rate): raise ValueError('آستانه تخفیف و نرخ تخفیفی معتبر نیستند')
 async with connect(path) as db:
  await db.execute('INSERT INTO dynamic_services(code,protocol,inbound_id,months,rate,min_gb,max_gb,transport,description,discount_from_gb,discount_rate) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(code,protocol,inbound_id,months,rate,min_gb,max_gb,transport,description,discount_from_gb,discount_rate)); await db.commit()
async def update_dynamic_service(path,code,field,value):
 if field not in ('protocol','inbound_id','months','rate','min_gb','max_gb','enabled','transport','description','discount_from_gb','discount_rate'): raise ValueError('invalid field')
 if field=='description':
  value=str(value or '').strip()
  if len(value)>1000: raise ValueError('توضیحات سرویس حداکثر ۱۰۰۰ نویسه است')
 async with connect(path) as db:
  cur=await db.execute(f'UPDATE dynamic_services SET {field}=? WHERE code=?',(value,code)); await db.commit(); return cur.rowcount
async def delete_dynamic_service(path,code):
 # Keep the service row so historical orders and audit context are never lost.
 return await update_dynamic_service(path,code,'enabled',0)
async def add_custom_order(path,uid,service_code,volume,username,inbound,promotion_code=None,representative_id=None):
 import re
 if type(uid) is not int or uid <= 0: raise ValueError('شناسه کاربر معتبر نیست')
 if type(inbound) is not int or inbound <= 0: raise ValueError('شناسه ورودی پنل معتبر نیست')
 if type(volume) is not int or not 1 <= volume <= 10**9: raise ValueError('حجم باید بین ۱ تا یک میلیارد گیگ باشد')
 if not isinstance(username,str) or not re.fullmatch(r'[A-Za-z0-9_]{3,32}',username): raise ValueError('نام کاربری معتبر نیست')
 if not isinstance(service_code,str) or not service_code: raise ValueError('سرویس معتبر نیست')
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE')
  row=await (await db.execute('SELECT * FROM dynamic_services WHERE code=? AND enabled=1',(service_code,))).fetchone()
  if not row: raise ValueError('سرویس در دسترس نیست')
  if representative_id is not None:
   rep=await (await db.execute('SELECT id FROM representatives WHERE id=? AND active=1',(int(representative_id),))).fetchone()
   if not rep: raise ValueError('نمایندگی ربات فروش فعال نیست')
   await db.execute('UPDATE users SET representative_id=? WHERE telegram_id=?',(int(representative_id),uid))
  if row['inbound_id'] and int(row['inbound_id']) != inbound: raise ValueError('Inbound این سرویس تغییر کرده؛ دوباره خرید را شروع کنید')
  if row['protocol'] not in SUPPORTED_PROTOCOLS: raise ValueError('پروتکل در آداپتورهای فروش پشتیبانی نمی‌شود')
  if type(row['months']) is not int or not 1 <= row['months'] <= 36: raise ValueError('مدت سرویس نامعتبر است')
  if type(row['rate']) is not int or not 1 <= row['rate'] <= 10000000: raise ValueError('قیمت سرویس نامعتبر است')
  if volume < row['min_gb'] or (int(row['max_gb'] or 0)>0 and volume > int(row['max_gb'])): raise ValueError('حجم خارج از محدوده مجاز است')
  discount_from=int(row['discount_from_gb'] or 0); discount_rate=int(row['discount_rate'] or 0)
  effective_rate=discount_rate if discount_from>0 and discount_rate>0 and volume>=discount_from else int(row['rate'])
  base_amount=volume*effective_rate*row['months']
  plan_code=f"dyn-{row['id']}-{volume}-{row['months']}"
  price=await _representative_price(db,uid,base_amount,plan_code=plan_code,protocol=row['protocol'],inbound_id=inbound)
  price,promo=await _promotion_price(db,uid,price,promotion_code)
  await _validate_representative_sale(db,uid,row['protocol'],inbound,amount=price,volume_gb=volume)
  if not 0 < price <= 1000000000000: raise ValueError('مبلغ سفارش خارج از محدوده مجاز است')
  if await (await db.execute('SELECT 1 FROM accounts WHERE username=? COLLATE NOCASE',(username,))).fetchone(): raise ValueError('این نام کاربری قبلاً استفاده شده است')
  if await (await db.execute("SELECT 1 FROM orders WHERE username=? COLLATE NOCASE AND status IN ('awaiting_receipt','review','processing')",(username,))).fetchone(): raise ValueError('این نام کاربری در سفارش دیگری رزرو شده است')
  owner=await (await db.execute('SELECT representative_id FROM users WHERE telegram_id=?',(uid,))).fetchone()
  # The actual Telegram bot is authoritative for sales made through a
  # representative's dedicated storefront; otherwise use saved referral ownership.
  owner_id=int(representative_id) if representative_id is not None else (
   int(owner['representative_id']) if owner and owner['representative_id'] is not None else None)
  # Representative dynamic plans are order snapshots, not manager catalog entries.
  if owner_id is None:
   await db.execute('INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport,description,catalog_owner_representative_id) VALUES(?,?,?,?,?,?,1,?,?,NULL) ON CONFLICT(code) DO UPDATE SET protocol=excluded.protocol,inbound_id=excluded.inbound_id,volume_gb=excluded.volume_gb,months=excluded.months,price=excluded.price,enabled=1,transport=excluded.transport,description=excluded.description,catalog_owner_representative_id=NULL',(plan_code,row['protocol'],inbound,volume,row['months'],base_amount,row['transport'],row['description']))
  cur=await db.execute('INSERT INTO orders(telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,amount,base_amount,transport,representative_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(uid,plan_code,username,row['protocol'],inbound,volume,row['months'],price,base_amount,row['transport'],owner_id))
  if promo: await db.execute('INSERT INTO promotion_redemptions(code,telegram_id,order_id,discount_amount) VALUES(?,?,?,?)',(promo[0],uid,cur.lastrowid,promo[1]))
  await _enqueue_payment_reminders(db,cur.lastrowid,uid)
  await db.commit()
  return cur.lastrowid,{'discount_amount':promo[1] if promo else 0,'protocol':row['protocol'],'volume_gb':volume,'months':row['months'],'price':price,'base_price':base_amount,'rate':effective_rate,'base_rate':row['rate'],'discount_from_gb':discount_from,'discount_rate':discount_rate,'transport':row['transport']}


async def add_renewal_order(path,uid,account_id,plan_code):
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE')
  a=await (await db.execute("SELECT * FROM accounts WHERE id=? AND telegram_id=? AND status='active'",(account_id,uid))).fetchone()
  p=await (await db.execute('SELECT * FROM plans WHERE code=? AND enabled=1',(plan_code,))).fetchone()
  if not a or not p: raise ValueError('حساب یا پلن معتبر نیست.')
  if a['protocol'] != p['protocol']: raise ValueError('پروتکل پلن با حساب یکسان نیست.')
  if p['inbound_id'] and int(a['inbound_id']) != int(p['inbound_id']): raise ValueError('Inbound پلن با حساب یکسان نیست؛ پلن همان Inbound را انتخاب کنید.')
  base_amount=int(p['price'])
  amount=await _representative_price(db,uid,base_amount,plan_code=plan_code,protocol=a['protocol'],inbound_id=a['inbound_id'])
  await _validate_representative_sale(db,uid,a['protocol'],a['inbound_id'],renewal=True,amount=amount,volume_gb=p['volume_gb'])
  cur=await db.execute('INSERT INTO orders(telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,amount,base_amount,renewal_account_id,transport,representative_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(uid,plan_code,a['username'],a['protocol'],a['inbound_id'],p['volume_gb'],p['months'],amount,base_amount,account_id,a['transport'],a['representative_id']))
  await _enqueue_payment_reminders(db,cur.lastrowid,uid)
  await db.commit()
  plan_data=dict(p); plan_data['price']=amount; return cur.lastrowid,plan_data

async def add_representative_renewal_order(path,uid,account_id,plan_id,promotion_code=None):
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE')
  user=await (await db.execute(
   "SELECT representative_id FROM users WHERE telegram_id=?",(int(uid),)
  )).fetchone()
  rid=int(user['representative_id']) if user and user['representative_id'] is not None else None
  if not rid: raise ValueError('این مشتری به نمایندگی متصل نیست.')
  account=await (await db.execute(
   "SELECT * FROM accounts WHERE id=? AND telegram_id=? AND representative_id=? AND status='active'",
   (int(account_id),int(uid),rid)
  )).fetchone()
  plan=await (await db.execute(
   "SELECT * FROM representative_plans WHERE id=? AND representative_id=? AND enabled=1",
   (int(plan_id),rid)
  )).fetchone()
  if not account or not plan: raise ValueError('حساب یا پلن نمایندگی معتبر نیست.')
  if normalize_protocol(account['protocol']) != normalize_protocol(plan['protocol']):
   raise ValueError('پروتکل پلن با حساب یکسان نیست.')
  if int(account['inbound_id']) != int(plan['inbound_id']):
   raise ValueError('Inbound پلن با حساب یکسان نیست؛ پلن همان Inbound را انتخاب کنید.')
  if plan['pricing_mode']=='per_gb':
   volume=int(account['volume_gb'] or 0)
   minimum=int(plan['min_gb'] or 1); maximum=int(plan['max_gb'] or 10000)
   if volume<=0: volume=minimum
   volume=max(minimum,min(maximum,volume))
   base_amount=volume*int(plan['price'])*int(plan['months'])
  else:
   volume=int(plan['volume_gb'])
   base_amount=int(plan['price'])
  if not 1<=int(plan['months'])<=120 or not 0<=volume<=10000 or not 0<base_amount<=10**12:
   raise ValueError('مقادیر پلن تمدید معتبر نیست.')
  amount,promo=await _promotion_price(db,int(uid),base_amount,promotion_code)
  await _validate_representative_sale(
   db,int(uid),account['protocol'],account['inbound_id'],
   renewal=True,amount=amount,volume_gb=volume,ignore_protocol_inbound_allowlists=True
  )
  cur=await db.execute("""INSERT INTO orders
   (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,amount,
    base_amount,renewal_account_id,transport,representative_id,representative_plan_id)
   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
   (int(uid),f"rep-{int(plan_id)}",account['username'],account['protocol'],
    int(account['inbound_id']),volume,int(plan['months']),amount,base_amount,
    int(account_id),account['transport'],rid,int(plan_id)))
  oid=int(cur.lastrowid)
  if promo:
   await db.execute(
    "INSERT INTO promotion_redemptions(code,telegram_id,order_id,discount_amount) VALUES(?,?,?,?)",
    (promo[0],int(uid),oid,promo[1])
   )
  await _enqueue_payment_reminders(db,oid,int(uid))
  await db.commit()
  result=dict(plan)
  result.update({"volume_gb":volume,"price":amount,"discount_amount":promo[1] if promo else 0})
  return oid,result


async def finish_renewal(path,oid,account_id,expiry_ms,volume_gb):
 async with connect(path) as db:
  await db.execute('BEGIN IMMEDIATE')
  o=await (await db.execute("SELECT status,renewal_account_id FROM orders WHERE id=?",(oid,))).fetchone()
  if not o or o['status']!='processing' or o['renewal_account_id']!=account_id:
   raise ValueError('وضعیت سفارش تمدید تغییر کرده است.')
  await db.execute("UPDATE accounts SET expiry_ms=?,volume_gb=?,status='active' WHERE id=?",(expiry_ms,volume_gb,account_id))
  await db.execute("UPDATE orders SET status='paid',panel_client_id='renewed',paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=?",(oid,))
  await _cancel_payment_reminders(db,oid)
  await db.execute("""INSERT OR IGNORE INTO payment_reconciliations
   (order_id,telegram_id,amount,method,receipt_file_id,status,reconciled_by)
   SELECT id,telegram_id,amount,'manual_receipt',receipt_file_id,
    CASE WHEN receipt_file_id IS NULL THEN 'needs_review' ELSE 'matched' END,
    'renewal_success' FROM orders WHERE id=? AND status='paid'""",(oid,))

  rep_fin=await (await db.execute("""SELECT o.representative_id,o.amount,r.commission_percent
   FROM orders o JOIN representatives r ON r.id=o.representative_id WHERE o.id=?""",(oid,))).fetchone()
  if rep_fin and float(rep_fin['commission_percent'] or 0)>0:
   commission=int(int(rep_fin['amount'])*float(rep_fin['commission_percent'])/100)
   if commission>0:
    await db.execute("""INSERT OR IGNORE INTO representative_finance_ledger
     (representative_id,entry_type,amount,order_id,entry_key,description,actor)
     VALUES(?,'commission',?,?,?,'کمیسیون تمدید موفق','system')""",
     (int(rep_fin['representative_id']),commission,oid,"commission:order:"+str(oid)))
  await db.execute("""INSERT INTO representative_ledger(representative_id,order_id,base_amount,sale_amount,profit,status)
   SELECT representative_id,id,CASE WHEN base_amount<=0 THEN amount ELSE base_amount END,
   amount,amount-CASE WHEN base_amount<=0 THEN amount ELSE base_amount END,'paid'
   FROM orders WHERE id=? AND representative_id IS NOT NULL
   ON CONFLICT(order_id) DO UPDATE SET representative_id=excluded.representative_id,
   base_amount=excluded.base_amount,sale_amount=excluded.sale_amount,profit=excluded.profit,status='paid'""",(oid,))
  await db.commit()


async def save_customer_portal_token(path, telegram_id, token_hash, expires_at):
 async with connect(path) as db:
  await db.execute('UPDATE customer_portal_tokens SET revoked_at=CURRENT_TIMESTAMP WHERE telegram_id=? AND revoked_at IS NULL',(telegram_id,))
  await db.execute('INSERT INTO customer_portal_tokens(token_hash,telegram_id,expires_at) VALUES(?,?,?)',(token_hash,telegram_id,expires_at))
  await db.commit()
async def revoke_customer_portal_tokens(path, telegram_id):
 async with connect(path) as db:
  cur=await db.execute("UPDATE customer_portal_tokens SET revoked_at=CURRENT_TIMESTAMP WHERE telegram_id=? AND revoked_at IS NULL",(telegram_id,))
  await db.commit()
  return cur.rowcount
