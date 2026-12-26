"""Customer traffic top-up orders and pricing.

Top-ups are deliberately separate from renewals: they only add quota to an
existing client and never modify expiry or reset consumed traffic.
"""
import json
from .db import connect, _validate_representative_sale


def _positive_gb(value):
    raw = str(value or "").strip()
    if not raw.isdigit():
        raise ValueError("حجم افزایش باید یک عدد صحیح و حداقل ۱ گیگابایت باشد.")
    amount = int(raw)
    if amount < 1 or amount > 2**63 - 1:
        raise ValueError("حجم باید حداقل ۱ گیگابایت و در محدوده عددی قابل پشتیبانی باشد.")
    return amount


async def topup_price_per_gb(path, representative_id=None):
    async with connect(path) as db:
        if representative_id is not None:
            row = await (await db.execute(
                "SELECT price_rules_json FROM representatives WHERE id=? AND active=1",
                (int(representative_id),),
            )).fetchone()
            if not row:
                raise ValueError("نمایندگی فعال پیدا نشد.")
            try:
                rules = json.loads(row["price_rules_json"] or "{}")
            except (TypeError, ValueError):
                rules = {}
            price = int(rules.get("topup_price_per_gb") or 0)
        else:
            row = await (await db.execute(
                "SELECT value FROM settings WHERE key='traffic_topup_price_per_gb'"
            )).fetchone()
            price = int(row["value"]) if row else 0
    if price <= 0 or price > 10**12:
        raise ValueError("قیمت هر گیگ افزایش حجم هنوز توسط فروشنده تنظیم نشده است.")
    return price


async def create_topup_order(path, telegram_id, account_id, gigabytes):
    gb = _positive_gb(gigabytes)
    async with connect(path) as db:
        await db.execute("BEGIN IMMEDIATE")
        account = await (await db.execute(
            """SELECT a.*,u.representative_id AS customer_representative_id
            FROM accounts a LEFT JOIN users u ON u.telegram_id=a.telegram_id
            WHERE a.id=? AND a.telegram_id=? AND a.status='active'""",
            (int(account_id), int(telegram_id)),
        )).fetchone()
        if not account:
            raise ValueError("اکانت فعال متعلق به شما پیدا نشد.")
        # Top-ups are only for accounts originally sold with a finite quota.
        # A zero quota denotes an unlimited account and must never be converted.
        if int(account["volume_gb"] or 0) <= 0:
            raise ValueError("افزایش حجم فقط برای اکانت‌های حجمی امکان‌پذیر است.")
        if int(account["expiry_ms"] or 0) <= int(__import__("time").time() * 1000):
            raise ValueError("افزایش حجم فقط تا زمانی ممکن است که مهلت اکانت هنوز تمام نشده باشد.")
        rep_id = account["representative_id"]
        if rep_id is not None:
            if account["customer_representative_id"] is None or int(account["customer_representative_id"]) != int(rep_id):
                raise ValueError("مالکیت مشتری و اکانت با نمایندگی یکسان نیست.")
        price = await topup_price_per_gb(path, int(rep_id) if rep_id is not None else None)
        total = gb * price
        if total <= 0 or total > 2**63 - 1:
            raise ValueError("مبلغ سفارش خارج از محدوده مجاز است.")
        if rep_id is not None:
            await _validate_representative_sale(
                db, int(telegram_id), account["protocol"], account["inbound_id"],
                amount=total, volume_gb=gb, renewal=True,
                ignore_protocol_inbound_allowlists=True,
            )
        cur = await db.execute(
            """INSERT INTO orders
            (telegram_id,plan_code,username,protocol,inbound_id,volume_gb,months,
             amount,base_amount,renewal_account_id,transport,representative_id,
             order_type,topup_gb,price_per_gb)
            VALUES(?,?,?,?,?,?,0,?,?,?,?,?,'topup',?,?)""",
            (int(telegram_id), "traffic-topup", account["username"], account["protocol"],
             int(account["inbound_id"]), gb, total, total, int(account_id),
             account["transport"], rep_id, gb, price),
        )
        order_id = int(cur.lastrowid)
        await db.commit()
    return order_id, {"gigabytes": gb, "price_per_gb": price, "amount": total,
                      "username": account["username"], "representative_id": rep_id}
