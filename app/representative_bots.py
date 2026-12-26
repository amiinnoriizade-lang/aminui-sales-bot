"""Encrypted Telegram bot credentials and multi-bot polling helpers."""
import asyncio
import contextvars
import logging
import sqlite3
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from .security import SecretBox

_current_bot = contextvars.ContextVar("representative_telegram_current_bot", default=None)

def ensure_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS representative_telegram_bots(
        representative_id INTEGER PRIMARY KEY,
        bot_id INTEGER NOT NULL UNIQUE,
        bot_username TEXT NOT NULL,
        token_enc TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
        connected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.commit()

def save_bot(database_path, encryption_key, representative_id, token, main_bot_id):
    token = (token or "").strip()
    if not token or len(token) > 256:
        raise ValueError("توکن ربات معتبر نیست.")
    async def verify():
        try:
            candidate = Bot(token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        except Exception as exc:
            raise ValueError("ساختار توکن BotFather معتبر نیست.") from exc
        try:
            me = await candidate.get_me()
            return me.id, me.username or ""
        finally:
            await candidate.session.close()
    bot_id, username = asyncio.run(verify())
    if int(bot_id) == int(main_bot_id):
        raise ValueError("توکن ربات اصلی مدیر را نمی‌توان به نماینده اختصاص داد.")
    box = SecretBox(encryption_key)
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        ensure_schema(conn)
        if conn.execute("SELECT 1 FROM representatives WHERE id=? AND active=1", (representative_id,)).fetchone() is None:
            raise ValueError("نماینده فعال پیدا نشد.")
        try:
            conn.execute("""INSERT INTO representative_telegram_bots
                (representative_id,bot_id,bot_username,token_enc,active,connected_at,updated_at)
                VALUES(?,?,?,?,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
                ON CONFLICT(representative_id) DO UPDATE SET
                bot_id=excluded.bot_id,bot_username=excluded.bot_username,
                token_enc=excluded.token_enc,active=1,updated_at=CURRENT_TIMESTAMP""",
                (representative_id, bot_id, username, box.enc(token)))
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("این ربات قبلاً به نماینده دیگری متصل شده است.") from exc
    return {"bot_id": int(bot_id), "username": username}

def remove_bot(database_path, representative_id):
    with sqlite3.connect(database_path) as conn:
        ensure_schema(conn)
        conn.execute("DELETE FROM representative_telegram_bots WHERE representative_id=?", (representative_id,))
        conn.commit()

async def load_bots(database_path, encryption_key, main_bot_id):
    box = SecretBox(encryption_key)
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        ensure_schema(conn)
        rows = conn.execute("""SELECT b.representative_id,b.bot_id,b.token_enc
            FROM representative_telegram_bots b JOIN representatives r ON r.id=b.representative_id
            WHERE b.active=1 AND r.active=1 ORDER BY b.representative_id""").fetchall()
    result = []
    for row in rows:
        if int(row["bot_id"]) == int(main_bot_id):
            logging.error("Representative bot %s duplicates the main bot; skipping it.", row["representative_id"])
            continue
        candidate = None
        try:
            token = box.dec(row["token_enc"])
            candidate = Bot(token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
            identity = await candidate.get_me()
            if int(identity.id) != int(row["bot_id"]):
                raise ValueError("stored Telegram bot identity no longer matches")
            result.append((int(row["representative_id"]), candidate))
        except Exception:
            logging.exception("Could not activate dedicated Telegram bot for representative %s; main bot will continue.", row["representative_id"])
            if candidate is not None:
                await candidate.session.close()
    return result

def representative_for_bot(database_path, bot_id):
    with sqlite3.connect(database_path) as conn:
        row = conn.execute("""SELECT representative_id FROM representative_telegram_bots
            WHERE bot_id=? AND active=1""", (int(bot_id),)).fetchone()
    return int(row[0]) if row else None

class BotProxy:
    def __init__(self, primary, database_path=None, representative_bots=None, admin_ids=None):
        self.primary = primary
        self.database_path = database_path
        self.representative_bots = representative_bots or {}
        self.admin_ids = set(admin_ids or ())
    def __getattr__(self, name):
        return getattr(self.primary, name)
    def _select_bot(self, args, kwargs):
        recipient = args[0] if args else kwargs.get("chat_id")
        selected = _current_bot.get()
        if recipient is not None and int(recipient) in self.admin_ids:
            return self.primary
        if (selected is None or selected is self.primary) and recipient is not None and self.database_path:
            try:
                with sqlite3.connect(self.database_path) as conn:
                    row = conn.execute("SELECT representative_id FROM users WHERE telegram_id=?", (int(recipient),)).fetchone()
                if row and row[0] is not None:
                    return self.representative_bots.get(int(row[0])) or selected or self.primary
            except (sqlite3.Error, TypeError, ValueError):
                pass
        return selected or self.primary
    async def send_message(self, *args, **kwargs):
        return await self._select_bot(args, kwargs).send_message(*args, **kwargs)
    async def send_document(self, *args, **kwargs):
        return await self._select_bot(args, kwargs).send_document(*args, **kwargs)
    async def send_photo(self, *args, **kwargs):
        return await self._select_bot(args, kwargs).send_photo(*args, **kwargs)

class BotContextMiddleware:
    async def __call__(self, handler, event, data):
        selected = data.get("bot")
        marker = _current_bot.set(selected)
        try:
            return await handler(event, data)
        finally:
            _current_bot.reset(marker)


def representative_bot_for(database_path, encryption_key, representative_id):
    box = SecretBox(encryption_key)
    with sqlite3.connect(database_path) as conn:
        row = conn.execute("""SELECT b.token_enc FROM representative_telegram_bots b
            JOIN representatives r ON r.id=b.representative_id
            WHERE b.representative_id=? AND b.active=1 AND r.active=1""",
            (int(representative_id),)).fetchone()
    if not row:
        return None
    return Bot(box.dec(row[0]), default=DefaultBotProperties(parse_mode=ParseMode.HTML))

def referral_link(bot_username, referral_code):
    """Build a referral deep link for the representative's own Telegram bot."""
    username = (bot_username or "").strip().lstrip("@")
    code = (referral_code or "").strip()
    if not username or not code:
        return None
    return f"https://t.me/{username}?start=ref_{code}"

def referral_bot_username(representative_bot_username, main_bot_username):
    """Use a representative bot only when one has been successfully registered."""
    representative_username = (representative_bot_username or "").strip().lstrip("@")
    main_username = (main_bot_username or "").strip().lstrip("@")
    return representative_username or main_username or None

async def referral_link_for_bot(bot, referral_code):
    """Build the invite URL from the exact bot that received this update."""
    identity = await bot.get_me()
    return referral_link(identity.username, referral_code)

async def representative_referral_link(bot_map, representative_id, fallback_bot, referral_code):
    """Prefer the registered dedicated bot, even when the menu was opened on the main bot."""
    selected = (bot_map or {}).get(int(representative_id)) or fallback_bot
    return await referral_link_for_bot(selected, referral_code)
