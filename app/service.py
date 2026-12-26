import base64
import calendar
import json
import secrets
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import quote, urlencode, urlsplit

from .protocols import SUPPORTED_PROTOCOLS, normalize_protocol, IDENTITY_FIELD
from .security import password
from .vpnui import VPNUIError


def add_months_ms(months, from_ms=None):
    dt = datetime.fromtimestamp((from_ms or int(time.time() * 1000)) / 1000, timezone.utc)
    month = dt.month - 1 + months
    year = dt.year + month // 12
    month = month % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return int(dt.replace(year=year, month=month, day=day).timestamp() * 1000)


def gb_bytes(gb):
    return int(gb) * 1024 ** 3


def _json_object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def _host(cfg, inbound_obj):
    host = (
        (cfg.public_host or "").strip()
        or str(inbound_obj.get("listen") or "").strip()
        or urlsplit(cfg.panel_base_url).hostname
        or ""
    )
    if host in ("0.0.0.0", "::", "127.0.0.1", "localhost"):
        host = urlsplit(cfg.panel_base_url).hostname or ""
    if not host:
        raise VPNUIError("آدرس عمومی سرور VPN مشخص نیست؛ VPN_PUBLIC_HOST را تنظیم کنید.")
    return host


def validate_openvpn_transport(inbound_obj, transport):
    if transport not in ("tcp", "udp"):
        raise VPNUIError("نوع اتصال OpenVPN نامعتبر است.")
    settings = _json_object(inbound_obj.get("settings"))
    if not settings.get(f"{transport}Enable", False):
        raise VPNUIError(f"اتصال OpenVPN {transport.upper()} در تنظیمات این Inbound فعال نیست.")


def _identity(protocol, client):
    field = IDENTITY_FIELD.get(protocol)
    value = client.get(field) if field else None
    if not value:
        raise VPNUIError(f"فیلد هویت پنل برای پروتکل {protocol} ساخته نشد.")
    return str(value)


async def create_panel_account(
    panel, cfg, protocol, inbound, username, uid, volume_gb, months,
    trial=False, transport="udp", inbound_obj=None
):
    protocol = normalize_protocol(protocol)
    if protocol not in SUPPORTED_PROTOCOLS:
        raise VPNUIError(f"پروتکل فروش پشتیبانی نمی‌شود: {protocol}")
    if not isinstance(username, str) or not username or len(username) > 64:
        raise VPNUIError("نام کاربری نامعتبر است.")
    if type(uid) is not int or uid <= 0:
        raise VPNUIError("شناسه تلگرام نامعتبر است.")
    if type(volume_gb) is not int or volume_gb < 0:
        raise VPNUIError("حجم نامعتبر است.")
    if type(months) is not int or months < 0:
        raise VPNUIError("مدت اعتبار نامعتبر است.")

    inbound_obj = inbound_obj or await panel.get_inbound(inbound)
    if not inbound_obj.get("enable") or normalize_protocol(inbound_obj.get("protocol", "")) != protocol:
        raise VPNUIError(f"Inbound {inbound} فعال یا از نوع {protocol} نیست.")
    if protocol == "openvpn":
        validate_openvpn_transport(inbound_obj, transport)

    email = username
    subid = uuid.uuid4().hex[:16]
    expiry = (
        int(time.time() * 1000) + 86400000
        if trial else (add_months_ms(months) if months else 0)
    )
    common = {
        "email": email, "enable": True, "limitIp": 1,
        "totalGB": gb_bytes(volume_gb), "expiryTime": expiry,
        "tgId": int(uid), "subId": subid,
        "comment": f"Telegram {uid}", "reset": 0,
    }
    client = dict(common)
    credential = "generated"

    if protocol in ("vless", "vmess", "tuic"):
        client_id = str(uuid.uuid4())
        client["id"] = client_id
        if protocol == "vless":
            client["flow"] = ""
            credential = client_id
        elif protocol == "vmess":
            client["security"] = "auto"
            credential = client_id
        else:
            credential = password()
            client["password"] = credential
    elif protocol in ("l2tp", "pptp", "openvpn", "openconnect", "sstp", "ikev2", "ssh"):
        credential = password()
        client.update({"id": username, "password": credential})
        if protocol != "ssh":
            client["slot"] = 0
    elif protocol in ("trojan", "anytls", "naive"):
        credential = password()
        client["password"] = credential
        if protocol == "naive":
            client["username"] = username
    elif protocol == "shadowsocks":
        inbound_settings = _json_object(inbound_obj.get("settings"))
        method = str(inbound_settings.get("method") or "")
        if method.startswith("2022-"):
            key_size = 16 if "aes-128" in method else 32
            credential = base64.b64encode(secrets.token_bytes(key_size)).decode()
        else:
            credential = password()
        client.update({"password": credential, "method": ""})
    elif protocol in ("hysteria", "hysteria2"):
        credential = password()
        client["auth"] = credential
    elif protocol in ("wg-c", "awg"):
        client["id"] = email
    elif protocol == "gre":
        client["id"] = email
        client["peers"] = [{"peerIp": "", "remark": ""}]
    elif protocol == "mtproto":
        client.update({
            "id": email, "secret": "",
            "modeClassic": True, "modeSecure": True, "modeTls": True,
            "tlsDomain": "www.google.com", "adtagEnable": False, "adtag": "",
        })

    result = await panel.add_client(inbound, client)
    if not isinstance(result, dict) or result.get("success") is False:
        raise VPNUIError("پنل ساخت حساب را تأیید نکرد.")
    if result.get("dry_run"):
        raise VPNUIError("DRY_RUN فعال است؛ ساخت واقعی انجام نشد و سفارش نباید تحویل شود.")

    identity = _identity(protocol, client)
    if protocol == "mtproto":
        # The panel mints the secret when it is omitted; read back the authoritative value.
        saved = await panel.get_inbound(inbound)
        settings = _json_object(saved.get("settings"))
        stored = next((x for x in settings.get("clients", [])
                       if isinstance(x, dict) and str(x.get("email", "")).casefold() == email.casefold()), None)
        if not stored or not stored.get("secret"):
            raise VPNUIError("پنل حساب MTProto را ساخت اما secret آن قابل دریافت نیست.")
        credential = str(stored["secret"])

    return {
        "identity": identity, "credential": credential, "email": email,
        "expiry_ms": expiry, "client": client, "sub_id": subid,
    }


