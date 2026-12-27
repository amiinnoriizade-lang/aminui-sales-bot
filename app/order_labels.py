"""Consistent customer/admin labels for VPN protocols and quotas."""

import re

PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
PROTOCOL_NAMES = {
    "vless": "V2Ray", "vmess": "V2Ray", "v2ray": "V2Ray",
    "shadowsocks": "Shadowsocks", "trojan": "Trojan", "wireguard": "WireGuard", "wg-c": "WireGuard", "awg": "AmneziaWG", "gre": "GRE", "ssh": "SSH",
    "openvpn": "OpenVPN", "l2tp": "L2TP", "ikev2": "IKEv2",
}


def persian_number(value):
    return str(value).translate(PERSIAN_DIGITS)


def protocol_display_label(protocol):
    raw = str(protocol or "").strip().lower()
    return PROTOCOL_NAMES.get(raw, raw.upper() or "—")


def volume_display_label(volume_gb):
    try:
        volume = int(volume_gb or 0)
    except (TypeError, ValueError):
        volume = 0
    return "نامحدود" if volume == 0 else f"{volume}Gig"


def plan_name_without_duration(name):
    """Remove a duration embedded in a custom plan name; duration is shown separately."""
    value = str(name or "").strip()
    value = re.sub(r"(?i)(?:یک|[0-9۰-۹]+)\s*ماه(?:ه)?|ماهانه|(?:یک|[0-9۰-۹]+)[\u200c-]?ماهه", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" |·-–—")

def order_display_label(order):
    """Format protocol, volume and duration consistently; hide dyn-* identifiers."""
    try:
        protocol = order["protocol"]
    except (KeyError, IndexError, TypeError):
        protocol = None
    try:
        order_type = str(order["order_type"] or "")
    except (KeyError, IndexError, TypeError):
        order_type = ""
    if order_type == "topup":
        try:
            topup_gb = int(order["topup_gb"] or order["volume_gb"] or 0)
        except (KeyError, IndexError, TypeError, ValueError):
            topup_gb = 0
        label = f"افزایش حجم · {volume_display_label(topup_gb)}"
        return label + (f" · {protocol_display_label(protocol)}" if str(protocol or "").strip() else "")
    if not str(protocol or "").strip():
        try:
            return str(order["plan_code"] or "سفارش")
        except (KeyError, IndexError, TypeError):
            return "سفارش"
    parts = [protocol_display_label(protocol)]
    try:
        volume = int(order["volume_gb"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        volume = 0
    try:
        months = int(order["months"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        months = 0
    if volume:
        parts.append(volume_display_label(volume))
    if months:
        parts.append(f"{persian_number(months)} ماه")
    return " · ".join(parts)



def _representative_button_label(title, details, max_length=64):
    """Keep Telegram labels within its 64-character limit without hiding plan terms."""
    suffix = " · ".join(str(part) for part in details if str(part))
    available = max_length - len(suffix) - (3 if suffix else 0)
    name = str(title or "").strip()
    if available < 0:
        raise ValueError("Representative plan details exceed Telegram button length.")
    if len(name) > available:
        name = (name[: max(0, available - 1)] + "…") if available else ""
    return f"{name} · {suffix}" if name and suffix else name or suffix


def representative_contract_volume_button_label(name, minimum, maximum, rate, months):
    """Compact volume representative-contract label; full terms follow on selection."""
    minimum = int(minimum or 1)
    maximum = int(maximum or 0)
    rate = int(rate or 0)
    months = int(months or 1)
    volume_range = (
        f"{persian_number(minimum)}–{persian_number(maximum)}GB"
        if maximum > 0 else f"{persian_number(minimum)}GB+"
    )
    price = f"{persian_number(format(rate, ','))}/GB/ماه"
    duration = f"{persian_number(months)}ماه"
    return _representative_button_label(name, (volume_range, price, duration))


def representative_volume_plan_button_label(protocol, minimum, maximum, rate, months):
    """Compact customer-facing representative volume-plan label."""
    protocol_name = protocol_display_label(protocol)
    minimum = int(minimum or 1)
    maximum = int(maximum or 0)
    rate = int(rate or 0)
    months = int(months or 1)
    volume_range = (
        f"{persian_number(minimum)}–{persian_number(maximum)}GB"
        if maximum > 0 else f"{persian_number(minimum)}GB+"
    )
    price = f"{persian_number(format(rate, ','))}/GB/ماه"
    duration = f"{persian_number(months)}ماه"
    return _representative_button_label(protocol_name, (volume_range, price, duration))

def volume_service_button_label(service):
    """Show only the selectable volume range and base per-GB price in the catalog."""
    protocol = protocol_display_label(service.get("protocol"))
    minimum = int(service.get("min_gb") or 1)
    maximum = int(service.get("max_gb") or 0)
    rate = int(service.get("rate") or 0)
    price = persian_number(format(rate, ","))
    if maximum > 0:
        volume_range = f"از {persian_number(minimum)} تا {persian_number(maximum)} گیگ"
    else:
        volume_range = f"از {persian_number(minimum)} گیگ به بالا"
    return f"{protocol} | {volume_range} | هر گیگ {price} تومان"
