"""Tenant-scoped Iranian bank gateway credentials and API adapters.

Owner 0 is the main manager; positive owner IDs are representative IDs.
Credentials are encrypted at rest and are never returned by list operations.
"""
from __future__ import annotations

import hashlib
import os
import secrets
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
                                  callback_url, order_id, description=""):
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
            data = _json(client.post("https://api.payping.ir/v3/pay",
                headers={"Authorization": secret, "Content-Type": "application/json"},
                json={"amount": amount, "returnUrl": callback_url,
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
                data={"api_key": secret, "amount": amount, "callback_url": callback_url,
                    "factorNumber": order_ref, "description": desc}))
            token = str(data.get("token") or (data.get("data") or {}).get("token") or "")
            status = data.get("status", (data.get("data") or {}).get("status"))
            if not token or status not in (1, "1", True, None):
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
            returned_id = str(callback_data.get("id") or callback_data.get("idpay_id") or gateway_token)
            returned_order = str(callback_data.get("order_id") or "")
            if returned_order and order_id is not None and returned_order != str(order_id):
                return False, "order_mismatch"
            headers = {"X-API-KEY": secret}
            if sandbox:
                headers["X-SANDBOX"] = "1"
            data = _json(client.post("https://api.idpay.ir/v1.1/payment/verify",
                headers=headers, json={"id": returned_id, "order_id": str(order_id)}))
            paid = data.get("status") in (100, "100", 101, "101")
            actual = int(data.get("amount") or 0)
            return (paid and actual == amount * 10,
                    str(data.get("track_id") or returned_id) if paid and actual == amount * 10 else "verification_failed")
        if provider == "payping":
            ref_id = callback_data.get("refid") or callback_data.get("paymentRefId")
            payment_code = callback_data.get("paymentCode") or callback_data.get("paymentcode") or gateway_token
            if not ref_id or not payment_code:
                return False, "missing_callback_reference"
            data = _json(client.post("https://api.payping.ir/v3/pay/verify",
                headers={"Authorization": secret, "Content-Type": "application/json"},
                json={"paymentRefId": int(ref_id), "paymentCode": str(payment_code), "amount": amount}))
            actual = int(data.get("amount") or 0)
            same_order = not data.get("clientRefId") or str(data.get("clientRefId")) == str(order_id)
            ok = actual == amount and same_order
            return ok, str(data.get("paymentRefId") or ref_id) if ok else "verification_failed"
        if provider == "nextpay":
            trans_id = str(callback_data.get("trans_id") or gateway_token)
            returned_order = str(callback_data.get("order_id") or "")
            if returned_order and order_id is not None and returned_order != str(order_id):
                return False, "order_mismatch"
            data = _json(client.post("https://nextpay.org/nx/gateway/verify",
                data={"api_key": secret, "trans_id": trans_id, "amount": amount, "currency": "IRT"}))
            actual = int(data.get("amount") or amount)
            same_order = not data.get("order_id") or str(data.get("order_id")) == str(order_id)
            ok = data.get("code") in (0, "0") and actual == amount and same_order
            return ok, str(data.get("Shaparak_Ref_Id") or trans_id) if ok else "verification_failed"
        if provider == "vandar":
            token = str(callback_data.get("token") or gateway_token)
            if callback_data.get("payment_status") not in (None, "", "OK"):
                return False, "payment_not_successful"
            data = _json(client.post("https://ipg.vandar.io/api/v3/verify",
                data={"api_key": secret, "token": token}))
            ok = data.get("status") in (1, "1", True)
            actual = data.get("realAmount", data.get("amount"))
            try:
                # Vandar's IPG verify amount is in Rial when realAmount is present;
                # the documented amount field is compared as Toman otherwise.
                actual_toman = int(actual) // 10 if "realAmount" in data else int(float(actual))
            except (TypeError, ValueError):
                return False, "verification_failed"
            same_order = not data.get("factorNumber") or str(data.get("factorNumber")) == str(order_id)
            ok = ok and actual_toman == amount and same_order
            return ok, str(data.get("transId") or token) if ok else "verification_failed"
    raise ValueError("درگاه پشتیبانی نمی‌شود.")


def new_tenant_checkout_token():
    raw = secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode()).hexdigest()