def render_connection(cfg, protocol, inbound_obj, username, credential, identity=None):
    protocol = str(protocol or "").lower()
    host = _host(cfg, inbound_obj)
    port = int(inbound_obj.get("port") or 0)
    settings = _json_object(inbound_obj.get("settings"))
    stream = _json_object(inbound_obj.get("streamSettings"))
    name = quote(str(username), safe="")
    identity = str(identity or credential or "")
    if protocol in ("wg-c", "awg", "gre", "ssh"):
        return "تنظیمات اتصال اختصاصی از API پنل دریافت می‌شود."
    if protocol == "openvpn":
        raise VPNUIError("برای OpenVPN باید فایل پروفایل را مستقیماً از API پنل دریافت و ارسال کنید.")
    if protocol in ("l2tp", "pptp", "openconnect", "sstp", "ikev2"):
        server = str(settings.get("serverAddr") or host) if protocol == "ikev2" else host
        port_text = f":{port}" if port else ""
        lines = [f"پروتکل: {protocol.upper()}", f"سرور: {server}{port_text}",
                 f"نام کاربری: {username}", f"رمز عبور: {credential}"]
        if protocol == "l2tp":
            psk = settings.get("ipsecPsk", "")
            if settings.get("ipsecEnable", True) and not psk:
                raise VPNUIError("Inbound L2TP فاقد IPsec PSK است؛ تحویل متوقف شد.")
            if settings.get("ipsecEnable", True):
                lines.append(f"IPsec PSK: {psk}")
            else:
                lines.append("حالت اتصال: L2TP RAW")
        elif protocol == "ikev2":
            if settings.get("authMode") == "psk":
                lines.append(f"IPsec PSK: {settings.get('psk', '')}")
            lines.append(f"پورت NAT-T: {settings.get('nattPort', 4500)}")
        return "\n".join(lines)
    if protocol == "mtproto":
        secret = str(credential)
        return (
            f"MTProto Proxy\nسرور: {host}\nپورت: {port}\nSecret: {secret}\n"
            f"لینک: tg://proxy?{urlencode({'server': host, 'port': port, 'secret': secret})}"
        )

    network = str(stream.get("network") or "tcp")
    security = str(stream.get("security") or "none")
    params = {"type": network, "security": security}
    sni = host
    alpn = ""
    if security == "tls":
        tls = _json_object(stream.get("tlsSettings"))
        sni = tls.get("serverName") or host
        alpn = ",".join(tls.get("alpn") or [])
    elif security == "reality":
        reality = _json_object(stream.get("realitySettings"))
        sni = reality.get("serverName") or host
        params.update({
            "fp": reality.get("fingerprint", "chrome"),
            "pbk": reality.get("publicKey", ""),
            "sid": (reality.get("shortIds") or [""])[0],
        })
    if alpn:
        params["alpn"] = alpn
    if network == "ws":
        ws = _json_object(stream.get("wsSettings"))
        params["path"] = ws.get("path", "/")
        headers = _json_object(ws.get("headers"))
        if headers.get("Host"):
            params["host"] = headers["Host"]
    elif network in ("grpc", "gun"):
        grpc = _json_object(stream.get("grpcSettings"))
        params["serviceName"] = grpc.get("serviceName", "")
    elif network == "httpupgrade":
        hu = _json_object(stream.get("httpupgradeSettings"))
        params["path"] = hu.get("path", "/")
        if hu.get("host"):
            params["host"] = hu["host"]
    params["sni"] = sni

    if protocol == "vless":
        params["encryption"] = "none"
        return f"لینک VLESS:\nvless://{identity}@{host}:{port}?{urlencode(params)}#{name}"
    if protocol == "vmess":
        client = next((x for x in settings.get("clients", [])
                       if isinstance(x, dict) and str(x.get("id")) == identity), {})
        vmess = {
            "v": "2", "ps": str(username), "add": host, "port": str(port),
            "id": identity, "aid": "0", "scy": client.get("security", "auto"),
            "net": network, "type": "none", "host": params.get("host", ""),
            "path": params.get("path", ""), "tls": "tls" if security == "tls" else "",
            "sni": sni,
        }
        link = "vmess://" + base64.b64encode(json.dumps(vmess, separators=(",", ":")).encode()).decode()
        return "لینک VMess:\n" + link
    if protocol == "trojan":
        return f"لینک Trojan:\ntrojan://{quote(credential, safe='')}@{host}:{port}?{urlencode(params)}#{name}"
    if protocol == "shadowsocks":
        method = settings.get("method") or "aes-128-gcm"
        raw = f"{method}:{credential}@{host}:{port}".encode()
        return "لینک Shadowsocks:\nss://" + base64.urlsafe_b64encode(raw).decode().rstrip("=") + "#" + name
    if protocol == "anytls":
        return f"لینک AnyTLS:\nanytls://{quote(credential, safe='')}@{host}:{port}?{urlencode({'sni': sni})}#{name}"
    if protocol == "tuic":
        inbound_settings = settings
        congestion = inbound_settings.get("congestionControl", "cubic")
        return (
            f"لینک TUIC:\ntuic://{quote(identity, safe='')}:{quote(credential, safe='')}@{host}:{port}?"
            + urlencode({"congestion_control": congestion, "udp_relay_mode": "native", "alpn": "h3", "sni": sni})
            + f"#{name}"
        )
    if protocol == "naive":
        client = next((x for x in settings.get("clients", [])
                       if isinstance(x, dict) and str(x.get("password")) == str(credential)), {})
        naive_user = client.get("username") or username
        return f"Naive Proxy:\nhttps://{quote(naive_user, safe='')}:{quote(credential, safe='')}@{host}:{port}"
    if protocol in ("hysteria", "hysteria2"):
        version = int(settings.get("version") or 2)
        scheme = "hysteria2" if version == 2 else "hysteria"
        return f"لینک Hysteria:\\n{scheme}://{quote(credential, safe='')}@{host}:{port}?{urlencode({'sni': sni, 'alpn': 'h3'})}#{name}"
    return f"پروتکل {protocol.upper()} ساخته شد؛ دریافت تنظیمات از پنل لازم است."


