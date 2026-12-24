"""Customer-facing order labels; internal dynamic plan codes stay private."""


def order_display_label(order):
    """Return a readable protocol label instead of internal dyn-* plan codes."""
    code = str(order["plan_code"] or "")
    if not code.startswith("dyn-"):
        return code

    protocol = str(order["protocol"] or "").strip().lower()
    names = {"vless": "VLESS", "vmess": "VMess", "shadowsocks": "Shadowsocks",
             "trojan": "Trojan", "wireguard": "WireGuard", "openvpn": "OpenVPN",
             "l2tp": "L2TP", "ikev2": "IKEv2"}
    label = names.get(protocol, protocol.upper() or "سرویس")
    details = []
    volume = int(order["volume_gb"] or 0)
    months = int(order["months"] or 0)
    if volume:
        details.append(f"{volume}GB")
    if months:
        details.append(f"{months} ماه")
    return label + (" · " + " · ".join(details) if details else "")
