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
