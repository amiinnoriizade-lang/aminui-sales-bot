"""Telegram-facing representative portal data and actions.

All representative lookups are scoped by the Telegram account explicitly linked
by an administrator. Financial mutations reuse the shared audited ledger helpers.
"""
from __future__ import annotations

import calendar
import asyncio
import hashlib
import json
import secrets
import sqlite3
from datetime import datetime, timezone
from contextlib import closing

from .resellers import ensure_schema, hash_password
from .representative_panel import representative_reseller_balance
from .config import load_config
from .plan_catalog import ensure_plan_catalog_schema, manager_plan_catalog_filter
from .representative_finance import (
    available_balance,
    process_settlement,
    request_settlement,
    wallet_balance,
)


def _db(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    return conn


def _dict(row):
    return dict(row) if row is not None else None


def representative_for_telegram(path: str, telegram_id: int):
    with closing(_db(path)) as conn:
        row = conn.execute(
            "SELECT * FROM representatives WHERE telegram_id=? AND active=1",
            (int(telegram_id),),
        ).fetchone()
        return _dict(row)


def permission_enabled(rep: dict, permission: str) -> bool:
    try:
        values = json.loads(rep.get("permissions_json") or "{}")
    except (TypeError, ValueError):
        return False
    return values.get(permission, True) is True


def dashboard(path: str, representative_id: int):
    rid = int(representative_id)
    with closing(_db(path)) as conn:
        rep = conn.execute(
            "SELECT * FROM representatives WHERE id=? AND active=1", (rid,)
        ).fetchone()
        if not rep:
            return None
        values = {
            "customers": conn.execute(
                "SELECT COUNT(*) FROM users WHERE representative_id=?", (rid,)
            ).fetchone()[0],
            "orders": conn.execute(
                "SELECT COUNT(*) FROM orders WHERE representative_id=?", (rid,)
            ).fetchone()[0],
            "active_accounts": conn.execute(
                "SELECT COUNT(*) FROM accounts WHERE representative_id=? AND status='active'",
                (rid,),
            ).fetchone()[0],
            "sales": conn.execute(
                "SELECT COALESCE(SUM(amount),0) FROM orders "
                "WHERE representative_id=? AND status='paid'", (rid,)
            ).fetchone()[0],
            "commission": conn.execute(
                "SELECT COALESCE(SUM(amount),0) FROM representative_finance_ledger "
                "WHERE representative_id=? AND entry_type='commission'", (rid,)
            ).fetchone()[0],
            "wallet": wallet_balance(conn, rid),
            "available": available_balance(conn, rid),
            "credit_limit": int(rep["credit_limit"] or 0),
        }
        result = {"representative": _dict(rep), **{k: int(v or 0) for k, v in values.items()}}
    # dashboard() is called via asyncio.to_thread from the Telegram handler;
    # use VPN-UI as the sole source of truth for shared allocated volume.
    try:
        result["reseller_balance"] = asyncio.run(
            representative_reseller_balance(load_config(), rid)
        )
        result["reseller_balance_error"] = ""
    except Exception as exc:
        result["reseller_balance"] = None
        result["reseller_balance_error"] = str(exc)[:180]
    return result


def representative_orders(path: str, representative_id: int, limit: int = 20):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            "SELECT id,telegram_id,username,protocol,volume_gb,months,amount,status,receipt_file_id,created_at "
            "FROM orders WHERE representative_id=? ORDER BY id DESC LIMIT ?",
            (int(representative_id), max(1, min(int(limit), 50))),
        ).fetchall()
        return [_dict(row) for row in rows]


def representative_order_receipt(path: str, representative_id: int, order_id: int):
    with closing(_db(path)) as conn:
        row = conn.execute(
            "SELECT receipt_file_id,username,amount,status FROM orders "
            "WHERE id=? AND representative_id=?",
            (int(order_id), int(representative_id)),
        ).fetchone()
        return _dict(row)


