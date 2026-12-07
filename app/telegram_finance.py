"""Telegram admin accounting/report helpers sharing the web finance tables."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date


def _db(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    order_columns = {row[1] for row in conn.execute("PRAGMA table_info(orders)")}
    if order_columns and "paid_at" not in order_columns:
        conn.execute("ALTER TABLE orders ADD COLUMN paid_at TEXT")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS payment_reconciliations(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL UNIQUE,
            telegram_id INTEGER NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
            method TEXT NOT NULL DEFAULT 'manual_receipt', reference TEXT NOT NULL DEFAULT '',
            receipt_file_id TEXT, status TEXT NOT NULL DEFAULT 'needs_review'
                CHECK(status IN ('matched','needs_review','disputed')),
            reconciled_by TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
            reconciled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    rc = {row[1] for row in conn.execute("PRAGMA table_info(payment_reconciliations)")}
    if "updated_at" not in rc:
        conn.execute("ALTER TABLE payment_reconciliations ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
    conn.execute("""
        UPDATE payment_reconciliations SET updated_at=COALESCE(NULLIF(updated_at,''),reconciled_at,created_at,CURRENT_TIMESTAMP)
        WHERE updated_at=''
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS finance_expenses(
            id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL,
            amount INTEGER NOT NULL CHECK(amount>0), expense_date TEXT NOT NULL,
            vendor TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS finance_adjustments(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_type TEXT NOT NULL CHECK(entry_type IN ('other_income','refund')),
            category TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
            reference TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_finance_ledger(
            id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
            entry_type TEXT NOT NULL, amount INTEGER NOT NULL, order_id INTEGER,
            settlement_id INTEGER, entry_key TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '', actor TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_settlements(
            id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
            amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            note TEXT NOT NULL DEFAULT '', admin_note TEXT NOT NULL DEFAULT '',
            processed_by TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            processed_at TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_finance_expenses_date ON finance_expenses(expense_date,id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_finance_adjustments_type ON finance_adjustments(entry_type,created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payment_reconciliation_status ON payment_reconciliations(status,reconciled_at)")
    conn.execute("""
        UPDATE orders SET paid_at=COALESCE(paid_at,updated_at,created_at)
        WHERE status='paid' AND paid_at IS NULL
    """)
    conn.execute("""
        INSERT OR IGNORE INTO payment_reconciliations
        (order_id,telegram_id,amount,method,reference,receipt_file_id,status,reconciled_by,reconciled_at)
        SELECT id,telegram_id,amount,'legacy_import','',receipt_file_id,
            CASE WHEN receipt_file_id IS NULL THEN 'needs_review' ELSE 'matched' END,
            'migration',COALESCE(paid_at,updated_at,created_at)
        FROM orders WHERE status='paid' AND amount>0
    """)
    conn.commit()
    return conn


def _range(start: str, end: str):
    try:
        start = date.fromisoformat(start).isoformat()
        end = date.fromisoformat(end).isoformat()
        if start > end:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError("بازه تاریخ نامعتبر است.")
    return start, end


def finance_summary(path: str, start: str, end: str):
    start, end = _range(start, end)
    with closing(_db(path)) as conn:
        revenue = conn.execute(
            """SELECT COALESCE(SUM(amount),0) total,COUNT(*) count FROM orders
            WHERE status='paid' AND date(COALESCE(paid_at,updated_at,created_at)) BETWEEN ? AND ?""",
            (start, end),
        ).fetchone()
        expenses = conn.execute(
            "SELECT COALESCE(SUM(amount),0) total,COUNT(*) count FROM finance_expenses WHERE expense_date BETWEEN ? AND ?",
            (start, end),
        ).fetchone()
        adjustments = conn.execute(
            """SELECT COALESCE(SUM(CASE WHEN entry_type='other_income' THEN amount ELSE 0 END),0) income,
            COALESCE(SUM(CASE WHEN entry_type='refund' THEN amount ELSE 0 END),0) refunds
            FROM finance_adjustments WHERE date(created_at) BETWEEN ? AND ?""",
            (start, end),
        ).fetchone()
        commission = conn.execute(
            """SELECT COALESCE(SUM(amount),0) FROM representative_finance_ledger
            WHERE entry_type='commission' AND date(created_at) BETWEEN ? AND ?""",
            (start, end),
        ).fetchone()[0]
        payouts = conn.execute(
            """SELECT COALESCE(SUM(amount),0) FROM representative_settlements
            WHERE status='paid' AND date(COALESCE(processed_at,created_at)) BETWEEN ? AND ?""",
            (start, end),
        ).fetchone()[0]
        unmatched = conn.execute(
            """SELECT COUNT(*) FROM payment_reconciliations
            WHERE status IN ('needs_review','disputed') AND date(reconciled_at) BETWEEN ? AND ?""",
            (start, end),
        ).fetchone()[0]
        daily = conn.execute(
            """SELECT date(COALESCE(paid_at,updated_at,created_at)) day,
            COUNT(*) orders,COALESCE(SUM(amount),0) revenue FROM orders
            WHERE status='paid' AND date(COALESCE(paid_at,updated_at,created_at)) BETWEEN ? AND ?
            GROUP BY date(COALESCE(paid_at,updated_at,created_at)) ORDER BY day DESC LIMIT 31""",
            (start, end),
        ).fetchall()
        rev, exp = int(revenue["total"] or 0), int(expenses["total"] or 0)
        income, refunds = int(adjustments["income"] or 0), int(adjustments["refunds"] or 0)
        commission, payouts = int(commission or 0), int(payouts or 0)
        return {
            "start": start, "end": end,
            "revenue": rev, "orders": int(revenue["count"] or 0),
            "expenses": exp, "expense_count": int(expenses["count"] or 0),
            "other_income": income, "refunds": refunds,
            "commissions": commission, "payouts": payouts,
            "gross_profit": rev - exp,
            "after_commission": rev - exp - commission,
            "net_cash": rev + income - exp - payouts - refunds,
            "unmatched": int(unmatched),
            "daily": [dict(row) for row in daily],
        }


def finance_add_expense(path: str, category: str, amount: int, expense_date: str,
                        vendor: str = "", description: str = "", actor: str = ""):
    category = (category or "").strip()
    vendor = (vendor or "").strip()
    description = (description or "").strip()
    try:
        amount = int(amount)
        expense_date = date.fromisoformat(expense_date).isoformat()
    except (TypeError, ValueError):
        raise ValueError("مبلغ یا تاریخ هزینه نامعتبر است.")
    if not category or len(category) > 80 or not 1 <= amount <= 10**12:
        raise ValueError("دسته یا مبلغ هزینه نامعتبر است.")
    if len(vendor) > 100 or len(description) > 1000:
        raise ValueError("توضیحات هزینه بیش از حد مجاز طولانی است.")
    with closing(_db(path)) as conn:
        conn.execute(
            """INSERT INTO finance_expenses(category,amount,expense_date,vendor,description,created_by)
            VALUES(?,?,?,?,?,?)""",
            (category, amount, expense_date, vendor, description, str(actor)[:120]),
        )
        conn.commit()


def finance_add_adjustment(path: str, entry_type: str, category: str, amount: int,
                            reference: str = "", description: str = "", actor: str = ""):
    category = (category or "").strip()
    reference = (reference or "").strip()
    description = (description or "").strip()
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        raise ValueError("مبلغ گردش مالی نامعتبر است.")
    if entry_type not in ("other_income", "refund") or not category or len(category) > 80:
        raise ValueError("نوع یا دسته گردش مالی نامعتبر است.")
    if not 1 <= amount <= 10**12 or len(reference) > 120 or len(description) > 1000:
        raise ValueError("مبلغ یا توضیحات گردش مالی نامعتبر است.")
    with closing(_db(path)) as conn:
        conn.execute(
            """INSERT INTO finance_adjustments(entry_type,category,amount,reference,description,created_by)
            VALUES(?,?,?,?,?,?)""",
            (entry_type, category, amount, reference, description, str(actor)[:120]),
        )
        conn.commit()


def reconciliation_list(path: str, limit: int = 20):
    with closing(_db(path)) as conn:
        rows = conn.execute(
            """SELECT r.id,r.order_id,r.telegram_id,r.amount,r.reference,r.status,
            r.note,r.receipt_file_id,o.username FROM payment_reconciliations r
            JOIN orders o ON o.id=r.order_id
            WHERE r.status IN ('needs_review','disputed')
            ORDER BY CASE r.status WHEN 'disputed' THEN 0 ELSE 1 END,r.id DESC LIMIT ?""",
            (max(1, min(int(limit), 50)),),
        ).fetchall()
        return [dict(row) for row in rows]


def reconciliation_update(path: str, reconciliation_id: int, status: str,
                          reference: str = "", note: str = "", actor: str = ""):
    reference = (reference or "").strip()
    note = (note or "").strip()
    if status not in ("matched", "needs_review", "disputed"):
        raise ValueError("وضعیت تطبیق نامعتبر است.")
    if len(reference) > 120 or len(note) > 500:
        raise ValueError("شماره مرجع یا یادداشت بیش از حد مجاز طولانی است.")
    with closing(_db(path)) as conn:
        cur = conn.execute(
            """UPDATE payment_reconciliations SET status=?,reference=?,note=?,
            reconciled_by=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (status, reference, note, str(actor)[:120], int(reconciliation_id)),
        )
        conn.commit()
        if cur.rowcount != 1:
            raise ValueError("رکورد تطبیق پیدا نشد.")


def reconciliation_receipt(path: str, reconciliation_id: int):
    with closing(_db(path)) as conn:
        row = conn.execute(
            """SELECT r.receipt_file_id,r.order_id,r.amount,o.username
            FROM payment_reconciliations r JOIN orders o ON o.id=r.order_id
            WHERE r.id=?""",
            (int(reconciliation_id),),
        ).fetchone()
        return dict(row) if row else None
