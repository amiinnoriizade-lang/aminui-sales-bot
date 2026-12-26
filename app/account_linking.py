"""Safe ownership linking for VPN accounts already imported into the sales database."""
from __future__ import annotations

import sqlite3
import re
from contextlib import closing


def resolve_telegram_identity(database_path: str, identity: str | int,
                              representative_id: int | None = None) -> int:
    """Resolve a numeric Telegram ID or an already-known Telegram username."""
    raw = str(identity or "").strip()
    if raw.startswith("@"):
        raw = raw[1:].strip()
    if raw.isdigit():
        telegram_id = int(raw)
        if telegram_id > 0:
            return telegram_id
        raise ValueError("Telegram ID باید بزرگ‌تر از صفر باشد.")
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", raw):
        raise ValueError("آیدی تلگرام معتبر نیست؛ شناسه عددی یا @username وارد کنید.")
    with closing(sqlite3.connect(database_path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT telegram_id,representative_id FROM users WHERE username=? COLLATE NOCASE",
            (raw,),
        ).fetchall()
    if not rows:
        raise ValueError(
            "این username هنوز در ربات شناخته نشده است. مشتری باید یک‌بار ربات را Start کند و سپس دوباره تلاش کنید."
        )
    if len(rows) != 1:
        raise ValueError("این username به‌صورت یکتا در کاربران ثبت نشده است؛ از شناسه عددی استفاده کنید.")
    user = rows[0]
    if representative_id is not None and (
        user["representative_id"] is None
        or int(user["representative_id"]) != int(representative_id)
    ):
        raise ValueError("این مشتری به نمایندگی شما تعلق ندارد.")
    return int(user["telegram_id"])


def link_existing_account(database_path: str, account_id: int, telegram_id: str | int,
                          representative_id: int | None = None) -> str:
    """Attach an unassigned account to an existing Telegram customer.

    Representatives are strictly tenant-scoped. An account already owned by a
    different Telegram ID is never silently reassigned.
    """
    account_id = int(account_id)
    telegram_id = resolve_telegram_identity(database_path, telegram_id, representative_id)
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


async def import_existing_panel_account(database_path: str, panel, secret_box,
                                        inbound_id: int, email: str,
                                        telegram_id: str | int,
                                        representative_id: int | None = None,
                                        panel_id: int | None = None) -> str:
    """Import one exact existing VPN-UI client without changing it in the panel."""
    import json
    from .protocols import IDENTITY_FIELD, normalize_protocol, SUPPORTED_PROTOCOLS

    inbound_id = int(inbound_id)
    telegram_id = resolve_telegram_identity(database_path, telegram_id, representative_id)
    email = str(email or "").strip()
    if inbound_id <= 0 or telegram_id <= 0 or not email or len(email) > 254:
        raise ValueError("Inbound، ایمیل یا Telegram ID معتبر نیست.")
    inbound = await panel.get_inbound(inbound_id)
    protocol = normalize_protocol(inbound.get("protocol"))
    if protocol not in SUPPORTED_PROTOCOLS:
        raise ValueError("پروتکل این Inbound در سامانه فروش پشتیبانی نمی‌شود.")
    settings = inbound.get("settings", {})
    if isinstance(settings, str):
        try:
            settings = json.loads(settings)
        except (TypeError, ValueError):
            settings = {}
    clients = settings.get("clients", []) if isinstance(settings, dict) else []
    matches = [
        item for item in clients
        if isinstance(item, dict)
        and str(item.get("email") or "").strip().casefold() == email.casefold()
    ]
    if len(matches) != 1:
        raise ValueError("کلاینتی با این Email دقیق در Inbound پیدا نشد یا نتیجه مبهم است.")
    client = matches[0]
    identity_field = IDENTITY_FIELD.get(protocol)
    identity = client.get(identity_field) if identity_field else None
    if not identity:
        raise ValueError("فیلد هویت کلاینت در VPN-UI خالی است؛ امکان واردکردن امن وجود ندارد.")
    credential = (
        client.get("password") or client.get("id") or client.get("auth")
        or client.get("token") or ""
    )
    if not credential:
        raise ValueError("اطلاعات محرمانه اتصال در پاسخ VPN-UI موجود نیست؛ حساب وارد نشد.")
    panel_tg = client.get("tgId")
    if panel_tg not in (None, "", 0, "0", telegram_id, str(telegram_id)):
        raise ValueError("این کلاینت در VPN-UI به Telegram ID دیگری متصل است.")
    username = email
    try:
        volume_bytes = max(0, int(client.get("totalGB") or 0))
        volume_gb = ((volume_bytes + (1024 ** 3) - 1) // (1024 ** 3)) if volume_bytes else 0
        expiry_ms = max(0, int(client.get("expiryTime") or 0))
    except (TypeError, ValueError):
        raise ValueError("حجم یا تاریخ انقضای کلاینت در VPN-UI معتبر نیست.")
    status = "active" if client.get("enable") in (True, 1, "1") else "disabled"
    transport = "udp"
    if protocol == "openvpn":
        transport = "tcp" if settings.get("tcpEnable") in (True, 1, "1", "true", "True") else "udp"

    with closing(sqlite3.connect(database_path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute(
            "SELECT representative_id FROM users WHERE telegram_id=?",
            (telegram_id,),
        ).fetchone()
        if not user:
            raise ValueError("مشتری هنوز ربات را Start نکرده است.")
        user_rep = user["representative_id"]
        if representative_id is not None:
            if user_rep is None or int(user_rep) != int(representative_id):
                raise ValueError("این مشتری متعلق به نمایندگی شما نیست.")
        elif user_rep is not None:
            raise ValueError("این مشتری متعلق به یک نماینده است؛ واردکردن از پنل مدیر مجاز نیست.")
        if conn.execute(
            "SELECT 1 FROM accounts WHERE username=? COLLATE NOCASE OR email=? COLLATE NOCASE",
            (username, email),
        ).fetchone():
            raise ValueError("این کلاینت قبلاً به دیتابیس ربات وارد شده است.")
        conn.execute(
            """INSERT INTO accounts
            (telegram_id,username,protocol,inbound_id,panel_identity,credential_enc,email,
             volume_gb,expiry_ms,status,order_id,transport,representative_id,panel_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,NULL,?,?,?)""",
            (telegram_id, username, protocol, inbound_id, str(identity),
             secret_box.enc(str(credential)), email, volume_gb, expiry_ms, status,
             transport, representative_id, panel_id),
        )
        account_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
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
            (account_id, telegram_id, representative_id,
             "representative" if representative_id is not None else "admin",
             str(representative_id if representative_id is not None else "admin")),
        )
        conn.commit()
    return f"حساب قدیمی {username} با موفقیت وارد و به مشتری متصل شد (شناسه #{account_id})."


def queue_pending_username_link(database_path: str, account_id: int, username: str,
                                representative_id: int | None = None,
                                actor_id: str = "admin") -> str:
    """Queue an account link until the matching Telegram username starts the bot.

    The Telegram user must explicitly confirm in the bot. Username matching is
    not cryptographic proof of historical ownership; admins should only queue
    usernames they have independently verified with the customer.
    """
    raw = str(username or "").strip()
    if raw.startswith("@"):
        raw = raw[1:]
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", raw):
        raise ValueError("یوزرنیم تلگرام معتبر نیست.")
    with closing(sqlite3.connect(database_path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        account = conn.execute(
            "SELECT id,telegram_id,representative_id,username,status FROM accounts WHERE id=?",
            (int(account_id),),
        ).fetchone()
        if not account or account["status"] == "deleted":
            raise ValueError("اکانت قابل اتصال پیدا نشد.")
        if int(account["telegram_id"] or 0) != 0:
            raise ValueError("این اکانت قبلاً به یک شناسه تلگرام متصل شده است.")
        owner_rep = account["representative_id"]
        if representative_id is not None and (
            owner_rep is None or int(owner_rep) != int(representative_id)
        ):
            raise ValueError("این اکانت متعلق به نمایندگی شما نیست.")
        conn.execute("""CREATE TABLE IF NOT EXISTS pending_account_links(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL UNIQUE,
            username TEXT NOT NULL COLLATE NOCASE,
            representative_id INTEGER,
            actor_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
              CHECK(status IN ('pending','claimed','cancelled')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            claimed_telegram_id INTEGER,
            claimed_at TEXT
        )""")
        other = conn.execute(
            "SELECT id FROM pending_account_links WHERE username=? COLLATE NOCASE AND status='pending' AND account_id<>?",
            (raw, int(account_id)),
        ).fetchone()
        if other:
            raise ValueError("برای این یوزرنیم درخواست اتصال معلق دیگری وجود دارد.")
        conn.execute("""INSERT INTO pending_account_links
            (account_id,username,representative_id,actor_id,status)
            VALUES(?,?,?,?, 'pending')
            ON CONFLICT(account_id) DO UPDATE SET username=excluded.username,
            representative_id=excluded.representative_id,actor_id=excluded.actor_id,
            status='pending',claimed_telegram_id=NULL,claimed_at=NULL""",
            (int(account_id), raw, owner_rep, str(actor_id)[:120]))
        conn.commit()
    return f"درخواست اتصال اکانت {account['username']} برای @{raw} ثبت شد. پس از Start کردن ربات، مشتری باید اتصال را تأیید کند."


def pending_links_for_username(database_path: str, username: str):
    raw = str(username or "").strip().lstrip("@")
    if not raw:
        return []
    with closing(sqlite3.connect(database_path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE IF NOT EXISTS pending_account_links(
            id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL UNIQUE,
            username TEXT NOT NULL COLLATE NOCASE, representative_id INTEGER,
            actor_id TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            claimed_telegram_id INTEGER, claimed_at TEXT)""")
        return [dict(x) for x in conn.execute("""SELECT p.id,p.account_id,a.username AS account_username
            FROM pending_account_links p JOIN accounts a ON a.id=p.account_id
            WHERE p.username=? COLLATE NOCASE AND p.status='pending'
              AND a.telegram_id=0 AND a.status<>'deleted' ORDER BY p.id""", (raw,)).fetchall()]


def confirm_pending_username_link(database_path: str, pending_id: int,
                                  telegram_id: int, current_username: str) -> str:
    raw = str(current_username or "").strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", raw):
        raise ValueError("یوزرنیم فعلی تلگرام در دسترس نیست؛ برای اتصال با مدیر تماس بگیرید.")
    with closing(sqlite3.connect(database_path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT p.*,a.username AS account_username,a.telegram_id AS account_owner,
            a.status AS account_status,a.representative_id AS account_rep
            FROM pending_account_links p JOIN accounts a ON a.id=p.account_id
            WHERE p.id=? AND p.status='pending'""", (int(pending_id),)).fetchone()
        if not row or row["username"].casefold() != raw.casefold():
            raise ValueError("درخواست اتصال پیدا نشد یا یوزرنیم تلگرام با درخواست مطابقت ندارد.")
        if int(row["account_owner"] or 0) != 0 or row["account_status"] == "deleted":
            raise ValueError("این اکانت دیگر برای اتصال آزاد نیست.")
        user = conn.execute("SELECT representative_id FROM users WHERE telegram_id=?",
                            (int(telegram_id),)).fetchone()
        if not user:
            raise ValueError("ابتدا ربات را Start کنید.")
        if row["representative_id"] is not None and (
            user["representative_id"] is None or int(user["representative_id"]) != int(row["representative_id"])
        ):
            raise ValueError("این اکانت متعلق به مشتریان همین نمایندگی نیست.")
        if row["representative_id"] is None and user["representative_id"] is not None:
            raise ValueError("این اکانت متعلق به فروش مدیر اصلی نیست.")
        busy = conn.execute("""SELECT 1 FROM orders WHERE renewal_account_id=?
            AND status IN ('awaiting_receipt','review','processing','provisioning_unknown') LIMIT 1""",
            (int(row["account_id"]),)).fetchone()
        if busy:
            raise ValueError("برای این اکانت سفارش تمدید در جریان است؛ اتصال انجام نشد.")
        cur = conn.execute("UPDATE accounts SET telegram_id=? WHERE id=? AND telegram_id=0",
                           (int(telegram_id), int(row["account_id"])))
        if cur.rowcount != 1:
            raise ValueError("اتصال هم‌زمان تغییر کرده است؛ صفحه را تازه‌سازی کنید.")
        conn.execute("UPDATE pending_account_links SET status='claimed',claimed_telegram_id=?,claimed_at=CURRENT_TIMESTAMP WHERE id=?",
                     (int(telegram_id), int(pending_id)))
        conn.execute("""CREATE TABLE IF NOT EXISTS account_link_audit(
          id INTEGER PRIMARY KEY AUTOINCREMENT,account_id INTEGER NOT NULL,telegram_id INTEGER NOT NULL,
          representative_id INTEGER,actor_type TEXT NOT NULL,actor_id TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""INSERT INTO account_link_audit
          (account_id,telegram_id,representative_id,actor_type,actor_id)
          VALUES(?,?,?,'customer_confirmation',?)""",
          (int(row["account_id"]),int(telegram_id),row["representative_id"],str(telegram_id)))
        conn.commit()
    return f"اکانت {row['account_username']} با موفقیت به حساب تلگرام شما متصل شد."
