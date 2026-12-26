"""Consistent customer/admin labels for VPN protocols and quotas."""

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
    """Build a concise customer-facing label for a selectable-volume service."""
    protocol = protocol_display_label(service.get("protocol"))
    minimum = int(service.get("min_gb") or 1)
    maximum = int(service.get("max_gb") or 0)
    base_rate = int(service.get("rate") or 0)
    discount_from = int(service.get("discount_from_gb") or 0)
    discount_rate = int(service.get("discount_rate") or 0)

    def money(value):
        return persian_number(format(value, ","))

    if discount_from > 0 and 0 < discount_rate < base_rate:
        parts = []
        base_end = discount_from - 1
        if base_end >= minimum:
            parts.append(f"{persian_number(minimum)}–{persian_number(base_end)}GB: {money(base_rate)}")
        discounted_end = maximum if maximum > 0 else None
        discounted_range = f"{persian_number(discount_from)}GB+" if discounted_end is None else f"{persian_number(discount_from)}–{persian_number(discounted_end)}GB"
        parts.append(f"{discounted_range}: {money(discount_rate)}")
        pricing = " | ".join(parts)
        return f"{protocol} | {pricing} تومان/GB"

    cap = f"{persian_number(minimum)}–{persian_number(maximum)}GB" if maximum > 0 else f"از {persian_number(minimum)}GB به بالا"
    return f"{protocol} | {cap} | هر گیگ {money(base_rate)} تومان"
