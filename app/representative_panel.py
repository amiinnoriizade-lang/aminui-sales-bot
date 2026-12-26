"""Resolve a representative's isolated VPN-UI reseller session.

Passwords are encrypted with the application's existing Fernet key at rest. The
panel itself remains the source of truth for client ownership and live state.
"""
from __future__ import annotations

import sqlite3

from .resellers import ensure_schema
from .security import SecretBox
from .vpnui import VPNUIClient


def linked_vpnui_credentials(database_path: str, representative_id: int, encryption_key: str):
    conn = sqlite3.connect(database_path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT vpnui_username,password_enc FROM representative_vpnui_links "
            "WHERE representative_id=?",
            (int(representative_id),),
        ).fetchone()
        if not row:
            raise ValueError("این نماینده هنوز به حساب نمایندگی VPN-UI متصل نشده است.")
        return str(row["vpnui_username"]), SecretBox(encryption_key).dec(row["password_enc"])
    finally:
        conn.close()


def panel_for_representative(cfg, representative_id: int) -> VPNUIClient:
    username, password = linked_vpnui_credentials(
        cfg.database_path, int(representative_id), cfg.encryption_key
    )
    return VPNUIClient(
        cfg.panel_base_url, username, password, cfg.verify_tls, cfg.dry_run
    )


def normalize_reseller_balance(obj: dict) -> dict:
    """Normalize VPN-UI's authoritative reseller balance (all byte values)."""
    if not isinstance(obj, dict) or obj.get("isReseller") is not True:
        raise ValueError("حساب VPN-UI نماینده فروش فعال نیست.")
    unlimited = obj.get("unlimited") is True
    fields = ("allowanceBytes", "spentBytes", "availableBytes")
    values = {}
    for key in fields:
        value = obj.get(key)
        if isinstance(value, bool):
            raise ValueError("ساختار اعتبار حجمی VPN-UI نامعتبر است.")
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("ساختار اعتبار حجمی VPN-UI نامعتبر است.")
        if number < 0:
            raise ValueError("مقدار اعتبار حجمی VPN-UI منفی است.")
        values[key] = number
    unit = 1024 ** 3
    return {
        "is_reseller": True,
        "unlimited": unlimited,
        "allowance_bytes": values["allowanceBytes"],
        "spent_bytes": values["spentBytes"],
        "available_bytes": values["availableBytes"],
        "allowance_gb": values["allowanceBytes"] / unit,
        "spent_gb": values["spentBytes"] / unit,
        "available_gb": values["availableBytes"] / unit,
    }


async def representative_reseller_balance(cfg, representative_id: int) -> dict:
    """Read the live, shared allocation balance from the representative's VPN-UI login."""
    client = panel_for_representative(cfg, int(representative_id))
    try:
        payload = await client.reseller_balance()
        return normalize_reseller_balance(payload)
    finally:
        await client.close()


async def list_representative_inbounds(cfg, representative_id: int):
    """Return live Inbounds visible to this representative's own VPN-UI reseller login."""
    from .protocols import normalize_protocol
    client = panel_for_representative(cfg, int(representative_id))
    try:
        rows = await client.list_inbounds()
        result = []
        for item in rows or []:
            if not isinstance(item, dict):
                continue
            try:
                inbound_id = int(item.get("id") or 0)
            except (TypeError, ValueError):
                continue
            if inbound_id <= 0:
                continue
            row = dict(item)
            row["id"] = inbound_id
            row["protocol"] = normalize_protocol(row.get("protocol"))
            row["enable"] = row.get("enable") in (True, 1, "1")
            result.append(row)
        return result
    finally:
        await client.close()
