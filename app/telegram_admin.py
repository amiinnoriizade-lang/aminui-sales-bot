"""Admin Telegram workflows for CRM, promotions, and support inbox."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing


def _db(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS customer_notes(
            id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL,
            note TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS customer_tags(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS customer_tag_assignments(
            telegram_id INTEGER NOT NULL, tag_id INTEGER NOT NULL,
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(telegram_id,tag_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS promotion_codes(
            code TEXT PRIMARY KEY COLLATE NOCASE,
            discount_type TEXT NOT NULL CHECK(discount_type IN ('percent','fixed')),
            discount_value INTEGER NOT NULL CHECK(discount_value>0),
            max_uses INTEGER, starts_at TEXT, ends_at TEXT,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS promotion_redemptions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL COLLATE NOCASE,
            telegram_id INTEGER NOT NULL, order_id INTEGER NOT NULL UNIQUE,
            discount_amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'reserved',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(code,telegram_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS support_messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL,
            message TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(support_messages)")}
    for name, definition in (
        ("admin_reply", "TEXT"),
        ("replied_at", "TEXT"),
        ("status", "TEXT NOT NULL DEFAULT 'open'"),
        ("priority", "TEXT NOT NULL DEFAULT 'normal'"),
        ("category", "TEXT NOT NULL DEFAULT 'general'"),
        ("assigned_to", "TEXT NOT NULL DEFAULT ''"),
    ):
        if name not in columns:
            conn.execute(f"ALTER TABLE support_messages ADD COLUMN {name} {definition}")
    conn.commit()
    return conn


def customer_search(path: str, query: str, limit: int = 10):
    query = (query or "").strip()[:100]
    if not query:
        return []
    with closing(_db(path)) as conn:
        rows = conn.execute(
            """SELECT u.telegram_id,u.username,u.first_name,u.last_name,u.first_seen,u.last_seen,
            (SELECT COUNT(*) FROM orders o WHERE o.telegram_id=u.telegram_id) order_count,
            (SELECT COUNT(*) FROM accounts a WHERE a.telegram_id=u.telegram_id) account_count,
            (SELECT COALESCE(SUM(amount),0) FROM orders o
             WHERE o.telegram_id=u.telegram_id AND o.status='paid') paid_total
            FROM users u WHERE CAST(u.telegram_id AS TEXT) LIKE ?
            OR COALESCE(u.username,'') LIKE ? OR COALESCE(u.first_name,'') LIKE ?
            OR COALESCE(u.last_name,'') LIKE ?
            ORDER BY u.first_seen DESC LIMIT ?""",
            (f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%", max(1, min(int(limit), 20))),
        ).fetchall()
        return [dict(row) for row in rows]


def customer_profile(path: str, telegram_id: int):
    uid = int(telegram_id)
    with closing(_db(path)) as conn:
        user = conn.execute("SELECT * FROM users WHERE telegram_id=?", (uid,)).fetchone()
        if not user:
            return None
        orders = conn.execute(
            "SELECT id,username,protocol,volume_gb,months,amount,status,created_at FROM orders "
            "WHERE telegram_id=? ORDER BY id DESC LIMIT 10", (uid,)
        ).fetchall()
        accounts = conn.execute(
            "SELECT id,username,protocol,volume_gb,expiry_ms,status FROM accounts "
            "WHERE telegram_id=? ORDER BY id DESC LIMIT 10", (uid,)
        ).fetchall()
        notes = conn.execute(
            "SELECT note,created_by,created_at FROM customer_notes "
            "WHERE telegram_id=? ORDER BY id DESC LIMIT 10", (uid,)
        ).fetchall()
        tags = conn.execute(
            """SELECT t.id,t.name FROM customer_tag_assignments a
            JOIN customer_tags t ON t.id=a.tag_id WHERE a.telegram_id=? ORDER BY t.name""",
            (uid,),
        ).fetchall()
        return {
            "user": dict(user),
            "orders": [dict(row) for row in orders],
            "accounts": [dict(row) for row in accounts],
            "notes": [dict(row) for row in notes],
            "tags": [dict(row) for row in tags],
        }


def customer_add_note(path: str, telegram_id: int, note: str, actor: str):
    note = (note or "").strip()
    if not note or len(note) > 2000:
        raise ValueError("یادداشت باید بین ۱ تا ۲۰۰۰ نویسه باشد.")
    with closing(_db(path)) as conn:
        if not conn.execute("SELECT 1 FROM users WHERE telegram_id=?", (int(telegram_id),)).fetchone():
            raise ValueError("مشتری پیدا نشد.")
        conn.execute(
            "INSERT INTO customer_notes(telegram_id,note,created_by) VALUES(?,?,?)",
            (int(telegram_id), note, str(actor)[:120]),
        )
        conn.commit()


def customer_add_tags(path: str, telegram_id: int, raw_tags: str, actor: str):
    values = []
    for value in (raw_tags or "").split(","):
        name = " ".join(value.strip().split())
        if name and name.casefold() not in {x.casefold() for x in values}:
            values.append(name)
    if not values or len(values) > 12 or any(len(name) > 32 for name in values):
        raise ValueError("بین ۱ تا ۱۲ برچسب با حداکثر ۳۲ نویسه مجاز است.")
    with closing(_db(path)) as conn:
        if not conn.execute("SELECT 1 FROM users WHERE telegram_id=?", (int(telegram_id),)).fetchone():
            raise ValueError("مشتری پیدا نشد.")
        for name in values:
            conn.execute("INSERT OR IGNORE INTO customer_tags(name) VALUES(?)", (name,))
            tag = conn.execute("SELECT id FROM customer_tags WHERE name=? COLLATE NOCASE", (name,)).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO customer_tag_assignments(telegram_id,tag_id,created_by) VALUES(?,?,?)",
                (int(telegram_id), int(tag["id"]), str(actor)[:120]),
            )
        conn.commit()


def promotions_list(path: str):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            """SELECT p.code,p.discount_type,p.discount_value,p.max_uses,p.starts_at,
            p.ends_at,p.enabled,p.created_at,
            COUNT(CASE WHEN r.status IN ('reserved','used') THEN 1 END) uses
            FROM promotion_codes p LEFT JOIN promotion_redemptions r ON r.code=p.code
            GROUP BY p.code ORDER BY p.created_at DESC LIMIT 100"""
        ).fetchall()
        return [dict(row) for row in rows]


def promotion_create(path: str, code: str, discount_type: str, value: int, max_uses=None,
                     starts_at=None, ends_at=None):
    code = (code or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,40}", code):
        raise ValueError("کد باید ۳ تا ۴۰ نویسه و شامل حروف انگلیسی/عدد/_/- باشد.")
    value = int(value)
    if discount_type not in ("percent", "fixed") or not 1 <= value <= 10**9:
        raise ValueError("نوع یا مقدار تخفیف نامعتبر است.")
    if discount_type == "percent" and value > 90:
        raise ValueError("تخفیف درصدی نمی‌تواند بیشتر از ۹۰ درصد باشد.")
    if max_uses not in (None, ""):
        max_uses = int(max_uses)
        if not 0 <= max_uses <= 1_000_000:
            raise ValueError("حداکثر استفاده باید صفر یا بین ۱ تا یک میلیون باشد.")
        if max_uses == 0:
            max_uses = None
    else:
        max_uses = None
    starts_at = (starts_at or "").strip().replace("T", " ") or None
    ends_at = (ends_at or "").strip().replace("T", " ") or None
    if starts_at and ends_at and starts_at >= ends_at:
        raise ValueError("زمان پایان باید بعد از زمان شروع باشد.")
    with closing(_db(path)) as conn:
        try:
            conn.execute(
                """INSERT INTO promotion_codes
                (code,discount_type,discount_value,max_uses,starts_at,ends_at)
                VALUES(?,?,?,?,?,?)""",
                (code, discount_type, value, max_uses, starts_at, ends_at),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("این کد تخفیف قبلاً ثبت شده است.") from exc
    return code


def promotion_toggle(path: str, code: str):
    with closing(_db(path)) as conn:
        cur = conn.execute(
            "UPDATE promotion_codes SET enabled=CASE enabled WHEN 1 THEN 0 ELSE 1 END WHERE code=?",
            ((code or "").strip().upper(),),
        )
        conn.commit()
        if cur.rowcount != 1:
            raise ValueError("کد تخفیف پیدا نشد.")
        return conn.execute(
            "SELECT enabled FROM promotion_codes WHERE code=?",
            ((code or "").strip().upper(),),
        ).fetchone()[0]


def support_list(path: str, status: str = "open", limit: int = 20):
    if status not in ("all", "open", "in_progress", "answered", "closed"):
        raise ValueError("فیلتر وضعیت پشتیبانی نامعتبر است.")
    with closing(_db(path)) as conn:
        sql = "SELECT id,telegram_id,message,created_at,status,priority,category,assigned_to FROM support_messages"
        params = ()
        if status != "all":
            sql += " WHERE status=?"
            params = (status,)
        sql += " ORDER BY CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END,id DESC LIMIT ?"
        rows = conn.execute(sql, params + (max(1, min(int(limit), 50)),)).fetchall()
        return [dict(row) for row in rows]


def support_detail(path: str, message_id: int):
    with closing(_db(path)) as conn:
        row = conn.execute("SELECT * FROM support_messages WHERE id=?", (int(message_id),)).fetchone()
        return dict(row) if row else None


def support_update(path: str, message_id: int, status: str, priority: str,
                   category: str, assigned_to: str = ""):
    if status not in ("open", "in_progress", "answered", "closed"):
        raise ValueError("وضعیت تیکت نامعتبر است.")
    if priority not in ("low", "normal", "high", "urgent"):
        raise ValueError("اولویت تیکت نامعتبر است.")
    if category not in ("general", "payment", "technical", "account"):
        raise ValueError("دسته‌بندی تیکت نامعتبر است.")
    assigned_to = (assigned_to or "").strip()[:80]
    with closing(_db(path)) as conn:
        cur = conn.execute(
            "UPDATE support_messages SET status=?,priority=?,category=?,assigned_to=? WHERE id=?",
            (status, priority, category, assigned_to, int(message_id)),
        )
        conn.commit()
        if cur.rowcount != 1:
            raise ValueError("تیکت پیدا نشد.")


def support_save_reply(path: str, message_id: int, reply: str):
    reply = (reply or "").strip()
    if not reply or len(reply) > 3000:
        raise ValueError("پاسخ باید بین ۱ تا ۳۰۰۰ نویسه باشد.")
    with closing(_db(path)) as conn:
        cur = conn.execute(
            "UPDATE support_messages SET admin_reply=?,replied_at=CURRENT_TIMESTAMP,status='answered' WHERE id=?",
            (reply, int(message_id)),
        )
        conn.commit()
        if cur.rowcount != 1:
            raise ValueError("تیکت پیدا نشد.")


def customer_remove_tag(path: str, telegram_id: int, tag_id: int):
    with closing(_db(path)) as conn:
        cur = conn.execute(
            "DELETE FROM customer_tag_assignments WHERE telegram_id=? AND tag_id=?",
            (int(telegram_id), int(tag_id)),
        )
        conn.commit()
        return cur.rowcount == 1
