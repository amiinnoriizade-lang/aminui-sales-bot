"""Retry-safe delayed follow-ups for orders awaiting a payment receipt."""
from __future__ import annotations

from .db import connect, get_setting

DEFAULT_TEMPLATE = (
    "یادآوری پرداخت سفارش #{order_id}\n"
    "نام کاربری: {username}\n"
    "مبلغ: {amount} تومان\n"
    "اگر پرداخت را انجام داده‌اید، از دکمه زیر برای ارسال رسید همین سفارش استفاده کنید."
)


async def claim_due_payment_reminder(path):
    async with connect(path) as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute("""
            UPDATE sales_automation_jobs SET status='cancelled',
                updated_at=CURRENT_TIMESTAMP
            WHERE status IN ('pending','sending') AND order_id IN (
                SELECT id FROM orders WHERE status!='awaiting_receipt'
            )
        """)
        await db.execute("""
            UPDATE sales_automation_jobs SET status='failed',
                last_error='delivery worker stopped before completion',
                updated_at=CURRENT_TIMESTAMP
            WHERE status='sending' AND attempts>=5
              AND updated_at<datetime('now','-15 minutes')
        """)
        row = await (await db.execute("""
            SELECT j.id,j.order_id,j.telegram_id,j.event_key,j.attempts,
                   o.username,o.amount
            FROM sales_automation_jobs j
            JOIN orders o ON o.id=j.order_id
            WHERE o.status='awaiting_receipt'
              AND j.due_at<=datetime('now')
              AND j.due_at>=datetime('now','-7 days')
              AND j.attempts<5
              AND (j.status='pending' OR
                   (j.status='sending' AND j.updated_at<datetime('now','-15 minutes')))
            ORDER BY j.due_at,j.id LIMIT 1
        """)).fetchone()
        if not row:
            await db.execute("""
                UPDATE sales_automation_jobs SET status='cancelled',
                    updated_at=CURRENT_TIMESTAMP
                WHERE status IN ('pending','sending') AND due_at<datetime('now','-7 days')
            """)
            await db.commit()
            return None
        await db.execute("""
            UPDATE sales_automation_jobs SET status='sending',
                attempts=attempts+1,last_error=NULL,updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND status IN ('pending','sending')
        """, (int(row["id"]),))
        await db.commit()
        return dict(row) | {"attempts": int(row["attempts"] or 0) + 1}


async def complete_payment_reminder(path, job_id, attempts, error=None):
    async with connect(path) as db:
        if error and int(attempts) < 5:
            await db.execute("""
                UPDATE sales_automation_jobs SET status='pending',
                    due_at=datetime('now','+15 minutes'),last_error=?,
                    updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='sending'
            """, (str(error)[:500], int(job_id)))
        elif error:
            await db.execute("""
                UPDATE sales_automation_jobs SET status='failed',
                    last_error=?,updated_at=CURRENT_TIMESTAMP
                WHERE id=? AND status='sending'
            """, (str(error)[:500], int(job_id)))
        else:
            await db.execute("""
                UPDATE sales_automation_jobs SET status='sent',
                    sent_at=CURRENT_TIMESTAMP,last_error=NULL,
                    updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='sending'
            """, (int(job_id),))
        await db.commit()


async def run_sales_reminder_cycle(path, sender, max_jobs=100):
    enabled = await get_setting(path, "sales_reminders_enabled", "1")
    if enabled == "0":
        return {"sent": 0, "failed": 0, "disabled": True}
    template = await get_setting(path, "sales_reminder_template", DEFAULT_TEMPLATE)
    sent = failed = processed = 0
    while processed < max(1, min(int(max_jobs), 500)):
        job = await claim_due_payment_reminder(path)
        if not job:
            break
        processed += 1
        try:
            message = str(template).format(
                order_id=int(job["order_id"]),
                username=str(job["username"]),
                amount=f"{int(job['amount'] or 0):,}",
            )
            if not message.strip() or len(message) > 3500:
                raise ValueError("قالب یادآوری خالی یا بیش از حد طولانی است.")
            await sender(int(job["telegram_id"]), message, int(job["order_id"]))
        except Exception as exc:
            await complete_payment_reminder(
                path, job["id"], job["attempts"], str(exc)
            )
            failed += 1
        else:
            await complete_payment_reminder(path, job["id"], job["attempts"])
            sent += 1
    return {"sent": sent, "failed": failed, "processed": processed}
