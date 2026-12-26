"""Customer traffic top-up orders and pricing.

Top-ups are separate from renewals: they only add quota to an existing client
and never modify expiry, usage counters, or reset state.
"""
import json
from .db import connect, _validate_representative_sale


def _positive_gb(value):
    raw = str(value or "").strip()
    if not raw.isdigit():
        raise ValueError("حجم افزایش باید یک عدد صحیح و حداقل ۱ گیگابایت باشد.")
    amount = int(raw)
    if amount < 1 or amount > 2**31 - 1:
        raise ValueError("حجم باید حداقل ۱ گیگابایت و در محدوده مجاز باشد.")
    return amount


async def topup_options(path, representative_id=None):
    """Return active custom pricing/range and manager-only fixed packages."""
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
            minimum = int(rules.get("topup_min_gb") or 1)
            maximum = int(rules.get("topup_max_gb") or 10000)
            packages = []
        else:
            rows = await (await db.execute(
                "SELECT key,value FROM settings WHERE key IN "
                "('traffic_topup_price_per_gb','traffic_topup_min_gb','traffic_topup_max_gb')"
            )).fetchall()
            settings = {str(x["key"]): str(x["value"]) for x in rows}
            price = int(settings.get("traffic_topup_price_per_gb") or 0)
            minimum = int(settings.get("traffic_topup_min_gb") or 1)
            maximum = int(settings.get("traffic_topup_max_gb") or 10000)
            await db.execute("""CREATE TABLE IF NOT EXISTS traffic_topup_packages(
                id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,
                volume_gb INTEGER NOT NULL CHECK(volume_gb>=1),
                price_toman INTEGER NOT NULL CHECK(price_toman>0),
                enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            packages = [dict(x) for x in await (await db.execute(
                "SELECT id,name,volume_gb,price_toman FROM traffic_topup_packages "
                "WHERE enabled=1 ORDER BY volume_gb,id"
            )).fetchall()]
    if minimum < 1 or maximum < minimum or maximum > 2**31 - 1:
        raise ValueError("محدوده حجم افزایش توسط فروشنده به‌درستی تنظیم نشده است.")
    if price < 0 or price > 10**12:
        raise ValueError("قیمت افزایش حجم معتبر نیست.")
    return {"price_per_gb": price, "min_gb": minimum, "max_gb": maximum,
            "packages": packages, "custom_enabled": price > 0}


async def topup_price_per_gb(path, representative_id=None):
    options = await topup_options(path, representative_id)
    if not options["custom_enabled"]:
        raise ValueError("قیمت هر گیگ افزایش حجم هنوز توسط فروشنده تنظیم نشده است.")
    return options["price_per_gb"]


async def create_topup_order(path, telegram_id, account_id, gigabytes=None, package_id=None):
    gb = None if package_id is not None else _positive_gb(gigabytes)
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
        if int(account["volume_gb"] or 0) <= 0:
            raise ValueError("برای اکانت نامحدود امکان افزایش حجم وجود ندارد.")
        rep_id = account["representative_id"]
        if rep_id is not None:
            if account["customer_representative_id"] is None or int(account["customer_representative_id"]) != int(rep_id):
                raise ValueError("مالکیت مشتری و اکانت با نمایندگی یکسان نیست.")

        package_name = ""
        if package_id is not None:
            if rep_id is not None:
                raise ValueError("پلن‌های ثابت مدیر فقط برای مشتریان مستقیم مدیر فعال هستند.")
            package = await (await db.execute(
                "SELECT id,name,volume_gb,price_toman FROM traffic_topup_packages "
                "WHERE id=? AND enabled=1", (int(package_id),)
            )).fetchone()
            if not package:
                raise ValueError("پلن ثابت افزایش حجم پیدا نشد یا غیرفعال شده است.")
            gb = _positive_gb(package["volume_gb"])
            total = int(package["price_toman"])
            package_name = str(package["name"])
            price = 0
        else:
            options = await topup_options(path, int(rep_id) if rep_id is not None else None)
            if not options["custom_enabled"]:
                raise ValueError("خرید حجم دلخواه در حال حاضر فعال نیست.")
            if not options["min_gb"] <= gb <= options["max_gb"]:
                raise ValueError(
                    f"حجم دلخواه باید بین {options['min_gb']} و {options['max_gb']} گیگابایت باشد."
                )
            price = options["price_per_gb"]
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
             order_type,topup_gb,price_per_gb,topup_package_name)
            VALUES(?,?,?,?,?,?,0,?,?,?,?,?,'topup',?,?,?)""",
            (int(telegram_id), "traffic-topup-package" if package_id is not None else "traffic-topup",
             account["username"], account["protocol"], int(account["inbound_id"]), gb,
             total, total, int(account_id), account["transport"], rep_id, gb, price, package_name),
        )
        order_id = int(cur.lastrowid)
        await db.commit()
    return order_id, {"gigabytes": gb, "price_per_gb": price, "amount": total,
                      "username": account["username"], "representative_id": rep_id,
                      "package_name": package_name, "is_package": bool(package_name)}
