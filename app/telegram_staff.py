"""Telegram identity binding and permission checks for existing web-panel staff."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing


def _db(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS admin_users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            permissions_json TEXT NOT NULL DEFAULT '[]',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(admin_users)")}
    if "telegram_id" not in columns:
        conn.execute("ALTER TABLE admin_users ADD COLUMN telegram_id INTEGER")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS web_audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    return conn


def staff_for_telegram(path: str, telegram_id: int):
    with closing(_db(path)) as conn:
        row = conn.execute(
            "SELECT id,username,permissions_json,active,telegram_id FROM admin_users "
            "WHERE telegram_id=? AND active=1",
            (int(telegram_id),),
        ).fetchone()
        return dict(row) if row else None


def staff_permissions(staff: dict):
    try:
        raw = json.loads(staff.get("permissions_json") or "[]")
    except (TypeError, ValueError):
        return set()
    if isinstance(raw, list):
        return {str(value) for value in raw}
    if isinstance(raw, dict):
        return {str(key) for key, enabled in raw.items() if enabled is True}
    return set()


def staff_has_permission(path: str, telegram_id: int, permission: str) -> bool:
    staff = staff_for_telegram(path, telegram_id)
    return bool(staff and permission in staff_permissions(staff))


def staff_list(path: str):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            "SELECT id,username,permissions_json,active,telegram_id,created_at "
            "FROM admin_users ORDER BY id DESC LIMIT 100"
        ).fetchall()
        return [dict(row) for row in rows]


def link_staff_telegram(path: str, staff_id: int, telegram_id: int, actor: str):
    telegram_id = int(telegram_id)
    if telegram_id <= 0:
        raise ValueError("شناسه تلگرام باید عدد مثبت باشد.")
    with closing(_db(path)) as conn:
        staff = conn.execute(
            "SELECT id,username FROM admin_users WHERE id=?", (int(staff_id),)
        ).fetchone()
        if not staff:
            raise ValueError("حساب اپراتور پیدا نشد.")
        other = conn.execute(
            "SELECT id FROM admin_users WHERE telegram_id=? AND id<>?",
            (telegram_id, int(staff_id)),
        ).fetchone()
        if other:
            raise ValueError("این شناسه تلگرام قبلاً به اپراتور دیگری متصل شده است.")
        conn.execute(
            "UPDATE admin_users SET telegram_id=? WHERE id=?",
            (telegram_id, int(staff_id)),
        )
        conn.execute(
            "INSERT INTO web_audit(action,detail) VALUES(?,?)",
            ("admin.telegram_link", f"staff={staff['username']}; telegram_id={telegram_id}; actor={str(actor)[:80]}"),
        )
        conn.commit()


def unlink_staff_telegram(path: str, staff_id: int, actor: str):
    with closing(_db(path)) as conn:
        staff = conn.execute(
            "SELECT id,username FROM admin_users WHERE id=?", (int(staff_id),)
        ).fetchone()
        if not staff:
            raise ValueError("حساب اپراتور پیدا نشد.")
        conn.execute("UPDATE admin_users SET telegram_id=NULL WHERE id=?", (int(staff_id),))
        conn.execute(
            "INSERT INTO web_audit(action,detail) VALUES(?,?)",
            ("admin.telegram_unlink", f"staff={staff['username']}; actor={str(actor)[:80]}"),
        )
        conn.commit()
