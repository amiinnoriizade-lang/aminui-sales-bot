"""Web settings for the AMIN SALES brand identity."""
from contextlib import closing
from html import escape

from flask import flash, redirect, request

from .web import app, auth, check, db, page, token
from .branding import (
    validate_brand_name, validate_brand_tagline, validate_hex_color,
    validate_public_url, encode_brand_logo,
)


def _settings():
    with closing(db()) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        rows = conn.execute(
            "SELECT key,value FROM settings WHERE key LIKE 'brand_%'"
        ).fetchall()
        return {row["key"]: row["value"] for row in rows}


def _save(values):
    with closing(db()) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        for key, value in values.items():
            conn.execute(
                """INSERT INTO settings(key,value) VALUES(?,?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (key, value),
            )
        conn.commit()


@app.get("/branding")
@auth
def branding_page():
    values = _settings()
    logo = values.get("brand_logo_data", "")
    mime = values.get("brand_logo_mime", "image/png")
    preview = (
        f'<img src="data:{escape(mime)};base64,{escape(logo)}" '
        'style="max-width:160px;max-height:100px;object-fit:contain;background:#fff;padding:8px;border-radius:12px">'
        if logo else '<div class="empty">لوگویی ثبت نشده است.</div>'
    )
    body = (
        '<section class="glass panel"><h3>هویت بصری فروشگاه</h3>'
        '<p class="muted">نام و رنگ‌ها در وب‌پنل و عنوان‌های نمایشی استفاده می‌شوند. '
        'لوگو فقط به‌صورت PNG، JPEG یا WebP و حداکثر ۲۵۰ کیلوبایت پذیرفته می‌شود.</p>'
        f'<div style="margin:15px 0">{preview}</div>'
        '<form method="post" action="/branding" enctype="multipart/form-data" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>نام برند</label><input class="field" name="brand_name" maxlength="40" value="{escape(values.get("brand_name","AMIN SALES"),quote=True)}" required></div>'
        f'<div><label>شعار کوتاه</label><input class="field" name="brand_tagline" maxlength="120" value="{escape(values.get("brand_tagline","مدیریت یکپارچه فروش ربات تلگرام و وب‌پنل"),quote=True)}"></div>'
        f'<div><label>رنگ اصلی HEX</label><input class="field" name="brand_primary" pattern="#[0-9A-Fa-f]{{6}}" value="{escape(values.get("brand_primary","#37E8EF"),quote=True)}" required></div>'
        f'<div><label>رنگ دوم HEX</label><input class="field" name="brand_secondary" pattern="#[0-9A-Fa-f]{{6}}" value="{escape(values.get("brand_secondary","#A879FF"),quote=True)}" required></div>'
        f'<div class="wide"><label>دامنه عمومی مشتریان (HTTPS)</label><input class="field" style="max-width:none;width:100%" name="brand_public_url" placeholder="https://sales.example.com" value="{escape(values.get("brand_public_url",""),quote=True)}">'
        '<small class="muted">این آدرس برای لینک پنل مشتری در ربات استفاده می‌شود؛ DNS، گواهی TLS و Reverse Proxy باید جداگانه روی سرور تنظیم شده باشند.</small></div>'
        '<div class="wide"><label>لوگوی فروشگاه</label><input class="field" type="file" name="brand_logo" accept="image/png,image/jpeg,image/webp"></div>'
        '<div><label><input type="checkbox" name="clear_logo" value="1"> حذف لوگوی فعلی</label></div>'
        '<div><button class="btn">ذخیره هویت برند</button></div></form></section>'
    )
    return page("شخصی‌سازی برند", body)


@app.post("/branding")
@auth
def branding_save():
    check()
    try:
        values = {
            "brand_name": validate_brand_name(request.form.get("brand_name", "")),
            "brand_tagline": validate_brand_tagline(request.form.get("brand_tagline", "")),
            "brand_primary": validate_hex_color(request.form.get("brand_primary", "")),
            "brand_secondary": validate_hex_color(request.form.get("brand_secondary", "")),
            "brand_public_url": validate_public_url(request.form.get("brand_public_url", "")),
        }
        upload = request.files.get("brand_logo")
        if upload and upload.filename:
            mime, encoded = encode_brand_logo(upload.read(250 * 1024 + 1))
            values["brand_logo_mime"] = mime
            values["brand_logo_data"] = encoded
        elif request.form.get("clear_logo") == "1":
            values["brand_logo_mime"] = ""
            values["brand_logo_data"] = ""
        _save(values)
        flash("هویت برند ذخیره شد.")
    except ValueError as exc:
        flash(str(exc))
    except Exception:
        app.logger.exception("brand settings save failed")
        flash("ذخیره هویت برند ناموفق بود.")
    return redirect("/branding")
