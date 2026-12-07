"""White-label brand settings for AMIN SALES."""
import os
import re
import uuid
from contextlib import closing
from html import escape

from flask import abort, flash, redirect, request

from .web import app, auth, check, db, page, token


BRAND_KEYS = (
    "brand_name", "brand_tagline", "brand_logo_url", "brand_primary_color",
    "brand_accent_color", "brand_footer", "brand_support_contact",
    "brand_receipt_footer",
)
DEFAULTS = {
    "brand_name": "AMIN SALES",
    "brand_tagline": "مدیریت یکپارچه فروش ربات تلگرام و وب‌پنل",
    "brand_logo_url": "",
    "brand_primary_color": "#00d9ff",
    "brand_accent_color": "#8b5cf6",
    "brand_footer": "",
    "brand_support_contact": "",
    "brand_receipt_footer": "",
}


def _get_brand_values(conn):
    values = dict(DEFAULTS)
    rows = conn.execute(
        "SELECT key,value FROM settings WHERE key LIKE 'brand_%'"
    ).fetchall()
    values.update({str(row["key"]): str(row["value"]) for row in rows})
    return values


def _remove_old_uploaded_logo(value):
    if not value or not value.startswith("/static/uploads/"):
        return
    filename = os.path.basename(value)
    target_dir = os.path.realpath(os.path.join(app.static_folder, "uploads"))
    target = os.path.realpath(os.path.join(target_dir, filename))
    if os.path.dirname(target) == target_dir and os.path.isfile(target):
        try:
            os.remove(target)
        except OSError:
            app.logger.exception("could not remove old brand logo")


@app.get("/branding")
@auth
def branding_settings():
    with closing(db()) as conn:
        values = _get_brand_values(conn)
    public_url = os.getenv("WEB_PUBLIC_URL", "").strip()
    body = (
        '<section class="glass panel"><h3>هویت بصری و برند</h3>'
        '<form method="post" action="/branding" enctype="multipart/form-data" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>نام برند</label><input class="field" name="brand_name" maxlength="50" value="{escape(values["brand_name"],quote=True)}" required></div>'
        f'<div><label>شعار کوتاه</label><input class="field" name="brand_tagline" maxlength="120" value="{escape(values["brand_tagline"],quote=True)}"></div>'
        f'<div><label>رنگ اصلی</label><input class="field" type="color" name="brand_primary_color" value="{escape(values["brand_primary_color"],quote=True)}"></div>'
        f'<div><label>رنگ مکمل</label><input class="field" type="color" name="brand_accent_color" value="{escape(values["brand_accent_color"],quote=True)}"></div>'
        f'<div class="wide"><label>آدرس HTTPS لوگو (اختیاری)</label><input class="field" name="logo_url" maxlength="500" value="{escape(values["brand_logo_url"],quote=True)}" placeholder="https://example.com/logo.png"></div>'
        '<div class="wide"><label>یا بارگذاری لوگو (PNG، JPG یا WebP؛ حداکثر ۲ مگابایت)</label><input class="field" type="file" name="logo_file" accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"></div>'
        '<div><label><input type="checkbox" name="clear_logo" value="1"> حذف لوگوی فعلی</label></div>'
        f'<div><label>راه ارتباطی پشتیبانی</label><input class="field" name="brand_support_contact" maxlength="100" value="{escape(values["brand_support_contact"],quote=True)}"></div>'
        f'<div class="wide"><label>پاورقی پنل</label><input class="field" name="brand_footer" maxlength="200" value="{escape(values["brand_footer"],quote=True)}"></div>'
        f'<div class="wide"><label>پاورقی پیام پرداخت/رسید تلگرام</label><textarea class="field" name="brand_receipt_footer" rows="3" maxlength="300">{escape(values["brand_receipt_footer"])}</textarea></div>'
        '<div><button class="btn">ذخیره هویت برند</button></div></form></section>'
        '<section class="glass panel"><h3>دامنه پنل مشتری</h3>'
        f'<p>آدرس عمومی فعلی: <code>{escape(public_url or "تنظیم نشده")}</code></p>'
        '<p class="muted">برای دامنه اختصاصی، رکورد DNS را به سرور هدایت کنید، Nginx و گواهی HTTPS را تنظیم کنید و مقدار WEB_PUBLIC_URL را در فایل .env به‌روز کنید. این صفحه DNS یا گواهی را خودکار تغییر نمی‌دهد.</p>'
        '</section>'
    )
    return page("شخصی‌سازی برند", body)


