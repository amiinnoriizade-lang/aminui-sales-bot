"""Representative-owned cryptocurrency payment methods and fail-closed chain checks.

Supported networks are deliberately explicit: Bitcoin mainnet via mempool.space,
and USDT on TRON mainnet via TronGrid. Unsupported networks are never marked paid.
"""
from __future__ import annotations

import os
import re
import hashlib
from decimal import Decimal, InvalidOperation, ROUND_UP

import httpx

TIMEOUT = httpx.Timeout(15.0, connect=5.0)
BTC_TXID = re.compile(r"^[0-9a-fA-F]{64}$")
TRON_TXID = re.compile(r"^[0-9a-fA-F]{64}$")
USDT_TRC20_CONTRACT = "TXLAQ63Xg1NAzckPwKHvzw7CSEmLMEqcdj"
_BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _tron_address_hex(value):
    value = str(value or "").strip()
    if re.fullmatch(r"41[0-9a-fA-F]{40}", value):
        return value.lower()
    if not value.startswith("T") or len(value) != 34:
        return ""
    number = 0
    try:
        for char in value:
            number = number * 58 + _BASE58.index(char)
        raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
        raw = (b"\x00" * (len(value) - len(value.lstrip("1")))) + raw
        if len(raw) != 25 or raw[0] != 0x41:
            return ""
        checksum = hashlib.sha256(hashlib.sha256(raw[:-4]).digest()).digest()[:4]
        if checksum != raw[-4:]:
            return ""
        return raw[:-4].hex()
    except (ValueError, OverflowError):
        return ""


def ensure_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS representative_crypto_methods(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        representative_id INTEGER NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        asset TEXT NOT NULL,
        network TEXT NOT NULL,
        wallet_address TEXT NOT NULL,
        token_contract TEXT NOT NULL DEFAULT '',
        toman_per_coin TEXT NOT NULL,
        decimals INTEGER NOT NULL,
        confirmations INTEGER NOT NULL DEFAULT 1,
        active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("DROP INDEX IF EXISTS idx_rep_crypto_one_active")
    conn.execute("""CREATE TABLE IF NOT EXISTS representative_crypto_payments(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL UNIQUE,
        representative_id INTEGER NOT NULL,
        method_id INTEGER NOT NULL,
        txid TEXT NOT NULL UNIQUE,
        expected_amount TEXT NOT NULL,
        verified_amount TEXT NOT NULL DEFAULT '',
        confirmations INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'submitted'
          CHECK(status IN ('submitted','verified','paid','rejected')),
        reviewed_by TEXT NOT NULL DEFAULT '',
        reviewed_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_rep_crypto_payments_rep
        ON representative_crypto_payments(representative_id,status,id DESC)""")


def save_method(conn, representative_id, label, asset, network, address,
                rate_toman, decimals, confirmations, token_contract=""):
    asset = str(asset or "").strip().upper()
    network = str(network or "").strip().upper()
    address = str(address or "").strip()
    label = " ".join(str(label or "").split())[:60] or asset
    try:
        rate = Decimal(str(rate_toman))
        decimals = int(decimals)
        confirmations = int(confirmations)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("نرخ، اعشار یا تعداد تأیید شبکه نامعتبر است.")
    if rate <= 0 or rate > Decimal("1e18"):
        raise ValueError("نرخ تبدیل باید مثبت باشد.")
    if not 0 <= decimals <= 18 or not 1 <= confirmations <= 10000:
        raise ValueError("تعداد اعشار یا تأیید شبکه خارج از محدوده است.")
    token_contract = str(token_contract or "").strip()
    if asset == "BTC" and network in {"BTC", "BITCOIN"}:
        if decimals != 8 or token_contract:
            raise ValueError("تنظیمات Bitcoin باید ۸ رقم اعشار و بدون قرارداد توکن باشد.")
        network = "BITCOIN"
    elif asset == "USDT" and network in {"TRC20", "TRON"}:
        if decimals != 6:
            raise ValueError("USDT روی TRC20 باید ۶ رقم اعشار داشته باشد.")
        if token_contract and token_contract != USDT_TRC20_CONTRACT:
            raise ValueError("قرارداد توکن USDT روی شبکه TRON معتبر نیست.")
        token_contract = USDT_TRC20_CONTRACT
        network = "TRC20"
        if not _tron_address_hex(address):
            raise ValueError("آدرس کیف پول TRON معتبر نیست یا checksum آن صحیح نیست.")
    else:
        raise ValueError("فعلاً فقط Bitcoin و USDT روی شبکه TRC20 با بررسی زنجیره پشتیبانی می‌شوند.")
    if not address or len(address) > 200 or any(ch.isspace() for ch in address):
        raise ValueError("آدرس کیف پول نامعتبر است.")
    if asset == "BTC" and not (
        re.fullmatch(r"[13][a-km-zA-HJ-NP-Z1-9]{25,34}", address)
        or re.fullmatch(r"bc1[ac-hj-np-z02-9]{11,71}", address)
    ):
        raise ValueError("آدرس Bitcoin mainnet معتبر به نظر نمی‌رسد.")
    cur = conn.execute(
        """INSERT INTO representative_crypto_methods
        (representative_id,label,asset,network,wallet_address,token_contract,
         toman_per_coin,decimals,confirmations,active)
        VALUES(?,?,?,?,?,?,?,?,?,1)""",
        (int(representative_id), label, asset, network, address, token_contract,
         str(rate), decimals, confirmations)
    )
    return int(cur.lastrowid)


def list_methods(conn, representative_id, active_only=False):
    sql = "SELECT * FROM representative_crypto_methods WHERE representative_id=?"
    if active_only:
        sql += " AND active=1"
    sql += " ORDER BY id DESC"
    return [dict(row) for row in conn.execute(sql, (int(representative_id),)).fetchall()]


def quote_crypto(amount_toman, rate_toman_per_coin, decimals):
    try:
        amount = Decimal(int(amount_toman)) / Decimal(str(rate_toman_per_coin))
    except (InvalidOperation, TypeError, ValueError, ZeroDivisionError):
        raise ValueError("مبلغ یا نرخ تبدیل نامعتبر است.")
    quantum = Decimal(1).scaleb(-int(decimals))
    return format(amount.quantize(quantum, rounding=ROUND_UP), "f")


def _client():
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False)


