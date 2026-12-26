"""Safe ownership linking for VPN accounts already imported into the sales database."""
from __future__ import annotations

import sqlite3
from contextlib import closing


def link_existing_account(database_path: str, account_id: int, telegram_id: int,
                          representative_id: int | None = None) -> str:
    """Attach an unassigned account to an existing Telegram customer.

    Representatives are strictly tenant-scoped. An account already owned by a
    different Telegram ID is never silently reassigned.
    """
    account_id = int(account_id)
    telegram_id = int(telegram_id)
    if account_id <= 0 or telegram_id <= 0:
        raise ValueError("شناسه حساب یا تلگرام معتبر نیست.")

    with closing(sqlite3.connect(database_path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        account = conn.execute(
            "SELECT id,telegram_id,representative_id,username,status FROM accounts WHERE id=?",
            (account_id,),
        ).fetchone()
        if not account or account["status"] == "deleted":
            raise ValueError("حساب فعال یا قابل اتصال پیدا نشد.")
        user = conn.execute(
            "SELECT telegram_id,representative_id FROM users WHERE telegram_id=?",
            (telegram_id,),
        ).fetchone()
        if not user:
            raise ValueError("این Telegram ID هنوز در ربات ثبت‌نام نکرده است؛ ابتدا مشتری باید ربات را Start کند.")
        owner_rep = account["representative_id"]
        target_rep = user["representative_id"]
        if representative_id is not None:
            if owner_rep is None or int(owner_rep) != int(representative_id):
                raise ValueError("این حساب متعلق به نمایندگی شما نیست.")
            if target_rep is None or int(target_rep) != int(representative_id):
                raise ValueError("مشتری به نمایندگی شما تعلق ندارد.")
        elif owner_rep != target_rep:
            raise ValueError("مشتری و حساب باید متعلق به یک مالک (مدیر یا همان نماینده) باشند.")
        current_owner = int(account["telegram_id"] or 0)
        if current_owner not in (0, telegram_id):
            raise ValueError("این حساب قبلاً به Telegram ID دیگری متصل است؛ برای جلوگیری از دسترسی غیرمجاز اتصال خودکار رد شد.")
        pending = conn.execute(
            """SELECT 1 FROM orders WHERE renewal_account_id=?
            AND status IN ('awaiting_receipt','review','processing','provisioning_unknown') LIMIT 1""",
            (account_id,),
        ).fetchone()
        if pending:
            raise ValueError("برای این حساب سفارش تمدید در جریان است؛ پس از تعیین تکلیف سفارش دوباره تلاش کنید.")
        if current_owner == telegram_id:
            conn.rollback()
            return "این حساب از قبل به همین مشتری متصل است."
        conn.execute(
            "UPDATE accounts SET telegram_id=? WHERE id=? AND telegram_id=0",
            (telegram_id, account_id),
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS account_link_audit(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              account_id INTEGER NOT NULL,telegram_id INTEGER NOT NULL,
              representative_id INTEGER,actor_type TEXT NOT NULL,actor_id TEXT NOT NULL,
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"""
        )
        conn.execute(
            """INSERT INTO account_link_audit
              (account_id,telegram_id,representative_id,actor_type,actor_id)
              VALUES(?,?,?,?,?)""",
            (account_id, telegram_id, owner_rep,
             "representative" if representative_id is not None else "admin",
             str(representative_id if representative_id is not None else "admin")),
        )
        conn.commit()
        return f"حساب {account['username']} با موفقیت به مشتری متصل شد."
