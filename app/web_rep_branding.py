"""Representative-specific white-label brand names for admin and reseller accounts."""
from contextlib import closing
from html import escape

from flask import abort, flash, redirect, request, session

from .web import app, auth, check, db, page, token
from .web_representatives import rep_auth, _rep_id
from .branding import validate_brand_name


def _save_brand(rep_id, raw):
    name = validate_brand_name(raw)
    with closing(db()) as conn:
        cur = conn.execute(
            "UPDATE representatives SET brand_name=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (name, int(rep_id)),
        )
        if cur.rowcount != 1:
            abort(404)
        conn.commit()
    return name


@app.get("/representatives/<int:rep_id>/branding")
@auth
def representative_branding_admin(rep_id):
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT id,display_name,brand_name FROM representatives WHERE id=?",
            (rep_id,),
        ).fetchone()
    if not row:
        abort(404)
    current = row["brand_name"] or row["display_name"]
    body = (
        '<section class="glass panel"><h3>برند اختصاصی نماینده</h3>'
        f'<p class="muted">نماینده: {escape(row["display_name"])}. این نام در پیام‌ها و فروشگاه مشتریانی که از لینک این نماینده وارد می‌شوند استفاده می‌شود؛ برند مدیر اصلی تغییر نمی‌کند.</p>'
        '<form method="post" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>نام برند نماینده</label><input class="field" name="brand_name" maxlength="40" value="{escape(current, quote=True)}" required></div>'
        '<div><button class="btn">ذخیره برند نماینده</button></div></form></section>'
    )
    return page("برند نماینده · " + escape(row["display_name"]), body)


@app.post("/representatives/<int:rep_id>/branding")
@auth
def representative_branding_admin_save(rep_id):
    check()
    try:
        _save_brand(rep_id, request.form.get("brand_name", ""))
        flash("برند اختصاصی نماینده ذخیره شد.")
    except ValueError as exc:
        flash(str(exc))
    return redirect(f"/representatives/{rep_id}/branding")


@app.get("/rep/branding")
@rep_auth
def representative_branding_self():
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT display_name,brand_name FROM representatives WHERE id=?",
            (_rep_id(),),
        ).fetchone()
    if not row:
        abort(403)
    current = row["brand_name"] or row["display_name"]
    body = (
        '<section class="glass panel"><h3>برند فروشگاه من</h3>'
        '<p class="muted">مشتریانی که از لینک اختصاصی شما وارد فروشگاه می‌شوند، نام برند شما را می‌بینند. برند مدیر اصلی و سایر نمایندگان مستقل می‌ماند.</p>'
        '<form method="post" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>نام برند من</label><input class="field" name="brand_name" maxlength="40" value="{escape(current, quote=True)}" required></div>'
        '<div><button class="btn">ذخیره برند من</button></div></form></section>'
    )
    return _rep_page_brand("برند فروشگاه من", body)


@app.post("/rep/branding")
@rep_auth
def representative_branding_self_save():
    check()
    try:
        _save_brand(_rep_id(), request.form.get("brand_name", ""))
        flash("نام برند فروشگاه شما ذخیره شد.")
    except ValueError as exc:
        flash(str(exc))
    return redirect("/rep/branding")


def _rep_page_brand(title, body):
    from .web_representatives import _rep_page
    return _rep_page(title, body)
