"""Protocol metadata for the public VPN-UI fork supported by this sales bot."""

SUPPORTED_PROTOCOLS = frozenset({
    "l2tp", "pptp", "openvpn", "openconnect", "sstp", "ikev2",
    "wg-c", "awg", "gre", "mtproto", "ssh",
    "anytls", "tuic", "naive", "vmess", "vless", "trojan",
    "shadowsocks", "hysteria", "hysteria2",
})

# Identity passed to /updateClient/:clientId and /:id/delClient/:clientId.
IDENTITY_FIELD = {
    "l2tp": "password",
    "pptp": "password",
    "openvpn": "password",
    "openconnect": "password",
    "sstp": "password",
    "ikev2": "password",
    "trojan": "password",
    "anytls": "password",
    "naive": "password",
    "tuic": "id",
    "vmess": "id",
    "vless": "id",
    "shadowsocks": "email",
    "hysteria": "auth",
    "hysteria2": "auth",
    "wg-c": "id",
    "awg": "id",
    "gre": "id",
    "mtproto": "id",
    "ssh": "id",
}

USERNAME_PROTOCOLS = frozenset({
    "l2tp", "pptp", "openvpn", "openconnect", "sstp", "ikev2", "ssh"
})
GENERATED_CONFIG_PROTOCOLS = frozenset({"wg-c", "awg", "gre", "ssh"})


# VPN-UI forks expose the same tunnel under different protocol identifiers.
PROTOCOL_ALIASES = {
    "wireguard": "wg-c",
    "wireguard-go": "wg-c",
    "wireguard-go-udp": "wg-c",
    "amneziawg": "awg",
    "amnezia-wg": "awg",
    "v2ray": "vmess",
}


def normalize_protocol(value):
    raw = str(value or "").strip().lower().replace("_", "-")
    return PROTOCOL_ALIASES.get(raw, raw)