def representative_customers(path: str, representative_id: int, limit: int = 30):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            """SELECT u.telegram_id,u.username,u.first_seen,
            (SELECT COUNT(*) FROM orders o WHERE o.telegram_id=u.telegram_id
             AND o.representative_id=u.representative_id) AS order_count,
            (SELECT COUNT(*) FROM accounts a WHERE a.telegram_id=u.telegram_id
             AND a.representative_id=u.representative_id AND a.status='active') AS active_accounts
            FROM users u WHERE u.representative_id=?
            ORDER BY u.first_seen DESC LIMIT ?""",
            (int(representative_id), max(1, min(int(limit), 50))),
        ).fetchall()
        return [_dict(row) for row in rows]


def representative_accounts(path: str, representative_id: int, limit: int = 30):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            "SELECT id,telegram_id,username,protocol,volume_gb,expiry_ms,status "
            "FROM accounts WHERE representative_id=? ORDER BY id DESC LIMIT ?",
            (int(representative_id), max(1, min(int(limit), 50))),
        ).fetchall()
        return [_dict(row) for row in rows]


def representative_finances(path: str, representative_id: int):
    rid = int(representative_id)
    with closing(_db(path)) as conn:
        ledger = conn.execute(
            "SELECT entry_type,amount,description,created_at FROM representative_finance_ledger "
            "WHERE representative_id=? ORDER BY id DESC LIMIT 12", (rid,)
        ).fetchall()
        settlements = conn.execute(
            "SELECT id,amount,status,note,created_at FROM representative_settlements "
            "WHERE representative_id=? ORDER BY id DESC LIMIT 10", (rid,)
        ).fetchall()
        return {
            "wallet": wallet_balance(conn, rid),
            "available": available_balance(conn, rid),
            "ledger": [_dict(row) for row in ledger],
            "settlements": [_dict(row) for row in settlements],
        }


def representative_performance(path: str, representative_id: int):
    rid = int(representative_id)
    with closing(_db(path)) as conn:
        rows = conn.execute(
            """SELECT date(created_at) AS day,COUNT(*) AS orders,
            COALESCE(SUM(CASE WHEN status='paid' THEN amount ELSE 0 END),0) AS sales
            FROM orders WHERE representative_id=?
            AND created_at>=datetime('now','-30 days')
            GROUP BY date(created_at) ORDER BY day DESC LIMIT 30""",
            (rid,),
        ).fetchall()
        summary = conn.execute(
            """SELECT
            COALESCE(SUM(CASE WHEN status='paid' THEN amount ELSE 0 END),0) AS sales,
            SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END) AS successful_orders,
            SUM(CASE WHEN status IN ('awaiting_receipt','review','processing','unknown') THEN 1 ELSE 0 END) AS open_orders
            FROM orders WHERE representative_id=?""", (rid,)
        ).fetchone()
        commissions = conn.execute(
            "SELECT COALESCE(SUM(amount),0) FROM representative_finance_ledger "
            "WHERE representative_id=? AND entry_type='commission'", (rid,)
        ).fetchone()[0]
        return {
            "sales": int(summary["sales"] or 0),
            "successful_orders": int(summary["successful_orders"] or 0),
            "open_orders": int(summary["open_orders"] or 0),
            "commission": int(commissions or 0),
            "daily": [_dict(row) for row in rows],
        }


def representative_prices(path: str, representative_id: int):
    rid = int(representative_id)
    with closing(_db(path)) as conn:
        rep = conn.execute(
            "SELECT price_rules_json FROM representatives WHERE id=? AND active=1",
            (rid,),
        ).fetchone()
        if not rep:
            return None
        try:
            defaults = json.loads(rep["price_rules_json"] or "{}")
        except (TypeError, ValueError):
            defaults = {}
        rows = conn.execute(
            "SELECT scope_type,scope_key,price FROM representative_price_rules "
            "WHERE representative_id=? AND enabled=1 ORDER BY scope_type,scope_key",
            (rid,),
        ).fetchall()
        return {"defaults": defaults, "rules": [_dict(row) for row in rows]}


