"""Validation helpers for tenant-facing AMIN SALES branding."""
from __future__ import annotations

import base64
import re
from urllib.parse import urlsplit


def validate_brand_name(value: str) -> str:
    name = " ".join((value or "").split())
    if not 2 <= len(name) <= 40:
        raise ValueError("نام برند باید بین ۲ تا ۴۰ نویسه باشد.")
    if any(ord(ch) < 32 for ch in name):
        raise ValueError("نام برند دارای نویسه غیرمجاز است.")
    return name


def validate_brand_tagline(value: str) -> str:
    tagline = (value or "").strip()
    if len(tagline) > 120:
        raise ValueError("شعار برند حداکثر ۱۲۰ نویسه است.")
    return tagline


def validate_hex_color(value: str) -> str:
    color = (value or "").strip().upper()
    if not re.fullmatch(r"#[0-9A-F]{6}", color):
        raise ValueError("رنگ باید با قالب HEX مانند #37E8EF باشد.")
    return color


def validate_public_url(value: str) -> str:
    raw = (value or "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urlsplit(raw)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("دامنه عمومی باید یک آدرس HTTPS معتبر باشد.")
    if parsed.query or parsed.fragment:
        raise ValueError("آدرس دامنه نباید query یا fragment داشته باشد.")
    if any(ch.isspace() for ch in raw) or len(raw) > 240:
        raise ValueError("آدرس دامنه عمومی نامعتبر است.")
    return raw


def encode_brand_logo(data: bytes):
    if not data or len(data) > 250 * 1024:
        raise ValueError("لوگو باید حداکثر ۲۵۰ کیلوبایت باشد.")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        raise ValueError("فرمت لوگو فقط PNG، JPEG یا WebP است.")
    return mime, base64.b64encode(data).decode("ascii")
