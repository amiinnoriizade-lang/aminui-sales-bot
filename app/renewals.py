"""Retry-safe automatic renewal reminders for expiring VPN accounts."""
from __future__ import annotations

import time
from datetime import datetime

from .db import connect

DAY_MS = 24 * 60 * 60 * 1000
EXPIRED_GRACE_MS = 7 * DAY_MS


async def _ensure_schema(db):
    await db.execute("""
        CREATE TABLE IF NOT EXISTS renewal_reminders(
            account_id INTEGER NOT NULL,
            reminder_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'sending'
                CHECK(status IN ('sending','sent','failed')),
            attempts INTEGER NOT NULL DEFAULT 1,
            last_error TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sent_at TEXT,
            PRIMARY KEY(account_id,reminder_key)
        )
    """)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_renewal_reminders_status ON renewal_reminders(status,updated_at)"
    )


async def due_renewal_reminders(path, now_ms=None, days=(3, 1)):
    """Return one nearest-threshold reminder per eligible account.

    Trials (no source order), unlimited accounts, inactive accounts, old expired
    accounts, and accounts with a pending renewal order are intentionally skipped.
    """
    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    valid_days = sorted(
        {int(value) for value in days if 1 <= int(value) <= 30},
        reverse=True,
    )
    async with connect(path) as db:
        await _ensure_schema(db)
        rows = await (await db.execute("""
            SELECT a.* FROM accounts a
            WHERE a.status='active' AND a.expiry_ms>0 AND a.order_id IS NOT NULL
              AND NOT EXISTS(
                SELECT 1 FROM orders o
                WHERE o.renewal_account_id=a.id
                  AND o.status IN ('awaiting_receipt','review','processing','provisioning_unknown')
              )
            ORDER BY a.expiry_ms ASC
        """)).fetchall()
        await db.commit()
    result = []
    for row in rows:
        account = dict(row)
        expiry = int(account["expiry_ms"] or 0)
        remaining = expiry - now_ms
        if remaining <= 0:
            if remaining < -EXPIRED_GRACE_MS:
                continue
            key = f"expired:{expiry}"
        else:
            eligible = [day for day in valid_days if remaining <= day * DAY_MS]
            if not eligible:
                continue
            nearest_day = min(eligible)
            key = f"before_{nearest_day}d:{expiry}"
        result.append({"account": account, "reminder_key": key, "remaining_ms": remaining})
    return result


async def claim_renewal_reminder(path, account_id, reminder_key):
    """Atomically claim a reminder; sent rows never become eligible again."""
    async with connect(path) as db:
        await _ensure_schema(db)
        await db.execute("BEGIN IMMEDIATE")
        cur = await db.execute("""
            INSERT INTO renewal_reminders(account_id,reminder_key,status,attempts)
            VALUES(?,?,'sending',1)
            ON CONFLICT(account_id,reminder_key) DO UPDATE SET
                status='sending',attempts=renewal_reminders.attempts+1,
                last_error=NULL,updated_at=CURRENT_TIMESTAMP
            WHERE renewal_reminders.status='failed'
               OR (renewal_reminders.status='sending'
                   AND renewal_reminders.updated_at < datetime('now','-15 minutes'))
        """, (int(account_id), str(reminder_key)))
        await db.commit()
        return cur.rowcount == 1


async def complete_renewal_reminder(path, account_id, reminder_key, error=None):
    async with connect(path) as db:
        status = "failed" if error else "sent"
        await db.execute("""
            UPDATE renewal_reminders SET status=?,last_error=?,
                sent_at=CASE WHEN ?='sent' THEN CURRENT_TIMESTAMP ELSE sent_at END,
                updated_at=CURRENT_TIMESTAMP
            WHERE account_id=? AND reminder_key=? AND status='sending'
        """, (status, str(error)[:500] if error else None, status,
              int(account_id), str(reminder_key)))
        await db.commit()


async def run_renewal_reminder_cycle(path, sender, now_ms=None, days=(3, 1)):
    """Send all due reminders through sender(telegram_id, text, account_id)."""
    due = await due_renewal_reminders(path, now_ms=now_ms, days=days)
    sent = failed = skipped = 0
    for item in due:
        account = item["account"]
        account_id = int(account["id"])
        key = item["reminder_key"]
        if not await claim_renewal_reminder(path, account_id, key):
            skipped += 1
            continue
        expiry_text = datetime.fromtimestamp(
            int(account["expiry_ms"]) / 1000
        ).strftime("%Y-%m-%d %H:%M")
        if key.startswith("expired:"):
            message = (
                f"اشتراک {account['username']} منقضی شده است. "
                "برای تمدید همین سرویس، دکمه زیر را انتخاب کنید."
            )
        else:
            day_text = key.split(":", 1)[0].removeprefix("before_").removesuffix("d")
            message = (
                f"یادآوری تمدید: اشتراک {account['username']} در تاریخ "
                f"{expiry_text} منقضی می‌شود (حدود {day_text} روز یا کمتر باقی مانده). "
                "برای تمدید سریع همین سرویس، دکمه زیر را انتخاب کنید."
            )
        try:
            await sender(int(account["telegram_id"]), message, account_id)
        except Exception as exc:
            await complete_renewal_reminder(path, account_id, key, str(exc))
            failed += 1
        else:
            await complete_renewal_reminder(path, account_id, key)
            sent += 1
    return {"sent": sent, "failed": failed, "skipped": skipped, "due": len(due)}
