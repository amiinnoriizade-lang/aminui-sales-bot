"""Telegram-facing representative portal data and actions.

All representative lookups are scoped by the Telegram account explicitly linked
by an administrator. Financial mutations reuse the shared audited ledger helpers.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import closing

from .resellers import ensure_schema, hash_password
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
        return {"representative": _dict(rep), **{k: int(v or 0) for k, v in values.items()}}


def representative_orders(path: str, representative_id: int, limit: int = 20):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            "SELECT id,telegram_id,username,protocol,amount,status,receipt_file_id,created_at "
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


def representative_list(path: str):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            "SELECT id,display_name,username,telegram_id,active,referral_code "
            "FROM representatives ORDER BY id DESC LIMIT 100"
        ).fetchall()
        return [_dict(row) for row in rows]


def submit_representative_application(path: str, telegram_id: int, full_name: str,
                                      contact: str = "", note: str = ""):
    full_name = " ".join(str(full_name or "").split())
    contact, note = str(contact or "").strip(), str(note or "").strip()
    if not 2 <= len(full_name) <= 100 or len(contact) > 120 or len(note) > 1000:
        raise ValueError("اطلاعات درخواست نمایندگی معتبر نیست.")
    with closing(_db(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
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
            conn.rollback()
            return int(pending["id"])
        cur = conn.execute(
            """INSERT INTO representative_applications
            (telegram_id,full_name,contact,note) VALUES(?,?,?,?)""",
            (int(telegram_id), full_name, contact, note),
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
                (username,password_hash,display_name,brand_name,telegram_id,referral_code)
                VALUES(?,?,?,?,?,?)""",
                (username, hash_password(password), application["full_name"],
                 application["full_name"], telegram_id, referral_code),
            )
            representative_id = int(cur.lastrowid)
            credentials = {"username": username, "password": password,
                           "referral_code": referral_code}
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
