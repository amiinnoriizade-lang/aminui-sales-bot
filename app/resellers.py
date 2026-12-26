"""Multi-tenant representative primitives shared by the web panel and Telegram bot.

This module deliberately contains no server-specific identifiers. Each installation
creates its own representative records and referral codes in its local SQLite DB.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from typing import Optional

PBKDF2_ITERATIONS = 310_000


def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 12:
        raise ValueError("رمز عبور نماینده باید حداقل ۱۲ نویسه باشد.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return "pbkdf2_sha256$%d$%s$%s" % (
        PBKDF2_ITERATIONS, salt.hex(), digest.hex()
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt_hex, digest_hex = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(rounds)
        )
        return hmac.compare_digest(actual.hex(), digest_hex)
    except (AttributeError, TypeError, ValueError):
        return False


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Idempotent local migration. Safe to run on existing installations."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representatives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL,
            brand_name TEXT NOT NULL DEFAULT '',
            support_contact TEXT NOT NULL DEFAULT '',
            welcome_message TEXT NOT NULL DEFAULT '',
            telegram_id INTEGER,
            referral_code TEXT NOT NULL UNIQUE,
            active INTEGER NOT NULL DEFAULT 1,
            permissions_json TEXT NOT NULL DEFAULT '{}',
            allowed_protocols_json TEXT NOT NULL DEFAULT '[]',
            allowed_inbounds_json TEXT NOT NULL DEFAULT '[]',
            price_rules_json TEXT NOT NULL DEFAULT '{}',
            max_customers INTEGER,
            max_active_accounts INTEGER,
            daily_sales_limit INTEGER,
            monthly_sales_limit INTEGER,
            wallet_balance INTEGER NOT NULL DEFAULT 0,
            credit_limit INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    rep_columns = {row[1] for row in conn.execute(
        "PRAGMA table_info(representatives)"
    ).fetchall()}
    for column, definition in (
        ("brand_name", "TEXT NOT NULL DEFAULT ''"),
        ("support_contact", "TEXT NOT NULL DEFAULT ''"),
        ("welcome_message", "TEXT NOT NULL DEFAULT ''"),
        ("telegram_id", "INTEGER"),
        ("daily_sales_amount_limit", "INTEGER"),
        ("monthly_sales_amount_limit", "INTEGER"),
        ("max_pending_orders", "INTEGER"),
        ("max_order_amount", "INTEGER"),
        ("max_total_accounts", "INTEGER"),
        ("max_total_volume_gb", "INTEGER"),
        ("daily_volume_limit_gb", "INTEGER"),
        ("monthly_volume_limit_gb", "INTEGER"),
        ("max_actual_usage_gb", "INTEGER"),
    ):
        if column not in rep_columns:
            conn.execute("ALTER TABLE representatives ADD COLUMN %s %s" % (column, definition))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_price_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            representative_id INTEGER NOT NULL,
            scope_type TEXT NOT NULL CHECK(scope_type IN ('plan','protocol','inbound')),
            scope_key TEXT NOT NULL COLLATE NOCASE,
            price INTEGER NOT NULL CHECK(price>0),
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(representative_id,scope_type,scope_key)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_rep_price_rules_lookup
        ON representative_price_rules(representative_id,scope_type,scope_key,enabled)
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            representative_id INTEGER,
            actor_type TEXT NOT NULL,
            actor_id TEXT,
            action TEXT NOT NULL,
            entity_type TEXT,
            entity_id TEXT,
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            representative_id INTEGER NOT NULL,
            order_id INTEGER NOT NULL UNIQUE,
            base_amount INTEGER NOT NULL DEFAULT 0,
            sale_amount INTEGER NOT NULL DEFAULT 0,
            profit INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'paid',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    for table in ("users", "orders", "accounts"):
        columns = {row[1] for row in conn.execute(
            "PRAGMA table_info(%s)" % table
        ).fetchall()}
        if columns and "representative_id" not in columns:
            conn.execute(
                "ALTER TABLE %s ADD COLUMN representative_id INTEGER" % table
            )
            columns.add("representative_id")
        if columns:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_%s_representative ON %s(representative_id)"
                % (table, table)
            )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            full_name TEXT NOT NULL,
            contact TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','approved','rejected')),
            representative_id INTEGER,
            reviewed_by TEXT NOT NULL DEFAULT '',
            contract_plan_id INTEGER,
            requested_quantity INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            reviewed_at TEXT
        )
    """)
    application_columns = {row[1] for row in conn.execute(
        "PRAGMA table_info(representative_applications)"
    ).fetchall()}
    if "contract_plan_id" not in application_columns:
        conn.execute("ALTER TABLE representative_applications ADD COLUMN contract_plan_id INTEGER")
    if "requested_quantity" not in application_columns:
        conn.execute("ALTER TABLE representative_applications ADD COLUMN requested_quantity INTEGER NOT NULL DEFAULT 1")
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_rep_application_pending_user
        ON representative_applications(telegram_id) WHERE status='pending'
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            representative_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            show_description INTEGER NOT NULL DEFAULT 1 CHECK(show_description IN (0,1)),
            protocol TEXT NOT NULL,
            inbound_id INTEGER NOT NULL,
            volume_gb INTEGER NOT NULL CHECK(volume_gb >= 0),
            months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 120),
            min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb >= 1),
            max_gb INTEGER NOT NULL DEFAULT 10000 CHECK(max_gb = 0 OR max_gb >= min_gb),
            pricing_mode TEXT NOT NULL CHECK(pricing_mode IN ('fixed','per_gb')),
            price INTEGER NOT NULL CHECK(price > 0),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(representative_id,name COLLATE NOCASE)
        )
    """)
    plan_columns = {row[1] for row in conn.execute(
        "PRAGMA table_info(representative_plans)"
    ).fetchall()}
    if "min_gb" not in plan_columns:
        conn.execute("ALTER TABLE representative_plans ADD COLUMN min_gb INTEGER NOT NULL DEFAULT 1")
    if "max_gb" not in plan_columns:
        conn.execute("ALTER TABLE representative_plans ADD COLUMN max_gb INTEGER NOT NULL DEFAULT 10000")
    if "show_description" not in plan_columns:
        conn.execute("ALTER TABLE representative_plans ADD COLUMN show_description INTEGER NOT NULL DEFAULT 1 CHECK(show_description IN (0,1))")
    conn.execute("UPDATE representative_plans SET min_gb=CASE WHEN pricing_mode='fixed' THEN MAX(1,volume_gb) ELSE 1 END WHERE min_gb=1")
    conn.execute("UPDATE representative_plans SET max_gb=CASE WHEN pricing_mode='fixed' THEN MAX(1,volume_gb) ELSE 10000 END WHERE max_gb=10000")
    plan_sql_row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='representative_plans'").fetchone()
    plan_sql = "".join(str(plan_sql_row[0] if plan_sql_row else "").split()).lower()
    if plan_sql and "max_gb=0or" not in plan_sql:
        conn.execute("ALTER TABLE representative_plans RENAME TO representative_plans_legacy")
        conn.execute("""CREATE TABLE representative_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
            name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', show_description INTEGER NOT NULL DEFAULT 1 CHECK(show_description IN (0,1)), protocol TEXT NOT NULL,
            inbound_id INTEGER NOT NULL, volume_gb INTEGER NOT NULL CHECK(volume_gb >= 0),
            months INTEGER NOT NULL CHECK(months BETWEEN 1 AND 120),
            min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb >= 1),
            max_gb INTEGER NOT NULL DEFAULT 10000 CHECK(max_gb = 0 OR max_gb >= min_gb),
            pricing_mode TEXT NOT NULL CHECK(pricing_mode IN ('fixed','per_gb')),
            price INTEGER NOT NULL CHECK(price > 0),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(representative_id,name COLLATE NOCASE))""")
        conn.execute("""INSERT INTO representative_plans
            (id,representative_id,name,description,show_description,protocol,inbound_id,volume_gb,months,
             min_gb,max_gb,pricing_mode,price,enabled,created_at,updated_at)
            SELECT id,representative_id,name,description,show_description,protocol,inbound_id,volume_gb,months,
             min_gb,max_gb,pricing_mode,price,enabled,created_at,updated_at
            FROM representative_plans_legacy""")
        conn.execute("DROP TABLE representative_plans_legacy")
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_rep_plans_catalog
        ON representative_plans(representative_id,enabled,id)
    """)
    order_columns = {row[1] for row in conn.execute(
        "PRAGMA table_info(orders)"
    ).fetchall()}
    if order_columns and "representative_plan_id" not in order_columns:
        conn.execute("ALTER TABLE orders ADD COLUMN representative_plan_id INTEGER")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_payment_methods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            representative_id INTEGER NOT NULL,
            method_type TEXT NOT NULL DEFAULT 'card' CHECK(method_type IN ('card')),
            label TEXT NOT NULL DEFAULT 'کارت بانکی',
            card_number TEXT NOT NULL,
            cardholder TEXT NOT NULL,
            instructions TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_rep_payment_methods_rep
        ON representative_payment_methods(representative_id,id DESC)
    """)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_rep_payment_methods_one_active
        ON representative_payment_methods(representative_id) WHERE active=1
    """)
    conn.executescript("""CREATE TABLE IF NOT EXISTS representative_contract_plans(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
 description TEXT NOT NULL DEFAULT '', plan_type TEXT NOT NULL CHECK(plan_type IN ('monthly','per_account','volume')),
 duration_months INTEGER NOT NULL DEFAULT 1 CHECK(duration_months BETWEEN 1 AND 120),
 price INTEGER NOT NULL DEFAULT 0 CHECK(price>=0),
 price_per_account INTEGER NOT NULL DEFAULT 0 CHECK(price_per_account>=0),
 min_accounts INTEGER NOT NULL DEFAULT 1 CHECK(min_accounts>=1),
 max_accounts INTEGER NOT NULL DEFAULT 1 CHECK(max_accounts=0 OR max_accounts>=min_accounts),
 price_per_gb_month INTEGER NOT NULL DEFAULT 0 CHECK(price_per_gb_month>=0),
 min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb>=1),
 max_gb INTEGER NOT NULL DEFAULT 0 CHECK(max_gb=0 OR max_gb>=min_gb),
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
""")
    # Migrate the legacy CHECK constraint while preserving existing plan IDs and contracts.
    contract_sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='representative_contract_plans'").fetchone()
    contract_schema = "".join(str(contract_sql[0] if contract_sql else "").split()).lower()
    if contract_schema and ("'volume'" not in contract_schema or "max_accounts=0ormax_accounts>=min_accounts" not in contract_schema):
        legacy_columns = {row[1] for row in conn.execute("PRAGMA table_info(representative_contract_plans)").fetchall()}
        conn.execute("ALTER TABLE representative_contract_plans RENAME TO representative_contract_plans_legacy")
        conn.execute("""CREATE TABLE representative_contract_plans(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            description TEXT NOT NULL DEFAULT '', plan_type TEXT NOT NULL CHECK(plan_type IN ('monthly','per_account','volume')),
            duration_months INTEGER NOT NULL DEFAULT 1 CHECK(duration_months BETWEEN 1 AND 120),
            price INTEGER NOT NULL DEFAULT 0 CHECK(price>=0), price_per_account INTEGER NOT NULL DEFAULT 0 CHECK(price_per_account>=0),
            min_accounts INTEGER NOT NULL DEFAULT 1 CHECK(min_accounts>=1),
            max_accounts INTEGER NOT NULL DEFAULT 1 CHECK(max_accounts=0 OR max_accounts>=min_accounts),
            price_per_gb_month INTEGER NOT NULL DEFAULT 0 CHECK(price_per_gb_month>=0),
            min_gb INTEGER NOT NULL DEFAULT 1 CHECK(min_gb>=1), max_gb INTEGER NOT NULL DEFAULT 0 CHECK(max_gb=0 OR max_gb>=min_gb),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        copy_columns = ("id","name","description","plan_type","duration_months","price","price_per_account",
                        "min_accounts","max_accounts","price_per_gb_month","min_gb","max_gb","enabled","created_at","updated_at")
        defaults = {"description":"''","duration_months":"1","price":"0","price_per_account":"0",
                    "min_accounts":"1","max_accounts":"1","price_per_gb_month":"0","min_gb":"1",
                    "max_gb":"0","enabled":"1","created_at":"CURRENT_TIMESTAMP","updated_at":"CURRENT_TIMESTAMP"}
        select_expr = [column if column in legacy_columns else defaults[column] for column in copy_columns]
        conn.execute("INSERT INTO representative_contract_plans ("+",".join(copy_columns)+") SELECT "+",".join(select_expr)+" FROM representative_contract_plans_legacy")
        conn.execute("DROP TABLE representative_contract_plans_legacy")
    plan_columns = {row[1] for row in conn.execute("PRAGMA table_info(representative_contract_plans)").fetchall()}
    for column, definition in (("price_per_gb_month", "INTEGER NOT NULL DEFAULT 0"),
                               ("min_gb", "INTEGER NOT NULL DEFAULT 1"),
                               ("max_gb", "INTEGER NOT NULL DEFAULT 0")):
        if column not in plan_columns:
            conn.execute(f"ALTER TABLE representative_contract_plans ADD COLUMN {column} {definition}")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_vpnui_links (
            representative_id INTEGER PRIMARY KEY,
            vpnui_username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_enc TEXT NOT NULL,
            verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    from .representative_finance import ensure_finance_schema
    ensure_finance_schema(conn)
    conn.commit()


def create_representative(
    conn: sqlite3.Connection,
    username: str,
    password: str,
    display_name: str,
    *,
    referral_code: Optional[str] = None,
    permissions_json: str = "{}",
    allowed_protocols_json: str = "[]",
    allowed_inbounds_json: str = "[]",
    price_rules_json: str = "{}",
    brand_name: str = "",
    support_contact: str = "",
    welcome_message: str = "",
    telegram_id: Optional[int] = None,
) -> int:
    username = (username or "").strip()
    display_name = (display_name or "").strip()
    if not 3 <= len(username) <= 64 or not display_name:
        raise ValueError("نام کاربری یا نام نماینده نامعتبر است.")
    code = referral_code or secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:12]
    cur = conn.execute(
        """INSERT INTO representatives
        (username,password_hash,display_name,brand_name,support_contact,welcome_message,
         telegram_id,referral_code,permissions_json,allowed_protocols_json,
         allowed_inbounds_json,price_rules_json)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (username, hash_password(password), display_name, brand_name or display_name,
         support_contact, welcome_message, telegram_id, code, permissions_json,
         allowed_protocols_json, allowed_inbounds_json, price_rules_json),
    )
    conn.commit()
    return int(cur.lastrowid)


