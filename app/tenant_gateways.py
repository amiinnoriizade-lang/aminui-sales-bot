"""Tenant-scoped Iranian bank gateway credentials and API adapters.

Owner 0 is the main manager; positive owner IDs are representative IDs.
Credentials are encrypted at rest and are never returned by list operations.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from urllib.parse import quote

import httpx
from cryptography.fernet import Fernet, InvalidToken

PROVIDERS = {"idpay", "payping", "nextpay", "vandar"}
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
MAX_AMOUNT_TOMAN = 10**12


def _fernet():
    key = os.getenv("APP_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("APP_ENCRYPTION_KEY is required")
    return Fernet(key.encode())


def _owner(owner_type, owner_id):
    kind = str(owner_type or "").strip().lower()
    ident = int(owner_id)
    if kind not in ("manager", "representative") or ident < 0:
        raise ValueError("مالک تنظیمات درگاه نامعتبر است.")
    if kind == "manager" and ident != 0:
        raise ValueError("شناسه مالک مدیر باید صفر باشد.")
    if kind == "representative" and ident <= 0:
        raise ValueError("شناسه نماینده نامعتبر است.")
    return kind, ident


def ensure_tenant_gateway_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS tenant_gateway_configs(
        owner_type TEXT NOT NULL CHECK(owner_type IN ('manager','representative')),
        owner_id INTEGER NOT NULL CHECK(owner_id>=0),
        provider TEXT NOT NULL CHECK(provider IN ('idpay','payping','nextpay','vandar')),
        secret_enc TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
        sandbox INTEGER NOT NULL DEFAULT 1 CHECK(sandbox IN (0,1)),
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(owner_type,owner_id,provider),
        CHECK((owner_type='manager' AND owner_id=0) OR
              (owner_type='representative' AND owner_id>0))
    )""")


def save_tenant_gateway_config(conn, owner_type, owner_id, provider, secret, enabled, sandbox=True):
    kind, ident = _owner(owner_type, owner_id)
    provider = str(provider or "").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError("درگاه پشتیبانی نمی‌شود.")
    value = str(secret or "").strip()
    if not value or len(value) > 2000:
        raise ValueError("کلید یا شناسه پذیرنده معتبر نیست.")
    encrypted = _fernet().encrypt(value.encode()).decode()
    ensure_tenant_gateway_tables(conn)
    conn.execute("""INSERT INTO tenant_gateway_configs
        (owner_type,owner_id,provider,secret_enc,enabled,sandbox)
        VALUES(?,?,?,?,?,?)
        ON CONFLICT(owner_type,owner_id,provider) DO UPDATE SET
          secret_enc=excluded.secret_enc,enabled=excluded.enabled,
          sandbox=excluded.sandbox,updated_at=CURRENT_TIMESTAMP""",
        (kind, ident, provider, encrypted, int(bool(enabled)), int(bool(sandbox))))


def get_tenant_gateway_config(conn, owner_type, owner_id, provider):
    kind, ident = _owner(owner_type, owner_id)
    provider = str(provider or "").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError("درگاه پشتیبانی نمی‌شود.")
    ensure_tenant_gateway_tables(conn)
    row = conn.execute("""SELECT secret_enc,enabled,sandbox FROM tenant_gateway_configs
        WHERE owner_type=? AND owner_id=? AND provider=?""",
        (kind, ident, provider)).fetchone()
    if not row:
        return None
    try:
        secret = _fernet().decrypt(str(row["secret_enc"]).encode()).decode()
    except (InvalidToken, ValueError, TypeError):
        raise RuntimeError("کلید ذخیره‌شده درگاه قابل رمزگشایی نیست؛ APP_ENCRYPTION_KEY را بررسی کنید.")
    return {"secret": secret, "enabled": bool(row["enabled"]), "sandbox": bool(row["sandbox"])}


def list_tenant_gateway_configs(conn, owner_type, owner_id):
    kind, ident = _owner(owner_type, owner_id)
    ensure_tenant_gateway_tables(conn)
    rows = conn.execute("""SELECT provider,enabled,sandbox,updated_at
        FROM tenant_gateway_configs WHERE owner_type=? AND owner_id=? ORDER BY provider""",
        (kind, ident)).fetchall()
    return [dict(row) for row in rows]


