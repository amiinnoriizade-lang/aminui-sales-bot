"""Resolve the Telegram bot's public username from its own Bot API identity."""
from __future__ import annotations

import os
import re

import httpx

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{5,32}$")


def resolve_bot_username(configured: str | None = None, bot_token: str | None = None) -> str:
    """Return the username reported by getMe; use configured value only on API failure.

    The token is the source of truth, so stale TELEGRAM_BOT_USERNAME values are
    corrected automatically whenever Telegram is reachable.
    """
    configured = (configured if configured is not None else os.getenv("TELEGRAM_BOT_USERNAME", ""))
    configured = str(configured or "").strip().lstrip("@")
    token = (bot_token if bot_token is not None else os.getenv("BOT_TOKEN", "")).strip()

    if token:
        try:
            response = httpx.get(
                f"https://api.telegram.org/bot{token}/getMe",
                timeout=8.0,
                follow_redirects=False,
            )
            response.raise_for_status()
            payload = response.json()
            username = str(payload.get("result", {}).get("username", "")).strip().lstrip("@")
            if payload.get("ok") is True and _USERNAME_RE.fullmatch(username):
                return username
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            pass

    return configured if _USERNAME_RE.fullmatch(configured) else ""