def authenticate_representative(
    conn: sqlite3.Connection, username: str, password: str
):
    row = conn.execute(
        "SELECT * FROM representatives WHERE username=? COLLATE NOCASE",
        ((username or "").strip(),),
    ).fetchone()
    if not row or not row["active"] or not verify_password(
        password or "", row["password_hash"]
    ):
        return None
    return row


def attribute_customer(
    conn: sqlite3.Connection, telegram_id: int, referral_code: str
) -> Optional[int]:
    """First valid referral wins; subsequent /start links cannot overwrite it."""
    rep = conn.execute(
        "SELECT id FROM representatives WHERE referral_code=? AND active=1",
        (referral_code,),
    ).fetchone()
    if not rep:
        return None
    cur = conn.execute(
        """UPDATE users SET representative_id=?
        WHERE telegram_id=? AND representative_id IS NULL""",
        (int(rep["id"]), int(telegram_id)),
    )
    conn.commit()
    row = conn.execute(
        "SELECT representative_id FROM users WHERE telegram_id=?",
        (int(telegram_id),),
    ).fetchone()
    return int(row["representative_id"]) if row and row["representative_id"] is not None else None


def transfer_customer(
    conn: sqlite3.Connection, telegram_id: int, representative_id: Optional[int]
) -> None:
    """Explicit ownership transfer; caller must enforce main-admin authorization."""
    if representative_id is not None:
        exists = conn.execute(
            "SELECT 1 FROM representatives WHERE id=? AND active=1",
            (int(representative_id),),
        ).fetchone()
        if not exists:
            raise ValueError("نماینده مقصد فعال نیست.")
    conn.execute(
        "UPDATE users SET representative_id=? WHERE telegram_id=?",
        (representative_id, int(telegram_id)),
    )
    conn.execute(
        "UPDATE orders SET representative_id=? WHERE telegram_id=?",
        (representative_id, int(telegram_id)),
    )
    conn.execute(
        "UPDATE accounts SET representative_id=? WHERE telegram_id=?",
        (representative_id, int(telegram_id)),
    )
    conn.execute(
        "UPDATE representative_ledger SET representative_id=? WHERE order_id IN "
        "(SELECT id FROM orders WHERE telegram_id=?)",
        (representative_id, int(telegram_id)),
    )
    conn.commit()


def scoped_clause(representative_id: Optional[int], column: str = "representative_id"):
    """Return a parameterized ownership predicate; None means main-admin scope."""
    if representative_id is None:
        return "1=1", ()
    if column not in {"representative_id"}:
        raise ValueError("unsupported ownership column")
    return column + "=?", (int(representative_id),)
