"""Validation helpers for Telegram-accessible automation settings."""
from __future__ import annotations

from string import Formatter


def parse_renewal_days(raw: str) -> str:
    values = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or not 1 <= int(part) <= 30:
            raise ValueError("روزهای یادآوری باید عددی بین ۱ تا ۳۰ باشند.")
        if int(part) not in values:
            values.append(int(part))
    if not values or len(values) > 5:
        raise ValueError("حداقل یک و حداکثر پنج بازه یادآوری وارد کنید.")
    return ",".join(str(x) for x in sorted(values, reverse=True))


def parse_sales_reminder_hours(raw: str) -> str:
    values = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or not 1 <= int(part) <= 168:
            raise ValueError("زمان پیگیری باید عددی بین ۱ تا ۱۶۸ ساعت باشد.")
        if int(part) not in values:
            values.append(int(part))
    if not values or len(values) > 5:
        raise ValueError("حداقل یک و حداکثر پنج زمان پیگیری وارد کنید.")
    return ",".join(str(x) for x in sorted(values))


def validate_sales_reminder_template(raw: str) -> str:
    value = (raw or "").strip()
    if not value or len(value) > 1000:
        raise ValueError("متن یادآوری باید بین ۱ تا ۱۰۰۰ نویسه باشد.")
    allowed = {"order_id", "username", "amount"}
    try:
        fields = {name for _, name, _, _ in Formatter().parse(value) if name}
    except ValueError as exc:
        raise ValueError("قالب پیام نامعتبر است.") from exc
    if not fields.issubset(allowed):
        raise ValueError("فقط متغیرهای order_id، username و amount مجاز هستند.")
    return value
