"""Capture Telegram user identity and activity timestamps."""
from __future__ import annotations
import logging
from aiogram import BaseMiddleware
import aiosqlite

log = logging.getLogger(__name__)


async def ensure_user_analytics_schema(db):
    columns = {row["name"] for row in await (await db.execute("PRAGMA table_info(users)")).fetchall()}
    for name, definition in (("first_name", "TEXT"), ("last_name", "TEXT"), ("last_seen", "TEXT")):
        if name not in columns:
            await db.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")
    await db.execute("UPDATE users SET last_seen=COALESCE(NULLIF(last_seen,''),first_seen,CURRENT_TIMESTAMP)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_users_last_seen ON users(last_seen)")


async def record_user_activity(path: str, user) -> None:
    if user is None or not getattr(user, "id", None):
        return
    async with aiosqlite.connect(path, timeout=10) as db:
        await db.execute(
            """INSERT INTO users (telegram_id,username,first_name,last_name,first_seen,last_seen)
               VALUES(?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
               ON CONFLICT(telegram_id) DO UPDATE SET username=excluded.username,
               first_name=excluded.first_name,last_name=excluded.last_name,last_seen=CURRENT_TIMESTAMP""",
            (int(user.id), getattr(user, "username", None), (getattr(user, "first_name", None) or "")[:256],
             (getattr(user, "last_name", None) or "")[:256]),
        )
        await db.commit()


async def user_activity_stats(path: str) -> dict[str, int]:
    async with aiosqlite.connect(path, timeout=10) as db:
        db.row_factory = aiosqlite.Row
        row = await (await db.execute(
            """SELECT COUNT(*) total,
               COALESCE(SUM(CASE WHEN date(first_seen)=date('now') THEN 1 ELSE 0 END),0) new_today,
               COALESCE(SUM(CASE WHEN datetime(first_seen)>=datetime('now','-6 days') THEN 1 ELSE 0 END),0) new_7d,
               COALESCE(SUM(CASE WHEN datetime(first_seen)>=datetime('now','-29 days') THEN 1 ELSE 0 END),0) new_30d,
               COALESCE(SUM(CASE WHEN datetime(last_seen)>=datetime('now','-1 day') THEN 1 ELSE 0 END),0) active_24h,
               COALESCE(SUM(CASE WHEN datetime(last_seen)>=datetime('now','-30 days') THEN 1 ELSE 0 END),0) active_30d
               FROM users"""
        )).fetchone()
        return {key: int(row[key] or 0) for key in ("total","new_today","new_7d","new_30d","active_24h","active_30d")}


class UserActivityMiddleware(BaseMiddleware):
    def __init__(self, database_path: str):
        self.database_path = database_path

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is not None:
            try:
                await record_user_activity(self.database_path, user)
            except Exception:
                log.exception("Telegram user activity could not be recorded")
        return await handler(event, data)