async def get_connection_details(
    panel, cfg, protocol, inbound_obj, username, credential, identity=None, transport="udp"
):
    protocol = str(protocol or "").lower()
    inbound_id = int(inbound_obj.get("id") or 0)
    if protocol == "openvpn":
        validate_openvpn_transport(inbound_obj, transport)
        profile = await panel.download_openvpn_profile(inbound_id, transport)
        return (
            f"OpenVPN {transport.upper()} | نام کاربری: {username} | رمز عبور: {credential}",
            f"{username}-{transport}.ovpn", profile,
        )
    generated = {"wg-c": "wgc", "awg": "awg", "gre": "gre", "ssh": "ssh"}
    if protocol in generated:
        rows = await panel.get_generated_configs(inbound_id, generated[protocol], username)
        if not rows:
            raise VPNUIError(f"پنل برای {protocol.upper()} هیچ تنظیماتی برنگرداند.")
        if protocol in ("wg-c", "awg"):
            files = [str(x.get("config") or "") for x in rows if x.get("config")]
            if not files:
                raise VPNUIError("فایل WireGuard از پنل دریافت نشد.")
            joined = "\n\n".join(f"# Device {i + 1}\n{value}" for i, value in enumerate(files))
            return joined, f"{username}-{protocol}.conf", joined.encode()
        if protocol == "gre":
            values = [str(x.get("config") or "") for x in rows if x.get("config")]
            if not values:
                raise VPNUIError("تنظیمات GRE از پنل دریافت نشد.")
            joined = "\n\n".join(values)
            return joined, f"{username}-gre.txt", joined.encode()
        first = rows[0]
        text = "\n".join(str(first.get(k)) for k in ("plain", "link", "singbox") if first.get(k))
        if not text:
            raise VPNUIError("تنظیمات SSH از پنل دریافت نشد.")
        return text, f"{username}-ssh.txt", text.encode()
    text = render_connection(cfg, protocol, inbound_obj, username, credential, identity)
    return text, None, None

 