@app.post("/branding")
@auth
def branding_settings_save():
    check()
    name = request.form.get("brand_name", "").strip()
    tagline = request.form.get("brand_tagline", "").strip()
    primary = request.form.get("brand_primary_color", "").strip()
    accent = request.form.get("brand_accent_color", "").strip()
    support = request.form.get("brand_support_contact", "").strip()
    footer = request.form.get("brand_footer", "").strip()
    receipt_footer = request.form.get("brand_receipt_footer", "").strip()
    logo_url = request.form.get("logo_url", "").strip()
    if not 2 <= len(name) <= 50 or len(tagline) > 120:
        flash("نام برند یا شعار کوتاه نامعتبر است.")
        return redirect("/branding")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", primary) or not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        flash("رنگ‌ها باید در قالب HEX شش‌رقمی باشند.")
        return redirect("/branding")
    if len(support) > 100 or len(footer) > 200 or len(receipt_footer) > 300:
        flash("یکی از متن‌های برند بیش از حد مجاز طولانی است.")
        return redirect("/branding")
    if logo_url and not (logo_url.startswith("https://") or logo_url.startswith("/static/uploads/")):
        flash("آدرس لوگو باید HTTPS یا مسیر بارگذاری‌شده داخلی باشد.")
        return redirect("/branding")
    with closing(db()) as conn:
        old_values = _get_brand_values(conn)
    old_logo = old_values.get("brand_logo_url", "")
    upload = request.files.get("logo_file")
    uploaded_url = None
    if upload and upload.filename:
        if request.content_length and request.content_length > 2_500_000:
            flash("حجم درخواست بارگذاری بیش از حد مجاز است.")
            return redirect("/branding")
        data = upload.stream.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            flash("حجم لوگو نباید بیشتر از ۲ مگابایت باشد.")
            return redirect("/branding")
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            extension = "png"
        elif data.startswith(b"\xff\xd8\xff"):
            extension = "jpg"
        elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            extension = "webp"
        else:
            flash("محتوای فایل لوگو معتبر نیست؛ فقط PNG، JPG و WebP پذیرفته می‌شود.")
            return redirect("/branding")
        upload_dir = os.path.join(app.static_folder, "uploads")
        os.makedirs(upload_dir, exist_ok=True)
        filename = "brand-" + uuid.uuid4().hex + "." + extension
        destination = os.path.join(upload_dir, filename)
        with open(destination, "wb") as target:
            target.write(data)
        uploaded_url = "/static/uploads/" + filename
    if request.form.get("clear_logo") == "1":
        logo_url = ""
    elif uploaded_url:
        logo_url = uploaded_url
    elif not logo_url:
        logo_url = old_logo
    values = {
        "brand_name": name,
        "brand_tagline": tagline,
        "brand_logo_url": logo_url,
        "brand_primary_color": primary.lower(),
        "brand_accent_color": accent.lower(),
        "brand_footer": footer,
        "brand_support_contact": support,
        "brand_receipt_footer": receipt_footer,
    }
    with closing(db()) as conn:
        for key, value in values.items():
            conn.execute("""
                INSERT INTO settings(key,value) VALUES(?,?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """, (key, value))
        conn.commit()
    if old_logo and old_logo != logo_url:
        _remove_old_uploaded_logo(old_logo)
    flash("هویت برند ذخیره شد.")
    return redirect("/branding")