def create_settlement_request(path: str, telegram_id: int, amount: int, note: str = ""):
    with closing(_db(path)) as conn:
        rep = conn.execute(
            "SELECT id FROM representatives WHERE telegram_id=? AND active=1",
            (int(telegram_id),),
        ).fetchone()
        if not rep:
            raise ValueError("حساب نمایندگی فعال و متصل پیدا نشد.")
        return request_settlement(conn, int(rep["id"]), int(amount), note)


def pending_settlements(path: str, limit: int = 20):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            """SELECT s.id,s.representative_id,s.amount,s.note,s.created_at,r.display_name
            FROM representative_settlements s JOIN representatives r ON r.id=s.representative_id
            WHERE s.status='pending' ORDER BY s.id ASC LIMIT ?""",
            (max(1, min(int(limit), 50)),),
        ).fetchall()
        return [_dict(row) for row in rows]


def review_settlement(path: str, settlement_id: int, approve: bool, actor: str, note: str = ""):
    with closing(_db(path)) as conn:
        process_settlement(conn, int(settlement_id), bool(approve), str(actor), note)


def link_representative_telegram(path: str, representative_id: int, telegram_id: int, actor: str):
    telegram_id = int(telegram_id)
    if telegram_id <= 0:
        raise ValueError("شناسه تلگرام باید عدد مثبت باشد.")
    with closing(_db(path)) as conn:
        rep = conn.execute(
            "SELECT id FROM representatives WHERE id=? AND active=1",
            (int(representative_id),),
        ).fetchone()
        if not rep:
            raise ValueError("نماینده فعال پیدا نشد.")
        other = conn.execute(
            "SELECT id FROM representatives WHERE telegram_id=? AND id<>?",
            (telegram_id, int(representative_id)),
        ).fetchone()
        if other:
            raise ValueError("این شناسه تلگرام قبلاً به نماینده دیگری متصل شده است.")
        conn.execute(
            "UPDATE representatives SET telegram_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (telegram_id, int(representative_id)),
        )
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'admin',?,'telegram_link','representative',?,?)""",
            (int(representative_id), str(actor)[:120], str(representative_id),
             "telegram_id=" + str(telegram_id)),
        )
        conn.commit()



def issue_representative_telegram_token(path: str, representative_id: int, actor: str,
                                        lifetime_minutes: int = 30) -> str:
    """Create a short-lived, single-use Telegram deep-link token."""
    raw = secrets.token_urlsafe(24)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    with closing(_db(path)) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS representative_telegram_link_tokens (
            token_hash TEXT PRIMARY KEY,
            representative_id INTEGER NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at TEXT NOT NULL
        )""")
        conn.execute("DELETE FROM representative_telegram_link_tokens WHERE expires_at<=?",
                     (datetime.now(timezone.utc).isoformat(),))
        rep = conn.execute(
            "SELECT id FROM representatives WHERE id=? AND active=1",
            (int(representative_id),),
        ).fetchone()
        if not rep:
            raise ValueError("نماینده فعال پیدا نشد.")
        expiry = datetime.now(timezone.utc).timestamp() + max(5, min(int(lifetime_minutes), 60)) * 60
        expires_at = datetime.fromtimestamp(expiry, timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO representative_telegram_link_tokens(token_hash,representative_id,created_by,expires_at) VALUES(?,?,?,?)",
            (digest, int(representative_id), str(actor)[:120], expires_at),
        )
        conn.commit()
    return raw