async def topup_panel_account(panel, account, gigabytes):
    """Add quota to an existing VPN-UI client without resetting usage or expiry."""
    gigabytes = int(gigabytes)
    if gigabytes < 1:
        raise ValueError("افزایش حجم باید حداقل ۱ گیگابایت باشد.")
    inbound = await panel.get_inbound(account["inbound_id"])
    settings = _json_object(inbound.get("settings"))
    protocol = str(account["protocol"]).lower()
    identity_field = IDENTITY_FIELD.get(protocol)
    if not identity_field:
        raise VPNUIError(f"فیلد هویت پروتکل {protocol} ناشناخته است.")
    match = next(
        (client for client in settings.get("clients", [])
         if isinstance(client, dict)
         and str(client.get(identity_field, "")) == str(account["panel_identity"])),
        None,
    )
    if match is None:
        raise VPNUIError("حساب مقصد در Inbound پنل پیدا نشد؛ افزایش حجم متوقف شد.")
    current_total = int(match.get("totalGB") or 0)
    if current_total <= 0:
        # Only convert a time-limited zero-quota account to a metered account.
        # An actually unlimited account must never be silently changed.
        if int(account.get("volume_gb") or 0) != 0 or int(account.get("expiry_ms") or 0) <= 0:
            raise VPNUIError("حساب نامحدود است یا سقف حجم آن در VPN-UI قابل تشخیص نیست.")
        new_total = gb_bytes(gigabytes)
    else:
        new_total = current_total + gb_bytes(gigabytes)
    if new_total <= current_total:
        raise VPNUIError("محاسبه حجم جدید معتبر نیست.")
    # Do not touch expiryTime, up/down counters, reset, or enable state.
    match["totalGB"] = new_total
    result = await panel.update_client(account["inbound_id"], account["panel_identity"], match)
    if not isinstance(result, dict) or result.get("success") is False or result.get("dry_run"):
        raise VPNUIError("پنل افزایش حجم را تأیید نکرد.")
    return int(account["volume_gb"] or 0) + gigabytes


async def renew_panel_account(panel, account, months, volume_gb):
    inbound = await panel.get_inbound(account["inbound_id"])
    settings = _json_object(inbound.get("settings"))
    protocol = str(account["protocol"]).lower()
    identity_field = IDENTITY_FIELD.get(protocol)
    if not identity_field:
        raise VPNUIError(f"فیلد هویت پروتکل {protocol} ناشناخته است.")
    match = next(
        (client for client in settings.get("clients", [])
         if isinstance(client, dict)
         and str(client.get(identity_field, "")) == str(account["panel_identity"])),
        None,
    )
    if match is None:
        raise VPNUIError("حساب در Inbound پنل پیدا نشد؛ تمدید متوقف شد.")
    now = int(time.time() * 1000)
    current = int(match.get("expiryTime") or account["expiry_ms"] or 0)
    base = max(now, current)
    expiry = add_months_ms(months, base)
    match["expiryTime"] = expiry
    match["totalGB"] = gb_bytes(volume_gb)
    match["enable"] = True
    match["reset"] = 0
    result = await panel.update_client(account["inbound_id"], account["panel_identity"], match)
    if not isinstance(result, dict) or result.get("success") is False or result.get("dry_run"):
        raise VPNUIError("پنل تمدید حساب را تأیید نکرد.")
    return expiry
