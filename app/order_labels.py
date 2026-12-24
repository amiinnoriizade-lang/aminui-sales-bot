"""Human-readable protocol labels for orders; never expose internal dyn-* codes."""


def order_display_label(order):
    """Format the order's protocol and purchased limits for admin/customer views."""
    try:
        raw_protocol = order["protocol"]
    except (KeyError, IndexError, TypeError):
        raw_protocol = None
    protocol = str(raw_protocol or "").strip().lower()
    names = {"vless": "V2Ray", "vmess": "V2Ray", "v2ray": "V2Ray",
             "shadowsocks": "Shadowsocks", "trojan": "Trojan", "wireguard": "WireGuard",
             "openvpn": "OpenVPN", "l2tp": "L2TP", "ikev2": "IKEv2"}
    if not protocol:
        try:
            return str(order["plan_code"] or "سفارش")
        except (KeyError, IndexError, TypeError):
            return "سفارش"
    label = names.get(protocol, protocol.upper())
    details = []
    try:
        volume = int(order["volume_gb"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        volume = 0
    try:
        months = int(order["months"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        months = 0
    if volume:
        details.append(f"{volume}GB")
    if months:
        details.append(f"{months} ماه")
    return label + (" · " + " · ".join(details) if details else "")
