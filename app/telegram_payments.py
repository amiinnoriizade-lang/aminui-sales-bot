"""Telegram Stars payments for digital services sold inside Telegram.

All prices in the sales database remain in Toman. Telegram invoices use integer
XTR amounts configured by the merchant, not a currency exchange-rate feed.
"""
from __future__ import annotations

import math
import sqlite3
from contextlib import closing


def stars_amount_for_toman(amount_toman: int, stars_per_1000_toman: int = 1) -> int:
    try:
        amount = int(amount_toman)
        rate = int(stars_per_1000_toman)
    except (TypeError, ValueError):
        raise ValueError("مبلغ یا نرخ ستاره نامعتبر است.")
    if not 1 <= amount <= 10**12:
        raise ValueError("مبلغ سفارش برای پرداخت با Stars باید مثبت و معتبر باشد.")
    if not 1 <= rate <= 1000:
        raise ValueError("نرخ Stars باید بین ۱ تا ۱۰۰۰ به‌ازای هر ۱۰۰۰ تومان باشد.")
    result = math.ceil(amount * rate / 1000)
    if not 1 <= result <= 10**9:
        raise ValueError("مبلغ Stars خارج از محدوده مجاز است.")
    return result


def _db(path: str):
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS telegram_star_payments(
            order_id INTEGER PRIMARY KEY,
            telegram_id INTEGER NOT NULL,
            payload TEXT NOT NULL UNIQUE,
            currency TEXT NOT NULL DEFAULT 'XTR' CHECK(currency='XTR'),
            amount_stars INTEGER NOT NULL CHECK(amount_stars>0),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','paid','refunded','failed')),
            telegram_charge_id TEXT UNIQUE,
            provider_charge_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            paid_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    return conn


def register_stars_invoice(path: str, order_id: int, telegram_id: int, amount_stars: int) -> str:
    order_id, telegram_id, amount_stars = int(order_id), int(telegram_id), int(amount_stars)
    if order_id <= 0 or telegram_id <= 0 or not 1 <= amount_stars <= 10**9:
        raise ValueError("مشخصات فاکتور Stars نامعتبر است.")
    payload = f"amin-stars:{order_id}:{telegram_id}:{amount_stars}"
    with closing(_db(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute(
            "SELECT telegram_id,amount,status FROM orders WHERE id=?", (order_id,)
        ).fetchone()
        if not order or int(order["telegram_id"]) != telegram_id:
            conn.rollback()
            raise ValueError("سفارش پیدا نشد یا متعلق به این کاربر نیست.")
        if order["status"] != "awaiting_receipt":
            conn.rollback()
            raise ValueError("این سفارش دیگر در انتظار پرداخت نیست.")
        old = conn.execute(
            "SELECT status,payload,amount_stars FROM telegram_star_payments WHERE order_id=?",
            (order_id,),
        ).fetchone()
        if old and old["status"] == "paid":
            conn.rollback()
            raise ValueError("این سفارش قبلاً با Stars پرداخت شده است.")
        conn.execute(
            """INSERT INTO telegram_star_payments(order_id,telegram_id,payload,amount_stars,status)
            VALUES(?,?,?,?,'pending')
            ON CONFLICT(order_id) DO UPDATE SET telegram_id=excluded.telegram_id,
            payload=excluded.payload,amount_stars=excluded.amount_stars,status='pending',
            updated_at=CURRENT_TIMESTAMP""",
            (order_id, telegram_id, payload, amount_stars),
        )
        conn.commit()
    return payload


def validate_stars_precheckout(path: str, telegram_id: int, payload: str,
                               currency: str, amount_stars: int) -> bool:
    if currency != "XTR":
        return False
    try:
        amount_stars = int(amount_stars)
        telegram_id = int(telegram_id)
    except (TypeError, ValueError):
        return False
    with closing(_db(path)) as conn:
        row = conn.execute(
            """SELECT p.telegram_id,p.amount_stars,p.status,o.status AS order_status
            FROM telegram_star_payments p JOIN orders o ON o.id=p.order_id
            WHERE p.payload=?""",
            (str(payload),),
        ).fetchone()
        return bool(
            row and int(row["telegram_id"]) == telegram_id
            and int(row["amount_stars"]) == amount_stars
            and row["status"] == "pending"
            and row["order_status"] == "awaiting_receipt"
        )


def record_stars_payment(path: str, telegram_id: int, payload: str, currency: str,
                         amount_stars: int, telegram_charge_id: str,
                         provider_charge_id: str = "") -> str:
    """Atomically mark a Telegram Stars charge as paid exactly once.

    Returns 'paid' for the first valid update and 'duplicate' for its replay.
    """
    try:
        telegram_id, amount_stars = int(telegram_id), int(amount_stars)
    except (TypeError, ValueError):
        raise ValueError("مشخصات پرداخت نامعتبر است.")
    charge = (telegram_charge_id or "").strip()
    if currency != "XTR" or telegram_id <= 0 or amount_stars <= 0 or not charge:
        raise ValueError("اطلاعات پرداخت Stars ناقص یا نامعتبر است.")
    with closing(_db(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing_charge = conn.execute(
            "SELECT order_id FROM telegram_star_payments WHERE telegram_charge_id=?",
            (charge,),
        ).fetchone()
        if existing_charge:
            row = conn.execute(
                "SELECT payload,telegram_id,amount_stars,status FROM telegram_star_payments WHERE order_id=?",
                (int(existing_charge["order_id"]),),
            ).fetchone()
            conn.rollback()
            if row and row["payload"] == payload and int(row["telegram_id"]) == telegram_id and int(row["amount_stars"]) == amount_stars and row["status"] in ("paid", "refunded"):
                return "duplicate"
            raise ValueError("شناسه تراکنش قبلاً برای پرداخت دیگری ثبت شده است.")
        payment = conn.execute(
            """SELECT p.order_id,p.telegram_id,p.amount_stars,p.status,
            o.amount AS order_amount,o.status AS order_status
            FROM telegram_star_payments p JOIN orders o ON o.id=p.order_id
            WHERE p.payload=?""",
            (str(payload),),
        ).fetchone()
        if (not payment or int(payment["telegram_id"]) != telegram_id
                or int(payment["amount_stars"]) != amount_stars
                or payment["status"] != "pending"
                or payment["order_status"] != "awaiting_receipt"):
            conn.rollback()
            raise ValueError("فاکتور منقضی، تکراری یا متعلق به کاربر دیگری است.")
        oid = int(payment["order_id"])
        conn.execute(
            """UPDATE telegram_star_payments SET status='paid',telegram_charge_id=?,
            provider_charge_id=?,paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
            WHERE order_id=? AND status='pending'""",
            (charge, str(provider_charge_id or "")[:200], oid),
        )
        cur = conn.execute(
            """UPDATE orders SET status='review',paid_at=CURRENT_TIMESTAMP,
            updated_at=CURRENT_TIMESTAMP,error=NULL
            WHERE id=? AND telegram_id=? AND status='awaiting_receipt'""",
            (oid, telegram_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            raise ValueError("وضعیت سفارش در زمان ثبت پرداخت تغییر کرده است.")
        conn.execute(
            """INSERT OR IGNORE INTO payment_reconciliations
            (order_id,telegram_id,amount,method,reference,receipt_file_id,status,
             reconciled_by,reconciled_at,updated_at)
            VALUES(?,?,?,'telegram_stars',?,NULL,'matched','telegram',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""",
            (oid, telegram_id, int(payment["order_amount"]), charge),
        )
        conn.execute(
            """UPDATE sales_automation_jobs SET status='cancelled',updated_at=CURRENT_TIMESTAMP
            WHERE order_id=? AND status IN ('pending','sending')""",
            (oid,),
        )
        conn.commit()
        return "paid"


def stars_refund_details(path: str, order_id: int):
    """Only permit automated refunds before a VPN account has been provisioned."""
    with closing(_db(path)) as conn:
        row = conn.execute(
            """SELECT p.telegram_id,p.telegram_charge_id,p.status,o.status AS order_status
            FROM telegram_star_payments p JOIN orders o ON o.id=p.order_id
            WHERE p.order_id=?""",
            (int(order_id),),
        ).fetchone()
        if not row or row["status"] != "paid" or row["order_status"] != "review" or not row["telegram_charge_id"]:
            return None
        return dict(row)


def mark_stars_refunded(path: str, order_id: int, telegram_charge_id: str, actor: str = "admin"):
    with closing(_db(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT p.status,p.telegram_charge_id,o.status AS order_status
            FROM telegram_star_payments p JOIN orders o ON o.id=p.order_id
            WHERE p.order_id=?""",
            (int(order_id),),
        ).fetchone()
        if (not row or row["status"] != "paid" or row["order_status"] != "review"
                or row["telegram_charge_id"] != str(telegram_charge_id)):
            conn.rollback()
            raise ValueError("فقط پرداخت Stars تأییدشده و سفارش تحویل‌نشده قابل استرداد خودکار است.")
        conn.execute(
            """UPDATE telegram_star_payments SET status='refunded',updated_at=CURRENT_TIMESTAMP
            WHERE order_id=? AND status='paid'""",
            (int(order_id),),
        )
        conn.execute(
            """UPDATE orders SET status='rejected',updated_at=CURRENT_TIMESTAMP,
            error='Telegram Stars refunded' WHERE id=? AND status='review'""",
            (int(order_id),),
        )
        conn.execute(
            "UPDATE promotion_redemptions SET status='released' WHERE order_id=? AND status='reserved'",
            (int(order_id),),
        )
        conn.execute(
            """UPDATE payment_reconciliations SET note='Refunded through Telegram Stars',
            reconciled_by=?,updated_at=CURRENT_TIMESTAMP WHERE order_id=?""",
            (str(actor)[:120], int(order_id)),
        )
        conn.execute(
            """UPDATE sales_automation_jobs SET status='cancelled',updated_at=CURRENT_TIMESTAMP
            WHERE order_id=? AND status IN ('pending','sending')""",
            (int(order_id),),
        )
        conn.commit()
