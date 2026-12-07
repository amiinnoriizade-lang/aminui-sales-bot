"""Encrypted credentials and verified server-side adapters for ZarinPal v4 and Zibal."""
from __future__ import annotations
import hashlib, os, secrets
from urllib.parse import quote
import httpx
from cryptography.fernet import Fernet, InvalidToken

PROVIDERS={"zarinpal","zibal"}
TIMEOUT=httpx.Timeout(12.0,connect=5.0)

def _fernet():
    key=os.getenv("APP_ENCRYPTION_KEY","").strip()
    if not key: raise RuntimeError("APP_ENCRYPTION_KEY is required")
    return Fernet(key.encode())

def encrypt_secret(value):
    value=str(value or "").strip()
    if not value: raise ValueError("کلید پذیرنده خالی است.")
    return _fernet().encrypt(value.encode()).decode()

def decrypt_secret(value):
    try: return _fernet().decrypt(str(value).encode()).decode()
    except (InvalidToken,ValueError,TypeError):
        raise RuntimeError("کلید ذخیره‌شده درگاه قابل رمزگشایی نیست؛ APP_ENCRYPTION_KEY را بررسی کنید.")

def ensure_payment_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS gateway_payment_configs(
      provider TEXT PRIMARY KEY CHECK(provider IN ('zarinpal','zibal')),
      secret_enc TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
      sandbox INTEGER NOT NULL DEFAULT 1 CHECK(sandbox IN (0,1)),
      updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS gateway_payments(
      id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER NOT NULL UNIQUE,
      provider TEXT NOT NULL CHECK(provider IN ('zarinpal','zibal')),
      token_hash TEXT NOT NULL UNIQUE,amount_toman INTEGER NOT NULL CHECK(amount_toman>0),
      amount_rial INTEGER NOT NULL CHECK(amount_rial>0),gateway_token TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','failed')),
      reference TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      paid_at TEXT,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gateway_payments_status ON gateway_payments(status,created_at)")

def save_provider_config(conn,provider,secret,enabled,sandbox):
    if provider not in PROVIDERS: raise ValueError("درگاه نامعتبر است.")
    enc=encrypt_secret(secret); ensure_payment_tables(conn)
    conn.execute("""INSERT INTO gateway_payment_configs(provider,secret_enc,enabled,sandbox)
      VALUES(?,?,?,?) ON CONFLICT(provider) DO UPDATE SET secret_enc=excluded.secret_enc,
      enabled=excluded.enabled,sandbox=excluded.sandbox,updated_at=CURRENT_TIMESTAMP""",
      (provider,enc,int(bool(enabled)),int(bool(sandbox))))

def get_provider_config(conn,provider):
    if provider not in PROVIDERS: raise ValueError("درگاه نامعتبر است.")
    ensure_payment_tables(conn)
    row=conn.execute("SELECT secret_enc,enabled,sandbox FROM gateway_payment_configs WHERE provider=?",(provider,)).fetchone()
    if not row: return None
    return {"secret":decrypt_secret(row["secret_enc"]),"enabled":bool(row["enabled"]),"sandbox":bool(row["sandbox"])}

def create_gateway_payment(provider,secret,sandbox,amount_toman,callback_url,order_id,description):
    amount_toman=int(amount_toman)
    if amount_toman<=0 or amount_toman>10**10: raise ValueError("مبلغ سفارش نامعتبر است.")
    rial=amount_toman*10
    with httpx.Client(timeout=TIMEOUT) as client:
        if provider=="zarinpal":
            base="https://sandbox.zarinpal.com" if sandbox else "https://api.zarinpal.com"
            res=client.post(base+"/pg/v4/payment/request.json",json={"merchant_id":secret,"amount":rial,"callback_url":callback_url,"description":description[:240],"metadata":{"order_id":str(order_id)}})
            res.raise_for_status(); data=(res.json().get("data") or {})
            if data.get("code")!=100 or not data.get("authority"): raise RuntimeError("زرین‌پال درخواست پرداخت را نپذیرفت.")
            authority=str(data["authority"]); paybase="https://sandbox.zarinpal.com" if sandbox else "https://www.zarinpal.com"
            return authority,paybase+"/pg/StartPay/"+quote(authority,safe="")
        if provider=="zibal":
            res=client.post("https://gateway.zibal.ir/v1/request",json={"merchant":secret,"amount":rial,"callbackUrl":callback_url,"description":description[:240],"orderId":str(order_id)})
            res.raise_for_status(); data=res.json()
            if data.get("result")!=100 or not data.get("trackId"): raise RuntimeError("زیبال درخواست پرداخت را نپذیرفت.")
            track=str(data["trackId"]); return track,"https://gateway.zibal.ir/start/"+quote(track,safe="")
    raise ValueError("درگاه پشتیبانی نمی‌شود.")

def verify_gateway_payment(provider,secret,sandbox,amount_rial,gateway_token):
    with httpx.Client(timeout=TIMEOUT) as client:
        if provider=="zarinpal":
            base="https://sandbox.zarinpal.com" if sandbox else "https://api.zarinpal.com"
            res=client.post(base+"/pg/v4/payment/verify.json",json={"merchant_id":secret,"amount":int(amount_rial),"authority":gateway_token})
            res.raise_for_status(); data=(res.json().get("data") or {})
            if data.get("code")==100: return True,str(data.get("ref_id") or "")
            return False,"already_verified" if data.get("code")==101 else "verification_failed"
        if provider=="zibal":
            res=client.post("https://gateway.zibal.ir/v1/verify",json={"merchant":secret,"trackId":int(gateway_token)})
            res.raise_for_status(); data=res.json()
            if data.get("result")==100 and int(data.get("amount") or 0)==int(amount_rial):
                return True,str(data.get("refNumber") or gateway_token)
            return False,"already_verified" if data.get("result")==201 else "verification_failed"
    raise ValueError("درگاه پشتیبانی نمی‌شود.")

def new_checkout_token():
    raw=secrets.token_urlsafe(32)
    return raw,hashlib.sha256(raw.encode()).hexdigest()