def _json(response):
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("پاسخ درگاه JSON معتبر نیست.") from exc
    if not isinstance(data, dict):
        raise RuntimeError("ساختار پاسخ درگاه نامعتبر است.")
    return data


def create_tenant_gateway_payment(provider, secret, sandbox, amount_toman,
                                  callback_url, order_id, description="", customer=None):
    provider = str(provider or "").strip().lower()
    amount = int(amount_toman)
    if provider not in PROVIDERS:
        raise ValueError("درگاه پشتیبانی نمی‌شود.")
    if not 1 <= amount <= MAX_AMOUNT_TOMAN:
        raise ValueError("مبلغ سفارش نامعتبر است.")
    if not str(callback_url).startswith("https://"):
        raise ValueError("آدرس بازگشت درگاه باید HTTPS باشد.")
    order_ref = str(order_id)
    desc = str(description or "")[:240]
    with httpx.Client(timeout=TIMEOUT) as client:
        if provider == "idpay":
            headers = {"X-API-KEY": secret}
            if sandbox:
                headers["X-SANDBOX"] = "1"
            data = _json(client.post("https://api.idpay.ir/v1.1/payment",
                headers=headers, json={"order_id": order_ref, "amount": amount * 10,
                    "callback": callback_url, "desc": desc}))
            token = str(data.get("id") or "")
            url = str(data.get("link") or "")
            if not token or not url.startswith("https://"):
                raise RuntimeError("آیدی‌پی شناسه یا لینک پرداخت معتبر برنگرداند.")
            return token, url, {"order_id": order_ref}
        if provider == "payping":
            customer = customer or {}
            payer_identity = str(customer.get("payer_identity") or "").strip()
            payer_name = str(customer.get("payer_name") or "").strip()
            if not payer_identity or not payer_name:
                raise ValueError("برای پرداخت پی‌پینگ، نام و شماره موبایل یا ایمیل پرداخت‌کننده لازم است.")
            data = _json(client.post("https://api.payping.ir/v3/pay",
                headers={"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
                json={"amount": amount, "returnUrl": callback_url,
                    "payerIdentity": payer_identity, "payerName": payer_name,
                    "clientRefId": order_ref, "description": desc}))
            code = str(data.get("paymentCode") or "")
            url = str(data.get("url") or "")
            if not code or not url.startswith("https://"):
                raise RuntimeError("پی‌پینگ کد یا لینک پرداخت معتبر برنگرداند.")
            return code, url, {"order_id": order_ref}
        if provider == "nextpay":
            data = _json(client.post("https://nextpay.org/nx/gateway/token",
                data={"api_key": secret, "order_id": order_ref, "amount": amount,
                    "callback_uri": callback_url, "currency": "IRT"}))
            trans_id = str(data.get("trans_id") or "")
            code = data.get("code")
            if code not in (0, "0") or not trans_id:
                raise RuntimeError("نکست‌پی نتوانست توکن پرداخت بسازد.")
            return trans_id, "https://nextpay.org/nx/gateway/payment/" + quote(trans_id, safe=""), {"order_id": order_ref}
        if provider == "vandar":
            data = _json(client.post("https://ipg.vandar.io/api/v3/send",
                json={"api_key": secret, "amount": amount * 10, "callback_url": callback_url,
                    "factorNumber": order_ref, "description": desc}))
            token = str(data.get("token") or (data.get("data") or {}).get("token") or "")
            status = data.get("status", (data.get("data") or {}).get("status"))
            if not token or status not in (1, "1", True):
                raise RuntimeError("وند‌ار توکن پرداخت معتبر برنگرداند.")
            return token, "https://ipg.vandar.io/v3/" + quote(token, safe=""), {"order_id": order_ref}
    raise ValueError("درگاه پشتیبانی نمی‌شود.")


def verify_tenant_gateway_payment(provider, secret, sandbox, amount_toman,
                                   gateway_token, callback_data=None, order_id=None):
    provider = str(provider or "").strip().lower()
    amount = int(amount_toman)
    if provider not in PROVIDERS or not 1 <= amount <= MAX_AMOUNT_TOMAN:
        raise ValueError("اطلاعات تأیید پرداخت نامعتبر است.")
    callback_data = callback_data or {}
    with httpx.Client(timeout=TIMEOUT) as client:
        if provider == "idpay":
            callback_status = callback_data.get("status")
            if callback_status not in (None, "", 100, "100", 101, "101"):
                return False, "payment_not_successful"
            returned_id = str(callback_data.get("id") or callback_data.get("idpay_id") or gateway_token)
            if returned_id != str(gateway_token):
                return False, "gateway_token_mismatch"
            returned_order = str(callback_data.get("order_id") or "")
            if returned_order and order_id is not None and returned_order != str(order_id):
                return False, "order_mismatch"
            headers = {"X-API-KEY": secret}
            if sandbox:
                headers["X-SANDBOX"] = "1"
            data = _json(client.post("https://api.idpay.ir/v1.1/payment/verify",
                headers=headers, json={"id": returned_id, "order_id": str(order_id)}))
            paid = data.get("status") in (100, "100", 101, "101")
            verified_order = str(data.get("order_id") or "")
            actual = int(data.get("amount") or 0)
            return (paid and verified_order == str(order_id) and actual == amount * 10,
                    str(data.get("track_id") or returned_id) if paid and verified_order == str(order_id) and actual == amount * 10 else "verification_failed")
        if provider == "payping":
            returned = dict(callback_data)
            nested = returned.get("data")
            if isinstance(nested, str):
                try:
                    nested = json.loads(nested)
                except (TypeError, ValueError):
                    nested = {}
            if isinstance(nested, dict):
                returned.update(nested)
            if returned.get("status") not in (None, "", "1", 1):
                return False, "payment_not_successful"
            ref_id = returned.get("refid") or returned.get("paymentRefId") or returned.get("paymentRefID")
            payment_code = returned.get("paymentCode") or returned.get("paymentcode") or gateway_token
            if str(payment_code) != str(gateway_token):
                return False, "gateway_token_mismatch"
            if not ref_id or not payment_code:
                return False, "missing_callback_reference"
            response = client.post("https://api.payping.ir/v3/pay/verify",
                headers={"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
                json={"paymentRefId": int(ref_id), "paymentCode": str(payment_code), "amount": amount})
            if getattr(response, "status_code", 200) in (202, 502):
                return False, "verification_pending"
            data = _json(response)
            actual = int(data.get("amount") or 0)
            same_order = str(data.get("clientRefId") or "") == str(order_id)
            ok = actual == amount and same_order
            return ok, str(data.get("paymentRefId") or ref_id) if ok else "verification_failed"
        if provider == "nextpay":
            trans_id = str(callback_data.get("trans_id") or gateway_token)
            if trans_id != str(gateway_token):
                return False, "gateway_token_mismatch"
            returned_order = str(callback_data.get("order_id") or "")
            if returned_order and order_id is not None and returned_order != str(order_id):
                return False, "order_mismatch"
            data = _json(client.post("https://nextpay.org/nx/gateway/verify",
                data={"api_key": secret, "trans_id": trans_id, "amount": amount, "currency": "IRT"}))
            actual = int(data.get("amount") or 0)
            same_order = str(data.get("order_id") or "") == str(order_id)
            ok = data.get("code") in (0, "0") and actual == amount and same_order
            return ok, str(data.get("Shaparak_Ref_Id") or trans_id) if ok else "verification_failed"
        if provider == "vandar":
            token = str(callback_data.get("token") or gateway_token)
            if token != str(gateway_token):
                return False, "gateway_token_mismatch"
            if callback_data.get("payment_status") != "OK":
                return False, "payment_not_successful"
            data = _json(client.post("https://ipg.vandar.io/api/v3/verify",
                json={"api_key": secret, "token": token}))
            ok = data.get("status") in (1, "1", True)
            try:
                # Vandar's amount may include payer-paid fees. realAmount is
                # the net merchant credit and must equal the order amount.
                actual_rial = int(float(data.get("realAmount") or 0))
            except (TypeError, ValueError):
                return False, "verification_failed"
            same_order = str(data.get("factorNumber") or "") == str(order_id)
            ok = ok and actual_rial == amount * 10 and same_order
            return ok, str(data.get("transId") or token) if ok else "verification_failed"
    raise ValueError("درگاه پشتیبانی نمی‌شود.")


def new_tenant_checkout_token():
    raw = secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def ensure_tenant_gateway_payment_table(conn):
    ensure_tenant_gateway_tables(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS tenant_gateway_payments(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL UNIQUE,
        owner_type TEXT NOT NULL CHECK(owner_type IN ('manager','representative')),
        owner_id INTEGER NOT NULL CHECK(owner_id>=0),
        provider TEXT NOT NULL CHECK(provider IN ('idpay','payping','nextpay','vandar')),
        token_hash TEXT NOT NULL UNIQUE,
        gateway_token TEXT NOT NULL DEFAULT '',
        checkout_url TEXT NOT NULL DEFAULT '',
        amount_toman INTEGER NOT NULL CHECK(amount_toman>0),
        status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','failed')),
        reference TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        paid_at TEXT,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK((owner_type='manager' AND owner_id=0) OR
              (owner_type='representative' AND owner_id>0))
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tenant_gateway_payments_status ON tenant_gateway_payments(status,created_at)")


def create_tenant_checkout_link(db_path, order_id, provider, owner_type, owner_id):
    """Create an unguessable checkout URL only for the true owner of an order."""
    from urllib.parse import urlparse
    base = os.getenv("WEB_PUBLIC_URL", "").strip().rstrip("/")
    if urlparse(base).scheme != "https" or not urlparse(base).netloc:
        raise RuntimeError("WEB_PUBLIC_URL باید یک دامنه عمومی HTTPS باشد.")
    kind, ident = _owner(owner_type, owner_id)
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        ensure_tenant_gateway_payment_table(conn)
        order = conn.execute("SELECT id,amount,status,representative_id FROM orders WHERE id=?", (int(order_id),)).fetchone()
        if not order or order["status"] != "awaiting_receipt":
            raise ValueError("سفارش پیدا نشد یا در انتظار پرداخت نیست.")
        actual_kind = "representative" if order["representative_id"] else "manager"
        actual_id = int(order["representative_id"] or 0)
        if (actual_kind, actual_id) != (kind, ident):
            raise ValueError("این سفارش متعلق به حساب شما نیست.")
        config = get_tenant_gateway_config(conn, kind, ident, provider)
        if not config or not config["enabled"]:
            raise ValueError("این درگاه برای مالک سفارش تنظیم و فعال نشده است.")
        existing = conn.execute("SELECT status FROM tenant_gateway_payments WHERE order_id=?", (int(order_id),)).fetchone()
        if existing and existing["status"] == "paid":
            raise ValueError("این سفارش قبلاً پرداخت شده است.")
        if existing and existing["status"] == "pending":
            raise ValueError("برای این سفارش قبلاً لینک پرداخت صادر شده است؛ همان لینک قبلی را استفاده کنید.")
        raw, digest = new_tenant_checkout_token()
        conn.execute("""INSERT INTO tenant_gateway_payments
            (order_id,owner_type,owner_id,provider,token_hash,amount_toman,status)
            VALUES(?,?,?,?,?,?,'pending')
            ON CONFLICT(order_id) DO UPDATE SET owner_type=excluded.owner_type,
              owner_id=excluded.owner_id,provider=excluded.provider,token_hash=excluded.token_hash,
              gateway_token='',checkout_url='',amount_toman=excluded.amount_toman,
              status='pending',reference='',updated_at=CURRENT_TIMESTAMP""",
            (int(order_id), kind, ident, str(provider), digest, int(order["amount"])))
        conn.commit()
        return base + "/tenant-checkout/" + raw
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize_tenant_gateway_storage(db_path):
    conn = sqlite3.connect(str(db_path), timeout=15)
    try:
        ensure_tenant_gateway_payment_table(conn)
        conn.commit()
    finally:
        conn.close()