def verify_bitcoin(txid, address, expected_amount, required_confirmations=1):
    txid = str(txid or "").strip().lower()
    if not BTC_TXID.fullmatch(txid):
        raise ValueError("شناسه تراکنش Bitcoin باید ۶۴ کاراکتر hex باشد.")
    with _client() as client:
        tx_response = client.get("https://mempool.space/api/tx/" + txid)
        tx_response.raise_for_status()
        tx = tx_response.json()
        tip_response = client.get("https://mempool.space/api/blocks/tip/height")
        tip_response.raise_for_status()
        tip = int(tip_response.text.strip())
    status = tx.get("status") or {}
    if not status.get("confirmed") or status.get("block_height") is None:
        return {"valid": False, "confirmations": 0, "amount": "0", "reason": "unconfirmed"}
    confirmations = max(0, tip - int(status["block_height"]) + 1)
    satoshis = sum(int(out.get("value") or 0) for out in tx.get("vout", [])
                   if out.get("scriptpubkey_address") == address)
    amount = Decimal(satoshis) / Decimal(100000000)
    if amount < Decimal(str(expected_amount)):
        return {"valid": False, "confirmations": confirmations,
                "amount": format(amount, "f"), "reason": "amount_mismatch"}
    if confirmations < int(required_confirmations):
        return {"valid": False, "confirmations": confirmations,
                "amount": format(amount, "f"), "reason": "confirmations"}
    return {"valid": True, "confirmations": confirmations,
            "amount": format(amount, "f"), "reason": "verified"}


def verify_usdt_trc20(txid, address, expected_amount, required_confirmations=20,
                      token_contract=USDT_TRC20_CONTRACT):
    txid = str(txid or "").strip().lower()
    if not TRON_TXID.fullmatch(txid):
        raise ValueError("شناسه تراکنش TRON باید ۶۴ کاراکتر hex باشد.")
    headers = {}
    api_key = os.getenv("TRONGRID_API_KEY", "").strip()
    if api_key:
        headers["TRON-PRO-API-KEY"] = api_key
    base = "https://api.trongrid.io"
    with _client() as client:
        events_response = client.get(
            base + "/v1/transactions/" + txid + "/events",
            params={"only_confirmed": "true"}, headers=headers
        )
        events_response.raise_for_status()
        events = events_response.json().get("data") or []
        info_response = client.post(base + "/walletsolidity/gettransactioninfobyid",
                                    json={"value": txid}, headers=headers)
        info_response.raise_for_status()
        info = info_response.json()
        tip_response = client.get(base + "/walletsolidity/getnowblock", headers=headers)
        tip_response.raise_for_status()
        tip = int(tip_response.json()["block_header"]["raw_data"]["number"])
    if not info or str((info.get("receipt") or {}).get("result", "")).upper() != "SUCCESS":
        return {"valid": False, "confirmations": 0, "amount": "0", "reason": "not_successful"}
    block = int(info.get("blockNumber") or 0)
    confirmations = max(0, tip - block + 1)
    received = Decimal(0)
    for event in events:
        result = event.get("result") or {}
        if (event.get("event_name") == "Transfer"
                and _tron_address_hex(event.get("contract_address")) == _tron_address_hex(token_contract)
                and _tron_address_hex(result.get("to")) == _tron_address_hex(address)):
            try:
                received += Decimal(str(result.get("value", "0"))) / Decimal(10 ** 6)
            except InvalidOperation:
                continue
    if received < Decimal(str(expected_amount)):
        return {"valid": False, "confirmations": confirmations,
                "amount": format(received, "f"), "reason": "amount_mismatch"}
    if confirmations < int(required_confirmations):
        return {"valid": False, "confirmations": confirmations,
                "amount": format(received, "f"), "reason": "confirmations"}
    return {"valid": True, "confirmations": confirmations,
            "amount": format(received, "f"), "reason": "verified"}


def verify_method_transaction(method, txid, expected_amount):
    if method["asset"] == "BTC" and method["network"] == "BITCOIN":
        return verify_bitcoin(txid, method["wallet_address"], expected_amount,
                              method["confirmations"])
    if method["asset"] == "USDT" and method["network"] == "TRC20":
        return verify_usdt_trc20(txid, method["wallet_address"], expected_amount,
                                 method["confirmations"], method["token_contract"])
    raise ValueError("روش پرداخت این شبکه پشتیبانی نمی‌شود.")
