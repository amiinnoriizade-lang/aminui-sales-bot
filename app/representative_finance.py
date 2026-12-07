"""Auditable representative wallet, commissions and settlement requests.

All amounts are integer toman. Ledger rows are immutable and uniquely keyed so
successful provisioning retries cannot credit the same commission twice.
"""
from __future__ import annotations

import sqlite3
import secrets


def ensure_finance_schema(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(representatives)")}
    if "commission_percent" not in columns:
        conn.execute(
            "ALTER TABLE representatives ADD COLUMN commission_percent REAL NOT NULL DEFAULT 0"
        )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_finance_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            representative_id INTEGER NOT NULL,
            entry_type TEXT NOT NULL CHECK(entry_type IN
                ('opening_balance','commission','admin_credit','admin_debit','settlement')),
            amount INTEGER NOT NULL CHECK(amount != 0),
            order_id INTEGER,
            settlement_id INTEGER,
            entry_key TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_settlements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            representative_id INTEGER NOT NULL,
            amount INTEGER NOT NULL CHECK(amount > 0),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','paid','rejected')),
            note TEXT NOT NULL DEFAULT '',
            admin_note TEXT NOT NULL DEFAULT '',
            processed_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            processed_at TEXT
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_rep_finance_ledger_rep
        ON representative_finance_ledger(representative_id,id DESC)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_rep_settlements_status
        ON representative_settlements(status,id DESC)
    """)
    # Preserve pre-ledger balances as a one-time opening entry.
    rows = conn.execute(
        "SELECT id, wallet_balance FROM representatives WHERE wallet_balance != 0"
    ).fetchall()
    for rep_id, amount in rows:
        conn.execute("""
            INSERT OR IGNORE INTO representative_finance_ledger
            (representative_id,entry_type,amount,entry_key,description,actor)
            VALUES(?,'opening_balance',?,?,'موجودی اولیه منتقل‌شده از نسخه قبلی','migration')
        """, (int(rep_id), int(amount), f"opening:{int(rep_id)}"))
    conn.commit()


def wallet_balance(conn: sqlite3.Connection, representative_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(amount),0) FROM representative_finance_ledger WHERE representative_id=?",
        (int(representative_id),),
    ).fetchone()
    return int(row[0] or 0)


def available_balance(conn: sqlite3.Connection, representative_id: int) -> int:
    balance = wallet_balance(conn, representative_id)
    pending = conn.execute(
        "SELECT COALESCE(SUM(amount),0) FROM representative_settlements "
        "WHERE representative_id=? AND status='pending'",
        (int(representative_id),),
    ).fetchone()[0]
    return balance - int(pending or 0)


def adjust_wallet(
    conn: sqlite3.Connection, representative_id: int, amount: int,
    description: str, actor: str,
) -> None:
    amount = int(amount)
    description = (description or "").strip()
    if amount == 0 or abs(amount) > 10**12:
        raise ValueError("مبلغ افزایش یا کاهش موجودی نامعتبر است.")
    if not description or len(description) > 300:
        raise ValueError("شرح تراکنش الزامی است و باید حداکثر ۳۰۰ نویسه باشد.")
    exists = conn.execute(
        "SELECT 1 FROM representatives WHERE id=?", (int(representative_id),)
    ).fetchone()
    if not exists:
        raise ValueError("نماینده پیدا نشد.")
    conn.execute("BEGIN IMMEDIATE")
    if amount < 0 and available_balance(conn, representative_id) < abs(amount):
        conn.rollback()
        raise ValueError("موجودی قابل برداشت برای این کاهش کافی نیست.")
    conn.execute("""
        INSERT INTO representative_finance_ledger
        (representative_id,entry_type,amount,entry_key,description,actor)
        VALUES(?,?,?,?,?,?)
    """, (int(representative_id), "admin_credit" if amount > 0 else "admin_debit",
          amount, "adjust:" + secrets.token_urlsafe(18), description, str(actor)[:120]))
    conn.commit()


def request_settlement(
    conn: sqlite3.Connection, representative_id: int, amount: int, note: str = ""
) -> int:
    amount = int(amount)
    note = (note or "").strip()
    if amount <= 0 or amount > 10**12:
        raise ValueError("مبلغ تسویه باید مثبت و معتبر باشد.")
    if len(note) > 500:
        raise ValueError("توضیحات بیش از حد مجاز طولانی است.")
    conn.execute("BEGIN IMMEDIATE")
    rep = conn.execute(
        "SELECT active FROM representatives WHERE id=?", (int(representative_id),)
    ).fetchone()
    if not rep or not rep[0]:
        conn.rollback()
        raise ValueError("حساب نمایندگی فعال نیست.")
    if amount > available_balance(conn, representative_id):
        conn.rollback()
        raise ValueError("موجودی قابل تسویه کافی نیست.")
    cur = conn.execute(
        "INSERT INTO representative_settlements(representative_id,amount,note) VALUES(?,?,?)",
        (int(representative_id), amount, note),
    )
    conn.commit()
    return int(cur.lastrowid)


def process_settlement(
    conn: sqlite3.Connection, settlement_id: int, approve: bool,
    actor: str, admin_note: str = "",
) -> None:
    admin_note = (admin_note or "").strip()
    if len(admin_note) > 500:
        raise ValueError("توضیحات مدیر بیش از حد مجاز طولانی است.")
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute(
        "SELECT * FROM representative_settlements WHERE id=?",
        (int(settlement_id),),
    ).fetchone()
    if not row or row["status"] != "pending":
        conn.rollback()
        raise ValueError("درخواست تسویه پیدا نشد یا قبلاً بررسی شده است.")
    if approve:
        # The request itself reserves the amount; other pending requests are excluded.
        balance = wallet_balance(conn, int(row["representative_id"]))
        if int(row["amount"]) > balance:
            conn.rollback()
            raise ValueError("موجودی کیف پول برای تأیید این تسویه کافی نیست.")
        conn.execute("""
            INSERT INTO representative_finance_ledger
            (representative_id,entry_type,amount,settlement_id,entry_key,description,actor)
            VALUES(?,'settlement',?,?,?,'تسویه تأییدشده',?)
        """, (int(row["representative_id"]), -int(row["amount"]),
              int(settlement_id), f"settlement:{int(settlement_id)}", str(actor)[:120]))
        status = "paid"
    else:
        status = "rejected"
    conn.execute("""
        UPDATE representative_settlements SET status=?,admin_note=?,
        processed_by=?,processed_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'
    """, (status, admin_note, str(actor)[:120], int(settlement_id)))
    conn.commit()