def consume_representative_telegram_token(path: str, raw_token: str, telegram_id: int):
    """Atomically consume a one-time token and bind the sender's real Telegram ID."""
    raw_token = str(raw_token or "").strip()
    telegram_id = int(telegram_id)
    if not raw_token or len(raw_token) > 128 or telegram_id <= 0:
        return None
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with closing(_db(path)) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS representative_telegram_link_tokens (
            token_hash TEXT PRIMARY KEY,
            representative_id INTEGER NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at TEXT NOT NULL
        )""")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT t.representative_id,t.created_by,r.display_name
            FROM representative_telegram_link_tokens t
            JOIN representatives r ON r.id=t.representative_id
            WHERE t.token_hash=? AND t.expires_at>? AND r.active=1""",
            (digest, datetime.now(timezone.utc).isoformat())).fetchone()
        if not row:
            conn.rollback()
            return None
        duplicate = conn.execute(
            "SELECT id FROM representatives WHERE telegram_id=? AND id<>?",
            (telegram_id, int(row["representative_id"])),
        ).fetchone()
        if duplicate:
            conn.rollback()
            raise ValueError("این حساب تلگرام قبلاً به نماینده دیگری متصل شده است.")
        conn.execute(
            "UPDATE representatives SET telegram_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND active=1",
            (telegram_id, int(row["representative_id"])),
        )
        conn.execute("""INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'admin',?,'telegram_link','representative',?,?)""",
            (int(row["representative_id"]), str(row["created_by"])[:120],
             str(row["representative_id"]), "telegram_id=" + str(telegram_id) + ";method=deep_link"))
        conn.execute("DELETE FROM representative_telegram_link_tokens WHERE token_hash=?", (digest,))
        conn.commit()
        return {"id": int(row["representative_id"]), "display_name": row["display_name"],
                "telegram_id": telegram_id}


def unlink_representative_telegram(path: str, representative_id: int, actor: str):
    with closing(_db(path)) as conn:
        row = conn.execute(
            "SELECT telegram_id FROM representatives WHERE id=?",
            (int(representative_id),),
        ).fetchone()
        if not row:
            raise ValueError("نماینده پیدا نشد.")
        old_id = row["telegram_id"]
        conn.execute(
            "UPDATE representatives SET telegram_id=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (int(representative_id),),
        )
        conn.execute("""INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'admin',?,'telegram_unlink','representative',?,?)""",
            (int(representative_id), str(actor)[:120], str(representative_id),
             "previous_telegram_id=" + str(old_id or "")))
        conn.execute(
            "DELETE FROM representative_telegram_link_tokens WHERE representative_id=?",
            (int(representative_id),),
        )
        conn.commit()


def representative_list(path: str):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            "SELECT id,display_name,username,telegram_id,active,referral_code "
            "FROM representatives ORDER BY id DESC LIMIT 100"
        ).fetchall()
        return [_dict(row) for row in rows]


def representative_application_plans(path: str):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            "SELECT id,name,description,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts,"
            "price_per_gb_month,min_gb,max_gb FROM representative_contract_plans WHERE enabled=1 ORDER BY id"
        ).fetchall()
        return [_dict(row) for row in rows]


