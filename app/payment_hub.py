"""Extensible hosted-crypto and direct-wallet payment methods for AMIN SALES."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import time
from decimal import Decimal, InvalidOperation, ROUND_UP
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken

TIMEOUT=httpx.Timeout(15.0,connect=5.0)
COINO_BASE="https://coino.live/api/v2"
METHOD_KINDS={"coino_live","custom_rest"}

def _fernet():
    key=os.getenv("APP_ENCRYPTION_KEY","").strip()
    if not key:
        raise RuntimeError("APP_ENCRYPTION_KEY is required")
    return Fernet(key.encode())

def _seal(value):
    return _fernet().encrypt(json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()).decode()

def _unseal(value):
    try:
        data=json.loads(_fernet().decrypt(str(value).encode()).decode())
    except (InvalidToken,ValueError,TypeError,KeyError):
        raise RuntimeError("تنظیمات رمز‌شده درگاه قابل خواندن نیست؛ APP_ENCRYPTION_KEY را بررسی کنید.")
    if not isinstance(data,dict):
        raise RuntimeError("ساختار تنظیمات درگاه نامعتبر است.")
    return data

def ensure_hub_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS payment_checkout_sessions(
      id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER NOT NULL UNIQUE,
      token_hash TEXT NOT NULL UNIQUE,amount_toman INTEGER NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','used','expired')),
      expires_at TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS payment_methods(
      method_key TEXT PRIMARY KEY,kind TEXT NOT NULL,name TEXT NOT NULL,
      config_enc TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
      created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS payment_hub_transactions(
      id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER NOT NULL UNIQUE,
      method_key TEXT NOT NULL,token_hash TEXT NOT NULL UNIQUE,
      idempotency_key TEXT NOT NULL UNIQUE,provider_payment_id TEXT NOT NULL DEFAULT '',
      checkout_url TEXT NOT NULL DEFAULT '',amount_toman INTEGER NOT NULL,
      requested_amount TEXT NOT NULL DEFAULT '',requested_currency TEXT NOT NULL DEFAULT 'USD',
      status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','confirming','partially_paid','paid','expired','cancelled','failed','submitted','review','rejected')),
      reference TEXT NOT NULL DEFAULT '',provider_payload TEXT NOT NULL DEFAULT '',
      expires_at TEXT,paid_at TEXT,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_hub_provider_payment ON payment_hub_transactions(method_key,provider_payment_id) WHERE provider_payment_id<>''")
    conn.execute("""CREATE TABLE IF NOT EXISTS crypto_wallet_methods(
      method_key TEXT PRIMARY KEY,asset TEXT NOT NULL,network TEXT NOT NULL,
      wallet_address TEXT NOT NULL,token_contract TEXT NOT NULL DEFAULT '',
      toman_per_coin TEXT NOT NULL,decimals INTEGER NOT NULL DEFAULT 8,
      confirmations INTEGER NOT NULL DEFAULT 1,instructions TEXT NOT NULL DEFAULT '',
      enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
      created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS crypto_wallet_payments(
      id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER NOT NULL UNIQUE,
      method_key TEXT NOT NULL,token_hash TEXT NOT NULL UNIQUE,
      amount_toman INTEGER NOT NULL,expected_amount TEXT NOT NULL,
      asset TEXT NOT NULL,network TEXT NOT NULL,wallet_address TEXT NOT NULL,
      txid TEXT NOT NULL DEFAULT '',instructions TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','submitted','paid','rejected','expired')),
      expires_at TEXT NOT NULL,reviewed_by TEXT NOT NULL DEFAULT '',
      reviewed_at TEXT,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    cols={r[1] for r in conn.execute("PRAGMA table_info(crypto_wallet_payments)").fetchall()}
    if "instructions" not in cols:
        conn.execute("ALTER TABLE crypto_wallet_payments ADD COLUMN instructions TEXT NOT NULL DEFAULT ''")
    if "confirmations" not in cols:
        conn.execute("ALTER TABLE crypto_wallet_payments ADD COLUMN confirmations INTEGER NOT NULL DEFAULT 1")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_wallet_txid ON crypto_wallet_payments(txid) WHERE txid<>''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_hub_status ON payment_hub_transactions(status,created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wallet_status ON crypto_wallet_payments(status,created_at)")

def save_hosted_method(conn,method_key,kind,name,config,enabled):
    if kind not in METHOD_KINDS: raise ValueError("نوع درگاه پشتیبانی نمی‌شود.")
    if not method_key or len(method_key)>48 or not method_key.replace("_","").replace("-","").isalnum():
        raise ValueError("شناسه درگاه نامعتبر است.")
    if not name or len(name)>80: raise ValueError("نام درگاه نامعتبر است.")
    ensure_hub_tables(conn)
    conn.execute("""INSERT INTO payment_methods(method_key,kind,name,config_enc,enabled)
      VALUES(?,?,?,?,?) ON CONFLICT(method_key) DO UPDATE SET kind=excluded.kind,
      name=excluded.name,config_enc=excluded.config_enc,enabled=excluded.enabled,
      updated_at=CURRENT_TIMESTAMP""",(method_key,kind,name,_seal(config),int(bool(enabled))))

def get_hosted_method(conn,method_key):
    ensure_hub_tables(conn)
    row=conn.execute("SELECT * FROM payment_methods WHERE method_key=?",(method_key,)).fetchone()
    if not row: return None
    return {"method_key":row["method_key"],"kind":row["kind"],"name":row["name"],
            "config":_unseal(row["config_enc"]),"enabled":bool(row["enabled"])}

def list_hosted_methods(conn):
    ensure_hub_tables(conn)
    rows=conn.execute("SELECT method_key,kind,name,enabled,updated_at FROM payment_methods ORDER BY name").fetchall()
    return [dict(r) for r in rows]

def save_wallet_method(conn,method_key,asset,network,address,toman_per_coin,decimals,confirmations,instructions,enabled,token_contract=""):
    ensure_hub_tables(conn)
    try:
        rate=Decimal(str(toman_per_coin))
    except InvalidOperation:
        raise ValueError("نرخ تومان هر واحد رمزارز نامعتبر است.")
    if rate<=0 or rate>Decimal("1e18"): raise ValueError("نرخ تبدیل باید مثبت باشد.")
    if not method_key or len(method_key)>48 or not method_key.replace("_","").replace("-","").isalnum(): raise ValueError("شناسه روش نامعتبر است.")
    if not asset or len(asset)>24 or not network or len(network)>48: raise ValueError("نام ارز یا شبکه نامعتبر است.")
    if not address or len(address)>200 or any(ch.isspace() for ch in address): raise ValueError("آدرس کیف پول نامعتبر است.")
    if not 0<=int(decimals)<=18 or not 1<=int(confirmations)<=10000: raise ValueError("تعداد اعشار یا تأیید شبکه نامعتبر است.")
    if len(token_contract)>200 or len(instructions)>1000: raise ValueError("اطلاعات اضافی بیش از حد مجاز است.")
    conn.execute("""INSERT INTO crypto_wallet_methods(method_key,asset,network,wallet_address,token_contract,
      toman_per_coin,decimals,confirmations,instructions,enabled) VALUES(?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(method_key) DO UPDATE SET asset=excluded.asset,network=excluded.network,
      wallet_address=excluded.wallet_address,token_contract=excluded.token_contract,
      toman_per_coin=excluded.toman_per_coin,decimals=excluded.decimals,
      confirmations=excluded.confirmations,instructions=excluded.instructions,
      enabled=excluded.enabled,updated_at=CURRENT_TIMESTAMP""",
      (method_key,asset.upper(),network,address,token_contract,str(rate),int(decimals),int(confirmations),instructions,int(bool(enabled))))

def list_wallet_methods(conn,enabled_only=False):
    ensure_hub_tables(conn)
    sql="SELECT * FROM crypto_wallet_methods"+(" WHERE enabled=1" if enabled_only else "")+" ORDER BY asset,network"
    return [dict(r) for r in conn.execute(sql).fetchall()]

def wallet_quote(amount_toman,rate_toman_per_coin,decimals):
    amount=Decimal(int(amount_toman))/Decimal(str(rate_toman_per_coin))
    quantum=Decimal(1).scaleb(-int(decimals))
    return format(amount.quantize(quantum,rounding=ROUND_UP),"f")

def _validate_public_https(url):
    parsed=urlsplit(str(url or ""))
    if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("نشانی درگاه باید HTTPS معتبر و بدون اطلاعات ورود داخل URL باشد.")
    host=parsed.hostname.lower()
    if host in {"localhost","localhost.localdomain"}:
        raise ValueError("نشانی محلی برای درگاه مجاز نیست.")
    try:
        addresses={ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host,None,type=socket.SOCK_STREAM)}
    except OSError:
        raise ValueError("دامنه درگاه قابل resolve نیست.")
    if not addresses or any(not ip.is_global for ip in addresses):
        raise ValueError("نشانی درگاه نباید به IP خصوصی، محلی یا رزروشده اشاره کند.")
    return str(url)

def _http_client():
    return httpx.Client(timeout=TIMEOUT,follow_redirects=False)

def create_coino_payment(api_key,amount,currency,order_id,idempotency_key,success_url,cancel_url,notify_url,asset=""):
    payload={"amount":format(Decimal(str(amount)),".2f"),"currency":currency.upper(),
      "order_id":str(order_id),"description":f"AMIN SALES order {order_id}",
      "success_url":success_url,"cancel_url":cancel_url,"notify_url":notify_url,
      "expires_in":60}
    if asset: payload["asset"]=asset
    with _http_client() as client:
        response=client.post(COINO_BASE+"/payments",headers={"Authorization":"Bearer "+api_key,
          "Idempotency-Key":idempotency_key},json=payload)
        response.raise_for_status()
        data=response.json().get("data") or {}
    if not data.get("id") or not str(data.get("checkout_url","")).startswith("https://"):
        raise RuntimeError("پاسخ ایجاد پرداخت Coino Live معتبر نیست.")
    return data

def fetch_coino_payment(api_key,payment_id):
    with _http_client() as client:
        response=client.get(COINO_BASE+"/payments/"+str(payment_id),
          headers={"Authorization":"Bearer "+api_key})
        response.raise_for_status()
        data=response.json().get("data") or {}
    if not data: raise RuntimeError("اطلاعات پرداخت از Coino Live دریافت نشد.")
    return data

def verify_coino_signature(raw_body,header,secret,now=None):
    parts={}
    try:
        for item in str(header).split(","):
            key,value=item.strip().split("=",1); parts[key]=value
        timestamp=int(parts["t"]); supplied=parts["v1"]
    except (ValueError,KeyError,TypeError):
        return False
    current=int(time.time() if now is None else now)
    if abs(current-timestamp)>300: return False
    expected=hmac.new(secret.encode(),str(timestamp).encode()+b"."+raw_body,hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected,supplied)

def create_custom_rest_payment(config,amount,currency,order_id,idempotency_key,callback_url,success_url,cancel_url):
    endpoint=_validate_public_https(config.get("create_url"))
    verify_url=_validate_public_https(config.get("verify_url"))
    headers={"Authorization":"Bearer "+str(config["api_key"]),"Content-Type":"application/json",
      "Idempotency-Key":idempotency_key}
    body={"amount":str(amount),"currency":currency,"order_id":str(order_id),
      "callback_url":callback_url,"notify_url":callback_url,"success_url":success_url,"cancel_url":cancel_url}
    with _http_client() as client:
        response=client.post(endpoint,headers=headers,json=body); response.raise_for_status()
        data=response.json()
    data=data.get("data",data)
    payment_id=str(data.get("id") or data.get("payment_id") or "")
    checkout=str(data.get("checkout_url") or data.get("payment_url") or "")
    if not payment_id or not checkout.startswith("https://"):
        raise RuntimeError("پاسخ درگاه سفارشی باید id و checkout_url معتبر داشته باشد.")
    return {"id":payment_id,"checkout_url":checkout,"verify_url":verify_url}

def verify_custom_rest_payment(config,verify_url,payment_id,order_id,amount,currency):
    endpoint=_validate_public_https(str(verify_url).replace("{payment_id}",str(payment_id)))
    with _http_client() as client:
        response=client.get(endpoint,headers={"Authorization":"Bearer "+str(config["api_key"])})
        response.raise_for_status(); data=response.json()
    data=data.get("data",data)
    paid=str(data.get("status","")).lower() in {"paid","success","succeeded","completed"}
    try:
        amount_matches=Decimal(str(data.get("amount")))==Decimal(str(amount))
    except (InvalidOperation,TypeError):
        amount_matches=False
    return bool(paid and str(data.get("order_id"))==str(order_id)
      and amount_matches and str(data.get("currency","")).upper()==str(currency).upper()),data

def new_hub_token():
    raw=secrets.token_urlsafe(36)
    return raw,hashlib.sha256(raw.encode()).hexdigest()