def submit_representative_application(path: str, telegram_id: int, full_name: str,
                                      contact: str = "", note: str = "",
                                      contract_plan_id: int | None = None,
                                      requested_quantity: int = 1):
    full_name = " ".join(str(full_name or "").split())
    contact, note = str(contact or "").strip(), str(note or "").strip()
    if not 2 <= len(full_name) <= 100 or len(contact) > 120 or len(note) > 1000:
        raise ValueError("اطلاعات درخواست نمایندگی معتبر نیست.")
    with closing(_db(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        selected_plan = None
        if contract_plan_id is not None:
            selected_plan = conn.execute("SELECT * FROM representative_contract_plans WHERE id=? AND enabled=1", (int(contract_plan_id),)).fetchone()
            if not selected_plan:
                conn.rollback()
                raise ValueError("پلن نمایندگی انتخاب‌شده دیگر فعال نیست؛ دوباره درخواست دهید.")
            if selected_plan["plan_type"] == "per_account":
                if int(requested_quantity) < int(selected_plan["min_accounts"]) or (int(selected_plan["max_accounts"] or 0) > 0 and int(requested_quantity) > int(selected_plan["max_accounts"])):
                    conn.rollback()
                    raise ValueError("تعداد اکانت در محدوده پلن نمایندگی نیست.")
            elif selected_plan["plan_type"] == "volume":
                max_gb = int(selected_plan["max_gb"] or 0)
                if int(requested_quantity) < int(selected_plan["min_gb"]) or int(requested_quantity) > 10**9 or (max_gb and int(requested_quantity) > max_gb):
                    conn.rollback()
                    raise ValueError("حجم در محدوده پلن حجمی نمایندگی نیست.")
            else:
                requested_quantity = 1
        existing = conn.execute(
            "SELECT id FROM representatives WHERE telegram_id=? AND active=1",
            (int(telegram_id),),
        ).fetchone()
        if existing:
            conn.rollback()
            raise ValueError("برای حساب شما نمایندگی فعال وجود دارد.")
        pending = conn.execute(
            "SELECT id FROM representative_applications WHERE telegram_id=? AND status='pending'",
            (int(telegram_id),),
        ).fetchone()
        if pending:
            conn.execute(
                """UPDATE representative_applications SET full_name=?,contact=?,note=?,
                contract_plan_id=?,requested_quantity=? WHERE id=? AND status='pending'""",
                (full_name, contact, note,
                 int(contract_plan_id) if contract_plan_id is not None else None,
                 int(requested_quantity), int(pending["id"])),
            )
            conn.commit()
            return int(pending["id"])
        cur = conn.execute(
            """INSERT INTO representative_applications
            (telegram_id,full_name,contact,note,contract_plan_id,requested_quantity)
            VALUES(?,?,?,?,?,?)""",
            (int(telegram_id), full_name, contact, note,
             int(contract_plan_id) if contract_plan_id is not None else None,
             int(requested_quantity)),
        )
        application_id = int(cur.lastrowid)
        conn.commit()
        return application_id


def review_representative_application(path: str, application_id: int, approve: bool,
                                      actor: str):
    with closing(_db(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        application = conn.execute(
            "SELECT * FROM representative_applications WHERE id=? AND status='pending'",
            (int(application_id),),
        ).fetchone()
        if not application:
            conn.rollback()
            raise ValueError("درخواست پیدا نشد یا قبلاً بررسی شده است.")
        credentials = None
        representative_id = None
        if approve:
            telegram_id = int(application["telegram_id"])
            linked = conn.execute(
                "SELECT id FROM representatives WHERE telegram_id=?",
                (telegram_id,),
            ).fetchone()
            if linked:
                conn.rollback()
                raise ValueError("این شناسه تلگرام قبلاً به یک نمایندگی متصل شده است.")
            username = "tg" + str(telegram_id)
            password = secrets.token_urlsafe(18)
            referral_code = secrets.token_urlsafe(9).replace("-", "").replace("_", "").upper()[:12]
            cur = conn.execute(
                """INSERT INTO representatives
                (username,password_hash,display_name,brand_name,telegram_id,referral_code,permissions_json)
                VALUES(?,?,?,?,?,?,?)""",
                (username, hash_password(password), application["full_name"],
                 application["full_name"], telegram_id, referral_code,
                 json.dumps({"sales": True, "orders.view": True, "customers.view": True,
                             "accounts.view": True, "finance.view": True, "finance.request": True,
                             "performance.view": True}, separators=(",", ":"))),
            )
            representative_id = int(cur.lastrowid)
            credentials = {"username": username, "password": password,
                           "referral_code": referral_code}
            if application["contract_plan_id"] is not None:
                plan = conn.execute(
                    "SELECT * FROM representative_contract_plans WHERE id=? AND enabled=1",
                    (int(application["contract_plan_id"]),),
                ).fetchone()
                if not plan:
                    conn.rollback()
                    raise ValueError("پلن انتخابی این درخواست غیرفعال شده است؛ مدیر باید پلن معتبر دیگری اختصاص دهد.")
                quantity = int(application["requested_quantity"] or 1)
                if plan["plan_type"] == "monthly":
                    quantity, amount = 1, int(plan["price"])
                elif plan["plan_type"] == "per_account":
                    if quantity < int(plan["min_accounts"]) or (int(plan["max_accounts"] or 0) > 0 and quantity > int(plan["max_accounts"])):
                        conn.rollback()
                        raise ValueError("تعداد درخواستی با محدوده فعلی پلن نمایندگی سازگار نیست.")
                    amount = int(plan["price_per_account"]) * quantity
                else:
                    max_gb = int(plan["max_gb"] or 0)
                    if quantity < int(plan["min_gb"]) or quantity > 10**9 or (max_gb and quantity > max_gb):
                        conn.rollback()
                        raise ValueError("حجم درخواستی با محدوده فعلی پلن حجمی سازگار نیست.")
                    amount = int(plan["price_per_gb_month"]) * quantity * int(plan["duration_months"])
                if amount <= 0 or amount > 10**12:
                    conn.rollback()
                    raise ValueError("مبلغ قرارداد نمایندگی نامعتبر است.")
                starts = datetime.now(timezone.utc)
                month_index = starts.month - 1 + int(plan["duration_months"])
                expiry_year = starts.year + month_index // 12
                expiry_month = month_index % 12 + 1
                expiry_day = min(starts.day, calendar.monthrange(expiry_year, expiry_month)[1])
                expires = starts.replace(year=expiry_year, month=expiry_month, day=expiry_day)
                cur_contract = conn.execute("""INSERT INTO representative_contracts
                    (representative_id,plan_id,quantity,amount,status,starts_at,expires_at,assigned_by,note)
                    VALUES(?,?,?,?,'active',?,?,?,?)""",
                    (representative_id, int(plan["id"]), quantity, amount,
                     starts.isoformat(), expires.isoformat(), str(actor)[:120],
                     "تخصیص پلن انتخاب‌شده در درخواست نمایندگی"))
                conn.execute("""INSERT INTO representative_audit
                    (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
                    VALUES(?,'admin',?,'contract_assigned','representative_contract',?,?)""",
                    (representative_id, str(actor)[:120], str(cur_contract.lastrowid),
                     f'plan={plan["id"]};quantity={quantity};amount={amount};application={application_id}'))
                credentials["contract"] = {
                    "plan_name": plan["name"], "plan_type": plan["plan_type"],
                    "quantity": quantity, "amount": amount,
                    "duration_months": int(plan["duration_months"]),
                    "price_per_gb_month": int(plan["price_per_gb_month"] or 0) if plan["plan_type"] == "volume" else 0,
                    "expires_at": expires.isoformat(),
                }
        conn.execute(
            """UPDATE representative_applications SET status=?,representative_id=?,
            reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'""",
            ("approved" if approve else "rejected", representative_id,
             str(actor)[:120], int(application_id)),
        )
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'admin',? ,?,'representative_application',?,?)""",
            (representative_id, str(actor)[:120],
             "application_approved" if approve else "application_rejected",
             str(application_id), "telegram_id=" + str(application["telegram_id"])),
        )
        conn.commit()
        return {"telegram_id": int(application["telegram_id"]),
                "full_name": application["full_name"],
                "representative_id": representative_id,
                "credentials": credentials}


def set_representative_markup(path: str, telegram_id: int, percent: float):
    """Set tenant-scoped global markup or discount percentage."""
    value = float(percent)
    if not -100 <= value <= 500:
        raise ValueError("افزایش باید حداکثر ۵۰۰٪ و تخفیف حداکثر ۱۰۰٪ باشد.")
    with closing(_db(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT id,price_rules_json FROM representatives WHERE telegram_id=? AND active=1", (int(telegram_id),)).fetchone()
        if not row:
            conn.rollback()
            raise ValueError("نمایندگی فعال و متصل پیدا نشد.")
        try:
            rules = json.loads(row["price_rules_json"] or "{}")
        except (TypeError, ValueError):
            rules = {}
        rules["markup_percent"] = max(0.0, value)
        rules["discount_percent"] = abs(min(0.0, value))
        conn.execute("UPDATE representatives SET price_rules_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (json.dumps(rules, ensure_ascii=False, separators=(",", ":")), int(row["id"])))
        conn.execute("""INSERT INTO representative_audit (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail) VALUES(?,'representative',?,'price_markup_updated','pricing',?,?)""", (int(row["id"]), str(telegram_id), str(row["id"]), f"percent={value:g}"))
        conn.commit()


def set_representative_price_rule(path: str, telegram_id: int, scope_type: str, scope_key: str, price: int):
    """Upsert an exact price rule scoped to one representative."""
    scope_type = str(scope_type or "").strip().lower()
    scope_key = str(scope_key or "").strip()
    price = int(price)
    if scope_type not in ("plan", "protocol", "inbound"):
        raise ValueError("نوع باید plan یا protocol یا inbound باشد.")
    if not scope_key or len(scope_key) > 80 or not 1 <= price <= 10**12:
        raise ValueError("شناسه یا قیمت نامعتبر است.")
    with closing(_db(path)) as conn:
        if scope_type == "plan":
            ensure_plan_catalog_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        rep = conn.execute("SELECT id,allowed_protocols_json,allowed_inbounds_json FROM representatives WHERE telegram_id=? AND active=1", (int(telegram_id),)).fetchone()
        if not rep:
            conn.rollback()
            raise ValueError("نمایندگی فعال و متصل پیدا نشد.")
        if scope_type == "plan":
            if not conn.execute(
                "SELECT 1 FROM plans p WHERE p.code=? AND " + manager_plan_catalog_filter("p"),
                (scope_key,),
            ).fetchone():
                conn.rollback()
                raise ValueError("کد پلن در فهرست پلن‌های مدیر پیدا نشد.")
        elif scope_type == "protocol":
            from .protocols import SUPPORTED_PROTOCOLS
            scope_key = scope_key.lower()
            if scope_key not in SUPPORTED_PROTOCOLS:
                conn.rollback()
                raise ValueError("پروتکل پشتیبانی نمی‌شود.")
            try:
                allowed = json.loads(rep["allowed_protocols_json"] or "[]")
            except (TypeError, ValueError):
                allowed = []
            if allowed and scope_key not in allowed:
                conn.rollback()
                raise ValueError("این پروتکل در قرارداد نمایندگی شما مجاز نیست.")
        else:
            if not scope_key.isdigit() or int(scope_key) <= 0:
                conn.rollback()
                raise ValueError("شناسه Inbound باید عدد مثبت باشد.")
            try:
                allowed = {int(x) for x in json.loads(rep["allowed_inbounds_json"] or "[]")}
            except (TypeError, ValueError):
                allowed = set()
            if allowed and int(scope_key) not in allowed:
                conn.rollback()
                raise ValueError("این Inbound در قرارداد نمایندگی شما مجاز نیست.")
        conn.execute("""INSERT INTO representative_price_rules (representative_id,scope_type,scope_key,price,enabled) VALUES(?,?,?,?,1) ON CONFLICT(representative_id,scope_type,scope_key) DO UPDATE SET price=excluded.price,enabled=1,updated_at=CURRENT_TIMESTAMP""", (int(rep["id"]), scope_type, scope_key, price))
        conn.execute("""INSERT INTO representative_audit (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail) VALUES(?,'representative',?,'price_rule_saved','price_rule',?,?)""", (int(rep["id"]), str(telegram_id), f"{scope_type}:{scope_key}", f"price={price}"))
        conn.commit()
