"""Representative administration and tenant-scoped web views."""
import calendar
import asyncio
import json
import secrets
from datetime import datetime, timezone
from contextlib import closing
from functools import wraps
from html import escape

from flask import abort, flash, redirect, request, session, jsonify

from .web import app, auth, check, db, dbpath, page, token, _revoke_current_security_session, run_receipt_download, fetch_live_inbounds, ensure_plan_catalog_schema, manager_plan_catalog_filter
from .web_ops import run_approve_order, run_reject_order
from .representative_finance import (
    ensure_finance_schema, wallet_balance, available_balance, adjust_wallet,
    request_settlement, process_settlement,
)

from .representative_crypto import ensure_schema as ensure_rep_crypto_schema, save_method as save_rep_crypto_method, list_methods as list_rep_crypto_methods

from .resellers import (
    authenticate_representative, create_representative, ensure_schema,
    hash_password, verify_password,
)
from .telegram_representatives import (review_representative_application, link_representative_telegram, issue_representative_telegram_token, unlink_representative_telegram)
from .config import load_config
from .protocols import SUPPORTED_PROTOCOLS, normalize_protocol
from .order_labels import protocol_display_label, order_display_label
from .representative_panel import list_representative_inbounds, representative_reseller_balance
from .security import SecretBox
from .representative_bots import save_bot as save_representative_bot, remove_bot as remove_representative_bot, ensure_schema as ensure_representative_bot_schema, referral_link as representative_referral_link, referral_bot_username
from .vpnui import VPNUIClient
from .representative_quota import options as rep_quota_options, create_order as create_rep_quota_order, pending_orders as rep_quota_pending, approve_order as approve_rep_quota_order, reject_order as reject_rep_quota_order


def rep_auth(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("representative_ok") or session.get("role") != "representative":
            return redirect("/login")
        with closing(db()) as conn:
            ensure_schema(conn)
            row = conn.execute(
                "SELECT active FROM representatives WHERE id=?",
                (session.get("representative_id"),),
            ).fetchone()
            contract_count = conn.execute(
                "SELECT COUNT(*) FROM representative_contracts WHERE representative_id=?",
                (session.get("representative_id"),),
            ).fetchone()[0]
            valid_contract = True
            if contract_count:
                conn.execute("""UPDATE representative_contracts SET status='expired',updated_at=CURRENT_TIMESTAMP
                    WHERE representative_id=? AND status='active' AND julianday(expires_at)<=julianday('now')""",
                    (session.get("representative_id"),))
                valid_contract = bool(conn.execute("""SELECT 1 FROM representative_contracts
                    WHERE representative_id=? AND status='active' AND julianday(expires_at)>julianday('now') LIMIT 1""",
                    (session.get("representative_id"),)).fetchone())
                conn.commit()
        if not row or not row["active"] or not valid_contract:
            _revoke_current_security_session("representative disabled")
            session.clear()
            return redirect("/login")
        return fn(*args, **kwargs)
    return wrapped


def _rep_id():
    return int(session["representative_id"])

def _can(permission):
    import json
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT permissions_json FROM representatives WHERE id=?", (_rep_id(),)
        ).fetchone()
    if not row:
        return False
    try:
        values = json.loads(row["permissions_json"] or "{}")
    except (TypeError, ValueError):
        return False
    return values.get(permission, True) is True



def _rep_page(title, body):
    # Reuse the manager's fixed right-hand sidebar layout, but expose only
    # representative routes and never manager-only navigation.
    from .web import _brand_settings
    brand = _brand_settings()
    brand_name = escape(brand["name"])
    logo = (
        f'<img src="data:{brand["mime"]};base64,{brand["logo"]}" alt="logo" '
        'style="width:42px;height:42px;object-fit:contain;background:#fff;border-radius:12px;padding:4px">'
        if brand["logo"] else '<span class="logo-mark">◈</span>'
    )
    nav = (
        f'<aside class="side"><div class="logo">{logo}<span>{brand_name}</span></div><nav>'
        '<a href="/rep">◈ داشبورد</a>'
        '<a href="/rep/orders">▤ سفارش‌های من</a>'
        '<a href="/rep/customers">♙ مشتریان من</a>'
        '<a href="/rep/accounts">⌁ اشتراک‌های من</a>'
        '<a href="/rep/traffic-topups">➕ قیمت افزایش حجم</a>'
        '<a href="/rep/quota">💳 خرید اعتبار VPN-UI</a>'
        '<a href="/rep/plans">▦ پلن‌های من</a>'
        '<a href="/rep/payments">💳 روش پرداخت</a>'
        '<a href="/rep/finance">💰 کیف پول و تسویه</a>'
        '<a href="/rep/performance">📊 عملکرد فروش</a>'
        '<a href="/rep/branding">🎨 برند من</a>'
        '<a href="/rep/telegram-bot">🤖 ربات اختصاصی تلگرام</a>'
        '<a href="/rep/password">🔐 تغییر رمز</a>'
        '<a href="/logout">↪ خروج</a></nav></aside>'
    )
    return page(title, body, nav=nav)


@app.get("/representative-contract-plans")
@auth
def representative_contract_plans_admin():
    with closing(db()) as conn:
        ensure_schema(conn)
        plans = conn.execute("SELECT * FROM representative_contract_plans ORDER BY id DESC").fetchall()
        reps = conn.execute("SELECT id,display_name FROM representatives ORDER BY display_name").fetchall()
        contracts = conn.execute("""SELECT c.*,r.display_name,p.name AS plan_name,p.plan_type
          FROM representative_contracts c JOIN representatives r ON r.id=c.representative_id
          JOIN representative_contract_plans p ON p.id=c.plan_id ORDER BY c.id DESC LIMIT 200""").fetchall()
    rep_options = "".join(f'<option value="{r["id"]}">{escape(r["display_name"])}</option>' for r in reps)
    plan_options = "".join(f'<option value="{p["id"]}">{escape(p["name"])} · {"ماهانه نامحدود" if p["plan_type"]=="monthly" else "تعداد اکانت"}</option>' for p in plans if p["enabled"])
    body = (
        '<section class="glass panel"><h3>ساخت پلن نمایندگی</h3>'
        '<form method="post" action="/representative-contract-plans/create" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>نام پلن</label><input class="field" name="name" maxlength="80" required></div>'
        '<div><label>توضیحات</label><input class="field" name="description" maxlength="500"></div>'
        '<div><label>نوع پلن</label><select class="field" name="plan_type"><option value="monthly">ماهانه نامحدود</option><option value="per_account">بر اساس تعداد اکانت</option></select></div>'
        '<div><label>مدت اعتبار (ماه)</label><input class="field" type="number" name="duration_months" min="1" max="120" value="1" required></div>'
        '<div><label>قیمت کل پنل ماهانه نامحدود (تومان)</label><input class="field" type="number" name="price" min="0" value="0"></div>'
        '<div><label>قیمت هر اکانت (تومان)</label><input class="field" type="number" name="price_per_account" min="0" value="0"></div>'
        '<div><label>حداقل تعداد اکانت</label><input class="field" type="number" name="min_accounts" min="1" value="5"></div>'
        '<div><label>حداکثر تعداد اکانت</label><input class="field" type="number" name="max_accounts" min="1" value="1000"></div>'
        '<div><button class="btn">ثبت پلن</button></div></form></section>'
        '<section class="glass panel"><h3>پلن‌های تعریف‌شده</h3><table><tr><th>نام</th><th>نوع</th><th>مدت</th><th>قیمت</th><th>محدوده اکانت</th><th>وضعیت</th><th>عملیات</th></tr>'
    )
    for p in plans:
        amount = f'{int(p["price"]):,} تومان' if p["plan_type"] == "monthly" else f'{int(p["price_per_account"]):,} تومان / اکانت'
        bounds = "—" if p["plan_type"] == "monthly" else f'{p["min_accounts"]} تا {p["max_accounts"]}'
        body += (f'<tr><td>{escape(p["name"])}</td><td>{"اشتراکی" if p["plan_type"]=="monthly" else "تعداد اکانت"}</td>'
          f'<td>{p["duration_months"]} ماه</td><td>{amount}</td><td>{bounds}</td><td>{"فعال" if p["enabled"] else "غیرفعال"}</td><td>'
          f'<a class="pill" href="/representative-contract-plans/{p["id"]}/edit">ویرایش</a> '
          f'<form method="post" action="/representative-contract-plans/{p["id"]}/toggle"><input type="hidden" name="_csrf" value="{token()}">'
          f'<button class="btn">{"غیرفعال" if p["enabled"] else "فعال‌سازی"}</button></form></td></tr>')
    body += '</table></section>'
    body += ('<section class="glass panel"><h3>اختصاص پلن به نماینده</h3>'
      '<p>اختصاص و تمدید فعلاً دستی توسط مدیر انجام می‌شود؛ پرداخت خودکار پلن نمایندگی هنوز وصل نشده است.</p>'
      '<form method="post" action="/representative-contracts/assign" class="form-grid">'
      f'<input type="hidden" name="_csrf" value="{token()}">'
      f'<div><label>نماینده</label><select class="field" name="representative_id" required>{rep_options}</select></div>'
      f'<div><label>پلن</label><select class="field" name="plan_id" required>{plan_options}</select></div>'
      '<div><label>تعداد اکانت (برای پلن تعداد اکانت)</label><input class="field" type="number" name="quantity" min="1" value="1"></div>'
      '<div><label>یادداشت</label><input class="field" name="note" maxlength="500"></div>'
      '<div><button class="btn">اختصاص / تمدید پلن</button></div></form></section>'
      '<section class="glass panel"><h3>قراردادهای نمایندگی</h3><table><tr><th>نماینده</th><th>پلن</th><th>تعداد</th><th>مبلغ</th><th>انقضا</th><th>وضعیت</th><th>یادداشت</th></tr>')
    for x in contracts:
        body += (f'<tr><td>{escape(x["display_name"])}</td><td>{escape(x["plan_name"])}</td><td>{x["quantity"]}</td><td>{int(x["amount"]):,}</td><td>{escape(x["expires_at"])}</td><td>{escape(x["status"])}</td><td>{escape(x["note"])}'
          f'<form method="post" action="/representative-contracts/{x["id"]}/status" style="display:inline">'
          f'<input type="hidden" name="_csrf" value="{token()}">'
          f'<select class="field" name="status"><option value="active">فعال</option><option value="suspended">تعلیق</option><option value="cancelled">لغو</option></select>'
          '<button class="btn">ثبت وضعیت</button></form></td></tr>')
    return page("پلن‌ها و قراردادهای نمایندگی", body + "</table></section>")


@app.post("/representative-contract-plans/create")
@auth
def representative_contract_plan_create():
    check()
    name = " ".join(request.form.get("name", "").split())
    description = request.form.get("description", "").strip()
    plan_type = request.form.get("plan_type", "monthly")
    try:
        duration = int(request.form.get("duration_months", "1"))
        price = int(request.form.get("price", "0"))
        rate = int(request.form.get("price_per_account", "0"))
        minimum = int(request.form.get("min_accounts", "1"))
        maximum = int(request.form.get("max_accounts", "1"))
        if not 2 <= len(name) <= 80 or len(description) > 500:
            raise ValueError("نام یا توضیحات پلن معتبر نیست.")
        if not 1 <= duration <= 120:
            raise ValueError("مدت پلن باید بین ۱ تا ۱۲۰ ماه باشد.")
        if plan_type == "monthly":
            if not 1 <= price <= 10**12:
                raise ValueError("قیمت پلن اشتراکی باید مثبت باشد.")
            rate, minimum, maximum = 0, 1, 1
        elif plan_type == "per_account":
            if not 1 <= rate <= 10**12 or not 1 <= minimum <= maximum <= 100000:
                raise ValueError("قیمت هر اکانت یا محدوده تعداد معتبر نیست.")
            price = 0
        else:
            raise ValueError("نوع پلن نامعتبر است.")
        with closing(db()) as conn:
            ensure_schema(conn)
            conn.execute("""INSERT INTO representative_contract_plans
              (name,description,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts)
              VALUES(?,?,?,?,?,?,?,?)""", (name,description,plan_type,duration,price,rate,minimum,maximum))
            conn.commit()
        flash("پلن نمایندگی ساخته شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/representative-contract-plans")


@app.get("/representative-contract-plans/<int:plan_id>/edit")
@auth
def representative_contract_plan_edit_page(plan_id):
    with closing(db()) as conn:
        row = conn.execute("SELECT * FROM representative_contract_plans WHERE id=?", (plan_id,)).fetchone()
    if not row:
        abort(404)
    body = (
        '<section class="glass panel"><form method="post" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>نام پلن</label><input class="field" name="name" maxlength="80" value="{escape(row["name"], quote=True)}" required></div>'
        f'<div><label>توضیحات</label><input class="field" name="description" maxlength="500" value="{escape(row["description"], quote=True)}"></div>'
        f'<div><label>نوع</label><select class="field" name="plan_type"><option value="monthly" {"selected" if row["plan_type"]=="monthly" else ""}>ماهانه نامحدود</option><option value="per_account" {"selected" if row["plan_type"]=="per_account" else ""}>تعداد اکانت</option></select></div>'
        f'<div><label>مدت ماه</label><input class="field" type="number" name="duration_months" min="1" max="120" value="{row["duration_months"]}"></div>'
        f'<div><label>قیمت کل</label><input class="field" type="number" name="price" min="0" value="{row["price"]}"></div>'
        f'<div><label>قیمت هر اکانت</label><input class="field" type="number" name="price_per_account" min="0" value="{row["price_per_account"]}"></div>'
        f'<div><label>حداقل تعداد</label><input class="field" type="number" name="min_accounts" min="1" value="{row["min_accounts"]}"></div>'
        f'<div><label>حداکثر تعداد</label><input class="field" type="number" name="max_accounts" min="1" value="{row["max_accounts"]}"></div>'
        '<div><button class="btn">ذخیره</button></div></form></section>'
    )
    return page("ویرایش پلن نمایندگی", body)


@app.post("/representative-contract-plans/<int:plan_id>/edit")
@auth
def representative_contract_plan_edit(plan_id):
    check()
    name = " ".join(request.form.get("name", "").split())
    description = request.form.get("description", "").strip()
    plan_type = request.form.get("plan_type", "")
    try:
        duration = int(request.form.get("duration_months", "1"))
        price = int(request.form.get("price", "0"))
        rate = int(request.form.get("price_per_account", "0"))
        minimum = int(request.form.get("min_accounts", "1"))
        maximum = int(request.form.get("max_accounts", "1"))
        if not 2 <= len(name) <= 80 or len(description) > 500 or not 1 <= duration <= 120:
            raise ValueError("نام، توضیحات یا مدت پلن معتبر نیست.")
        if plan_type == "monthly":
            if not 1 <= price <= 10**12:
                raise ValueError("قیمت پلن اشتراکی باید مثبت باشد.")
            rate, minimum, maximum = 0, 1, 1
        elif plan_type == "per_account":
            if not 1 <= rate <= 10**12 or not 1 <= minimum <= maximum <= 100000:
                raise ValueError("قیمت هر اکانت یا محدوده تعداد معتبر نیست.")
            price = 0
        else:
            raise ValueError("نوع پلن نامعتبر است.")
        with closing(db()) as conn:
            cur = conn.execute("""UPDATE representative_contract_plans SET
              name=?,description=?,plan_type=?,duration_months=?,price=?,price_per_account=?,
              min_accounts=?,max_accounts=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
              (name,description,plan_type,duration,price,rate,minimum,maximum,plan_id))
            if cur.rowcount != 1:
                abort(404)
            conn.commit()
        flash("پلن نمایندگی ویرایش شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect(f"/representative-contract-plans/{plan_id}/edit")


@app.post("/representative-contract-plans/<int:plan_id>/toggle")
@auth
def representative_contract_plan_toggle(plan_id):
    check()
    with closing(db()) as conn:
        ensure_schema(conn)
        row = conn.execute("SELECT enabled FROM representative_contract_plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            abort(404)
        conn.execute("UPDATE representative_contract_plans SET enabled=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (0 if row["enabled"] else 1, plan_id))
        conn.commit()
    flash("وضعیت پلن تغییر کرد.")
    return redirect("/representative-contract-plans")


@app.post("/representative-contracts/assign")
@auth
def representative_contract_assign():
    check()
    try:
        rep_id = int(request.form.get("representative_id", "0"))
        plan_id = int(request.form.get("plan_id", "0"))
        quantity = int(request.form.get("quantity", "1"))
        note = request.form.get("note", "").strip()
        if len(note) > 500:
            raise ValueError("یادداشت بیش از حد مجاز طولانی است.")
        with closing(db()) as conn:
            ensure_schema(conn)
            plan = conn.execute("SELECT * FROM representative_contract_plans WHERE id=? AND enabled=1", (plan_id,)).fetchone()
            rep = conn.execute("SELECT id FROM representatives WHERE id=?", (rep_id,)).fetchone()
            if not plan or not rep:
                raise ValueError("نماینده یا پلن فعال پیدا نشد.")
            if plan["plan_type"] == "monthly":
                quantity, amount = 1, int(plan["price"])
            else:
                if not int(plan["min_accounts"]) <= quantity <= int(plan["max_accounts"]):
                    raise ValueError("تعداد اکانت باید در بازه حداقل و حداکثر پلن باشد.")
                amount = int(plan["price_per_account"]) * quantity
            if amount <= 0 or amount > 10**12:
                raise ValueError("مبلغ قرارداد نامعتبر است.")
            starts = datetime.now(timezone.utc)
            month_index = starts.month - 1 + int(plan["duration_months"])
            expiry_year = starts.year + month_index // 12
            expiry_month = month_index % 12 + 1
            expiry_day = min(starts.day, calendar.monthrange(expiry_year, expiry_month)[1])
            expires = starts.replace(year=expiry_year, month=expiry_month, day=expiry_day)
            cur = conn.execute("""INSERT INTO representative_contracts
              (representative_id,plan_id,quantity,amount,status,starts_at,expires_at,assigned_by,note)
              VALUES(?,?,?,?,'active',?,?,?,?)""",
              (rep_id,plan_id,quantity,amount,starts.isoformat(),expires.isoformat(),
               str(session.get("user","admin"))[:120],note))
            contract_id = int(cur.lastrowid)
            conn.execute("""INSERT INTO representative_audit
              (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
              VALUES(?,'admin',?,'contract_assigned','representative_contract',?,?)""",
              (rep_id,str(session.get("user","admin")),str(contract_id),
               f'plan={plan_id};quantity={quantity};amount={amount}'))
            conn.commit()
        flash("پلن به نماینده اختصاص داده شد و اعتبار آن آغاز شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/representative-contract-plans")


@app.get("/representative-applications")
@auth
def representative_applications_admin():
    """Review representative applications submitted through the Telegram bot."""
    with closing(db()) as conn:
        ensure_schema(conn)
        rows = conn.execute("""SELECT a.*,p.name AS plan_name,p.plan_type,
            p.duration_months,p.price,p.price_per_account
            FROM representative_applications a
            LEFT JOIN representative_contract_plans p ON p.id=a.contract_plan_id
            ORDER BY CASE a.status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,
                     a.id DESC LIMIT 300""").fetchall()
    pending = sum(1 for row in rows if row["status"] == "pending")
    body = (
        f'<section class="grid"><article class="glass stat"><small>درخواست‌های در انتظار بررسی</small><strong>{pending}</strong></article>'
        f'<article class="glass stat"><small>کل درخواست‌های نمایش‌داده‌شده</small><strong>{len(rows)}</strong></article></section>'
        '<section class="glass panel"><h3>درخواست‌های نمایندگی</h3>'
        '<p class="muted">درخواست‌هایی که کاربران از ربات تلگرام ارسال کرده‌اند در این صفحه نمایش داده می‌شوند. تأیید درخواست، حساب نمایندگی را ایجاد و پلن انتخاب‌شده را تخصیص می‌دهد.</p>'
        '<table><tr><th>شناسه</th><th>نام متقاضی</th><th>شناسه تلگرام</th><th>تماس</th><th>پلن انتخابی</th><th>تعداد</th><th>توضیحات</th><th>وضعیت</th><th>عملیات</th></tr>'
    )
    for row in rows:
        plan_name = row["plan_name"] or ("بدون پلن" if row["contract_plan_id"] is None else "پلن حذف/غیرفعال")
        if row["plan_type"] == "monthly":
            plan_detail = f'{plan_name} · {int(row["price"] or 0):,} تومان / {row["duration_months"]} ماه'
        elif row["plan_type"] == "per_account":
            plan_detail = f'{plan_name} · {int(row["price_per_account"] or 0):,} تومان / اکانت · {row["duration_months"]} ماه'
        else:
            plan_detail = plan_name
        status_labels = {"pending": "در انتظار بررسی", "approved": "تأییدشده", "rejected": "ردشده"}
        actions = "—"
        if row["status"] == "pending":
            actions = (
                f'<form method="post" action="/representative-applications/{int(row["id"])}/review" style="display:inline">'
                f'<input type="hidden" name="_csrf" value="{token()}">'
                '<button class="btn" name="decision" value="approve">تأیید و ساخت نماینده</button>'
                '<button class="btn" name="decision" value="reject" style="background:#ff6588">رد درخواست</button></form>'
            )
        body += (
            f'<tr><td>#{int(row["id"])}</td><td>{escape(row["full_name"])}</td>'
            f'<td><code>{int(row["telegram_id"])}</code></td><td>{escape(row["contact"] or "—")}</td>'
            f'<td>{escape(plan_detail)}</td><td>{int(row["requested_quantity"] or 1)}</td>'
            f'<td>{escape(row["note"] or "—")}</td><td>{status_labels.get(row["status"], escape(row["status"]))}</td>'
            f'<td>{actions}</td></tr>'
        )
    if not rows:
        body += '<tr><td colspan="9">هنوز درخواست نمایندگی ثبت نشده است.</td></tr>'
    body += '</table></section>'
    return page("درخواست‌های نمایندگی", body)


@app.post("/representative-applications/<int:application_id>/review")
@auth
def representative_application_review(application_id):
    check()
    decision = request.form.get("decision", "").strip().lower()
    if decision not in ("approve", "reject"):
        abort(400)
    try:
        result = review_representative_application(
            str(dbpath()), application_id, decision == "approve",
            str(session.get("user", session.get("staff_username", "admin")))
        )
        if decision == "approve":
            credentials = result.get("credentials") or {}
            message = (
                f'درخواست تأیید شد؛ نماینده ساخته شد. نام کاربری: {credentials.get("username", "—")} '
                f'رمز اولیه: {credentials.get("password", "—")} '
                f'کد ارجاع: {credentials.get("referral_code", "—")}'
            )
            contract = credentials.get("contract")
            if contract:
                message += f' | پلن: {contract.get("plan_name", "—")} | مبلغ: {int(contract.get("amount", 0)):,} تومان'
            flash(message)
        else:
            flash("درخواست نمایندگی رد شد.")
    except Exception as exc:
        flash(str(exc)[:300])
    return redirect("/representative-applications")


@app.get("/representatives")
@auth
def representatives_admin():
    with closing(db()) as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT * FROM representatives ORDER BY id DESC"
        ).fetchall()
        vpnui_links = {
            int(row["representative_id"]): {
                "username": row["vpnui_username"],
                "verified_at": row["verified_at"],
            }
            for row in conn.execute(
                "SELECT representative_id,vpnui_username,verified_at FROM representative_vpnui_links"
            ).fetchall()
        }
    html = (
        '<section class="glass panel"><h3>افزودن نماینده</h3>'
        '<form method="post" action="/representatives/add" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>نام کاربری ورود</label><input class="field" name="username" minlength="3" maxlength="64" required></div>'
        '<div><label>نام نمایشی</label><input class="field" name="display_name" maxlength="100" required></div>'
        '<div><label>رمز اولیه (حداقل ۱۲ نویسه)</label><input class="field" type="password" name="password" minlength="12" required></div>'
        '<div><button class="btn">ساخت نماینده</button></div></form></section>'
        '<section class="glass panel"><h3>نمایندگان و لینک ارجاع</h3><p><a class="pill" href="/representative-applications">درخواست‌های نمایندگی</a> <a class="pill" href="/representative-contract-plans">مدیریت پلن‌ها و قراردادهای نمایندگی</a></p>'
        '<table><tr><th>#</th><th>نام</th><th>ورود</th><th>کد ارجاع</th><th>وضعیت</th><th>محدودیت‌ها</th><th>اتصال VPN-UI</th><th>عملیات</th></tr>'
    )
    with closing(db()) as conn:
        ensure_representative_bot_schema(conn)
        linked_bots = conn.execute(
            "SELECT representative_id,bot_username,active FROM representative_telegram_bots"
        ).fetchall()
    from .telegram_identity import resolve_bot_username
    main_bot_name = resolve_bot_username()
    bot_by_rep = {int(item["representative_id"]): item for item in linked_bots}
    for row in rows:
        rid = int(row["id"])
        assigned_bot = bot_by_rep.get(rid)
        registered_bot_name = (assigned_bot["bot_username"] or "") if assigned_bot and assigned_bot["active"] else ""
        bot_name = referral_bot_username(registered_bot_name, main_bot_name)
        link = representative_referral_link(bot_name, row["referral_code"]) or f"ref_{row['referral_code']}"
        status = "فعال" if row["active"] else "معلق"
        html += (
            f'<tr><td>{rid}</td><td>{escape(row["display_name"])}</td>'
            f'<td>{escape(row["username"])}</td><td><code>{escape(link)}</code></td>'
            f'<td>{status}</td><td>مشتری: {row["max_customers"] or "نامحدود"} · '
            f'اشتراک فعال: {row["max_active_accounts"] or "نامحدود"} · '
            f'اعتبار: {row["credit_limit"]:,}</td><td>'
            + (f'<span class="pill" style="display:inline-flex;padding:8px 12px;color:#7df0b4;border-color:#29966a">متصل · {escape(vpnui_links[rid]["username"])}</span>' if rid in vpnui_links else '<span class="pill" style="display:inline-flex;padding:8px 12px;color:#ffbd83;border-color:#a66a35">متصل نیست</span>')
            + '</td><td>'
            f'<form method="post" action="/representatives/{rid}/toggle" style="display:inline">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            f'<button class="btn">{"فعال‌سازی" if not row["active"] else "تعلیق"}</button></form> '
            f'<a class="pill" href="/representatives/{rid}/branding">برند نماینده</a> '
            + f'<a class="pill" href="/representatives/{rid}/settings">تنظیمات و محدودیت‌ها</a> '
            + f'<a class="pill" href="/representatives/{rid}/finance">کیف پول و تسویه</a> '+ f'<a class="pill" href="/representatives/{rid}/payments">روش‌های پرداخت</a> '
            + f'<a class="pill" href="/representatives/{rid}/price-book">قیمت‌نامه اختصاصی</a> '
            + f'<a class="pill" href="/representatives/{rid}/performance">عملکرد فروش</a> '
            + f'<form method="post" action="/representatives/{rid}/reset-password" style="display:inline">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            f'<button class="btn">بازنشانی رمز</button></form> '
            f'<form method="post" action="/representatives/{rid}/delete" style="display:inline-flex;gap:6px;align-items:center;flex-wrap:wrap">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            '<select class="field" name="mode" aria-label="نوع حذف نماینده" style="max-width:210px">'
            '<option value="profile">فقط خود نماینده</option>'
            '<option value="all">حذف کامل اطلاعات وابسته</option>'
            '</select>'
            '<button class="btn" style="border-color:#ff6588" onclick="return confirm(\'حذف نماینده با حالت انتخاب‌شده انجام شود؟ در حذف کامل، اطلاعات مشتریان و سوابق ربات پاک می‌شود اما اکانت‌های VPN-UI باقی می‌مانند.\')">اجرای حذف</button></form></td></tr>'
        )
    html += "</table></section>"
    html += (
        '<section class="glass panel" style="margin-top:22px">'
        '<h3>اتصال حساب‌های نمایندگی به VPN-UI</h3>'
        '<p class="muted">برای هر نماینده، نام کاربری و رمز همان حساب دارای نقش Reseller را وارد کنید. رمز ذخیره‌شده نمایش داده نمی‌شود؛ برای تغییر رمز، مقدار جدید را وارد کنید.</p>'
        '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:18px">'
    )
    for row in rows:
        rid = int(row["id"])
        linked = vpnui_links.get(rid)
        linked_user = linked["username"] if linked else ""
        status_html = (
            f'<span class="pill" style="display:inline-flex;padding:9px 13px;color:#7df0b4;border-color:#29966a">● متصل به VPN-UI · {escape(linked_user)}</span>'
            if linked else
            '<span class="pill" style="display:inline-flex;padding:9px 13px;color:#ffbd83;border-color:#a66a35">● هنوز متصل نشده</span>'
        )
        html += (
            '<article class="glass" style="padding:20px;min-width:0">'
            f'<h3 style="margin:0 0 12px">{escape(row["display_name"])}</h3>'
            f'<div style="margin-bottom:16px">{status_html}</div>'
            f'<form method="post" action="/representatives/{rid}/vpnui-link" style="display:grid;grid-template-columns:1fr;gap:12px">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            '<label style="display:block;color:#aebbd3;font-size:13px;font-weight:700">نام کاربری Reseller در VPN-UI</label>'
            f'<input class="field" name="vpnui_username" value="{escape(linked_user, quote=True)}" autocomplete="username" placeholder="نام کاربری پنل نماینده" required style="width:100%;max-width:none;min-height:50px;padding:13px 15px;font-size:15px">'
            '<label style="display:block;color:#aebbd3;font-size:13px;font-weight:700">رمز عبور Reseller</label>'
            '<input class="field" type="password" name="vpnui_password" autocomplete="new-password" placeholder="رمز حساب نماینده در VPN-UI" required style="width:100%;max-width:none;min-height:50px;padding:13px 15px;font-size:15px">'
            '<button class="btn" style="width:100%;min-height:48px;font-size:14px">اتصال و بررسی دسترسی Reseller</button>'
            '</form></article>'
        )
    html += '</div></section>'
    html += '<section class="glass panel" style="margin-top:22px"><h3>اتصال تلگرام نمایندگان</h3><p class="muted">اتصال مستقیم با شناسه عددی یا لینک اختصاصی یک‌بارمصرف. لینک ۳۰ دقیقه اعتبار دارد و فقط یک بار قابل استفاده است.</p><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:16px">'
    for row in rows:
        rid = int(row["id"])
        current_tid = int(row["telegram_id"]) if row["telegram_id"] else None
        html += (
            '<article class="glass" style="padding:18px;min-width:0">'
            f'<h3 style="margin:0 0 8px">{escape(row["display_name"])}</h3>'
            + (f'<p>شناسه متصل: <code>{current_tid}</code></p>' if current_tid else '<p class="muted">هنوز به تلگرام متصل نشده</p>')
            + f'<form method="post" action="/representatives/{rid}/telegram-link" style="display:grid;gap:10px">'
            + f'<input type="hidden" name="_csrf" value="{token()}">'
            + f'<label>شناسه عددی تلگرام</label><input class="field" name="telegram_id" type="number" min="1" max="9223372036854775807" placeholder="مثلاً 123456789" required>'
            + '<button class="btn">ثبت / تغییر شناسه تلگرام</button></form>'
            + f'<form method="post" action="/representatives/{rid}/telegram-link-token" style="margin-top:10px">'
            + f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">ساخت لینک اتصال اختصاصی</button></form>'
            + (f'<form method="post" action="/representatives/{rid}/telegram-unlink" style="margin-top:10px"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">قطع اتصال تلگرام</button></form>' if current_tid else '')
            + '</article>'
        )
    html += '</div></section>'
    with closing(db()) as conn:
        targets = conn.execute("SELECT id,display_name FROM representatives WHERE active=1 ORDER BY display_name").fetchall()
    target_options = '<option value="">بدون نماینده</option>' + ''.join(
        f'<option value="{x["id"]}">{escape(x["display_name"])}</option>' for x in targets
    )
    html += (
        '<section class="glass panel"><h3>انتقال مالکیت مشتری</h3>'
        '<form method="post" action="/representatives/transfer" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>شناسه تلگرام مشتری</label><input class="field" name="telegram_id" type="number" min="1" required></div>'
        f'<div><label>نماینده مقصد</label><select class="field" name="representative_id">{target_options}</select></div>'
        '<div><button class="btn">انتقال مشتری، سفارش‌ها و اشتراک‌ها</button></div></form></section>'
    )
    with closing(db()) as conn:
        ensure_representative_bot_schema(conn)
        bot_rows = conn.execute("""SELECT b.representative_id,b.bot_username,b.active
            FROM representative_telegram_bots b""").fetchall()
    bot_by_rep = {int(x["representative_id"]): x for x in bot_rows}
    bot_cards = ['<section class="glass panel"><h3>🤖 ربات اختصاصی تلگرام نمایندگان</h3><p class="muted">توکن را از نماینده دریافت کنید؛ سیستم آن را اعتبارسنجی و رمزنگاری می‌کند. توکن ذخیره‌شده هرگز نمایش داده نمی‌شود.</p><div class="grid">']
    for rep in rows:
        rid = int(rep["id"])
        current = bot_by_rep.get(rid)
        state_text = ("متصل · @" + escape(current["bot_username"]) if current and current["active"] else "هنوز متصل نشده")
        bot_cards.append(
            f'<article class="glass panel"><h4>{escape(rep["display_name"])} · #{rid}</h4><p>{state_text}</p>'
            f'<form method="post" action="/representatives/{rid}/telegram-bot" class="form-grid">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            f'<div class="wide"><label>توکن BotFather نماینده</label><input class="field" type="password" name="bot_token" autocomplete="new-password" placeholder="توکن جدید را وارد کنید" required></div>'
            '<div><button class="btn">اعتبارسنجی و اتصال / تغییر توکن</button></div></form>'
            + (f'<form method="post" action="/representatives/{rid}/telegram-bot/unlink"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">قطع اتصال ربات</button></form>' if current else '')
            + (f'<p><a href="https://t.me/{escape(current["bot_username"])}" target="_blank" rel="noopener">باز کردن ربات اختصاصی مشتریان</a></p>' if current and current["bot_username"] else '')
            + '</article>'
        )
    bot_cards.append('</div></section>')
    html += ''.join(bot_cards)
    return page("مدیریت نمایندگان", html)


@app.post("/representative-contracts/<int:contract_id>/status")
@auth
def representative_contract_status(contract_id):
    check()
    status = request.form.get("status", "")
    if status not in ("active", "suspended", "cancelled"):
        flash("وضعیت قرارداد نامعتبر است.")
        return redirect("/representative-contract-plans")
    with closing(db()) as conn:
        row = conn.execute("SELECT representative_id,expires_at FROM representative_contracts WHERE id=?", (contract_id,)).fetchone()
        if not row:
            abort(404)
        if status == "active" and datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc):
            status = "expired"
            flash("اعتبار این قرارداد تمام شده و فعال‌سازی مجدد ممکن نیست؛ پلن را تمدید کنید.")
        conn.execute("UPDATE representative_contracts SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (status, contract_id))
        conn.execute("""INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'admin',?,'contract_status_changed','representative_contract',?,?)""",
            (row["representative_id"],str(session.get("user","admin")),str(contract_id),status))
        conn.commit()
    flash("وضعیت قرارداد به‌روزرسانی شد.")
    return redirect("/representative-contract-plans")



@app.post("/representatives/<int:representative_id>/telegram-link")
@auth
def representative_telegram_link_manual(representative_id):
    check()
    raw = (request.form.get("telegram_id") or "").strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 2**63 - 1:
        flash("شناسه تلگرام باید یک عدد مثبت معتبر باشد.")
        return redirect("/representatives")
    try:
        link_representative_telegram(
            str(dbpath()), representative_id, int(raw),
            str(session.get("user", session.get("staff_username", "admin")))
        )
        flash("شناسه تلگرام نماینده با موفقیت متصل شد.")
    except ValueError as exc:
        flash(str(exc)[:250])
    except Exception:
        flash("اعتبارسنجی ربات ناموفق بود؛ توکن و دسترسی اتصال تلگرام را بررسی کنید. توکن در گزارش‌ها ثبت نمی‌شود.")
    return redirect("/representatives")


@app.post("/representatives/<int:representative_id>/telegram-link-token")
@auth
def representative_telegram_link_token(representative_id):
    check()
    # Resolve the username from the configured bot token. This also supports
    # older installations whose .env predates TELEGRAM_BOT_USERNAME.
    from .telegram_identity import resolve_bot_username
    bot_name = resolve_bot_username()
    if not bot_name:
        flash("نام کاربری ربات از تلگرام دریافت نشد؛ اتصال اینترنت و توکن BOT_TOKEN را بررسی کنید.")
        return redirect("/representatives")
    try:
        raw = issue_representative_telegram_token(
            str(dbpath()), representative_id,
            str(session.get("user", session.get("staff_username", "admin"))), 30
        )
        flash(f"لینک اتصال یک‌بارمصرف (۳۰ دقیقه اعتبار): https://t.me/{bot_name}?start=repbind_{raw}")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/representatives")


@app.post("/representatives/<int:representative_id>/telegram-unlink")
@auth
def representative_telegram_unlink(representative_id):
    check()
    try:
        unlink_representative_telegram(
            str(dbpath()), representative_id,
            str(session.get("user", session.get("staff_username", "admin")))
        )
        flash("اتصال تلگرام نماینده قطع شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/representatives")


@app.post("/representatives/add")
@auth
def representative_add():
    check()
    try:
        with closing(db()) as conn:
            ensure_schema(conn)
            create_representative(
                conn,
                request.form.get("username", ""),
                request.form.get("password", ""),
                request.form.get("display_name", ""),
            )
        flash("نماینده ساخته شد. اطلاعات ورود را امن در اختیار او قرار دهید.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/representatives")


@app.post("/representatives/<int:rep_id>/vpnui-link")
@auth
def representative_vpnui_link(rep_id):
    check()
    username = request.form.get("vpnui_username", "").strip()
    password = request.form.get("vpnui_password", "")
    if not username or not password:
        flash("نام کاربری و رمز VPN-UI را وارد کنید.")
        return redirect("/representatives")
    panel = None
    try:
        cfg = load_config()
        panel = VPNUIClient(cfg.panel_base_url, username, password, cfg.verify_tls, True)

        async def verify_link():
            try:
                await panel.reseller_balance()
                return True
            finally:
                await panel.close()

        import asyncio
        asyncio.run(verify_link())
        encrypted = SecretBox(cfg.encryption_key).enc(password)
        with closing(db()) as conn:
            ensure_schema(conn)
            if not conn.execute("SELECT 1 FROM representatives WHERE id=?", (rep_id,)).fetchone():
                abort(404)
            conn.execute(
                """INSERT INTO representative_vpnui_links
                (representative_id,vpnui_username,password_enc,verified_at,updated_at)
                VALUES(?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
                ON CONFLICT(representative_id) DO UPDATE SET
                  vpnui_username=excluded.vpnui_username,
                  password_enc=excluded.password_enc,
                  verified_at=CURRENT_TIMESTAMP,
                  updated_at=CURRENT_TIMESTAMP""",
                (rep_id, username, encrypted),
            )
            conn.commit()
        flash("حساب نمایندگی VPN-UI با موفقیت اعتبارسنجی و متصل شد.")
    except Exception as exc:
        flash("اتصال انجام نشد: " + str(exc)[:220])
    return redirect("/representatives")


@app.post("/representatives/<int:rep_id>/toggle")
@auth
def representative_toggle(rep_id):
    check()
    with closing(db()) as conn:
        ensure_schema(conn)
        row = conn.execute("SELECT active FROM representatives WHERE id=?", (rep_id,)).fetchone()
        if not row:
            abort(404)
        conn.execute(
            "UPDATE representatives SET active=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (0 if row["active"] else 1, rep_id),
        )
        conn.commit()
    flash("وضعیت نماینده تغییر کرد.")
    return redirect("/representatives")




@app.post("/representatives/<int:rep_id>/delete")
@auth
def representative_delete(rep_id):
    check()
    mode = request.form.get("mode", "").strip()
    if mode not in ("profile", "all"):
        flash("نوع حذف نامعتبر است؛ دوباره انتخاب کنید.")
        return redirect("/representatives")
    with closing(db()) as conn:
        ensure_schema(conn)
        ensure_rep_crypto_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        representative = conn.execute(
            "SELECT id,telegram_id,display_name FROM representatives WHERE id=?",
            (rep_id,),
        ).fetchone()
        if not representative:
            conn.rollback()
            abort(404)
        if mode == "all":
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()}
            telegram_ids = set()
            for table in ("users", "orders", "accounts"):
                columns = {row[1] for row in conn.execute(
                    "PRAGMA table_info(%s)" % table
                ).fetchall()}
                if "representative_id" in columns:
                    telegram_ids.update(int(row[0]) for row in conn.execute(
                        "SELECT DISTINCT telegram_id FROM %s WHERE representative_id=? AND telegram_id IS NOT NULL" % table,
                        (rep_id,),
                    ).fetchall())
            order_ids = [int(row[0]) for row in conn.execute(
                "SELECT id FROM orders WHERE representative_id=?", (rep_id,)
            ).fetchall()]
            if order_ids:
                marks = ",".join("?" for _ in order_ids)
                for table in (
                    "sales_automation_jobs", "payment_reconciliations",
                    "telegram_star_payments", "promotion_redemptions",
                    "representative_crypto_payments", "representative_ledger",
                    "representative_finance_ledger",
                ):
                    if table in tables:
                        conn.execute("DELETE FROM %s WHERE order_id IN (%s)" % (table, marks), order_ids)
            conn.execute("DELETE FROM orders WHERE representative_id=?", (rep_id,))
            conn.execute("DELETE FROM accounts WHERE representative_id=?", (rep_id,))
            conn.execute("DELETE FROM users WHERE representative_id=?", (rep_id,))
            for telegram_id in telegram_ids:
                if "support_replies" in tables and "support_messages" in tables:
                    conn.execute(
                        "DELETE FROM support_replies WHERE ticket_id IN "
                        "(SELECT id FROM support_messages WHERE telegram_id=?)",
                        (telegram_id,),
                    )
                for table in (
                    "customer_portal_tokens", "customer_referral_codes",
                    "customer_wallets", "customer_wallet_ledger", "test_claims",
                    "support_messages",
                ):
                    if table in tables:
                        conn.execute("DELETE FROM %s WHERE telegram_id=?" % table, (telegram_id,))
                if "customer_referrals" in tables:
                    conn.execute(
                        "DELETE FROM customer_referrals WHERE invited_telegram_id=? OR referrer_telegram_id=?",
                        (telegram_id, telegram_id),
                    )
            conn.execute("DELETE FROM representative_applications WHERE telegram_id=?",
                         (representative["telegram_id"],))
            for table in (
                "representative_audit", "representative_ledger",
                "representative_finance_ledger", "representative_settlements",
                "representative_contracts", "representative_crypto_payments",
            ):
                if table in tables:
                    conn.execute("DELETE FROM %s WHERE representative_id=?" % table, (rep_id,))
        # Neither deletion mode calls VPN-UI. Only local representative credentials
        # and active configuration are removed here.
        for table in (
            "representative_vpnui_links", "representative_price_rules",
            "representative_plans", "representative_payment_methods",
            "representative_crypto_methods",
        ):
            conn.execute("DELETE FROM %s WHERE representative_id=?" % table, (rep_id,))
        conn.execute("DELETE FROM representatives WHERE id=?", (rep_id,))
        conn.commit()
    if mode == "all":
        flash("اطلاعات و سوابق وابسته از ربات و دیتابیس پاک شد؛ اکانت‌های VPN-UI دست‌نخورده باقی ماندند.")
    else:
        flash("فقط حساب و تنظیمات فعال نماینده حذف شد؛ مشتریان، سفارش‌ها، اکانت‌ها و سوابق قبلی حفظ شدند.")
    return redirect("/representatives")

@app.post("/representatives/<int:rep_id>/reset-password")
@auth
def representative_reset_password(rep_id):
    check()
    temporary = secrets.token_urlsafe(18)
    with closing(db()) as conn:
        ensure_schema(conn)
        cur = conn.execute(
            "UPDATE representatives SET password_hash=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (hash_password(temporary), rep_id),
        )
        conn.commit()
        if cur.rowcount != 1:
            abort(404)
    flash("رمز موقت جدید (فقط همین بار نمایش داده می‌شود): " + temporary)
    return redirect("/representatives")


@app.get("/rep")
@rep_auth
def representative_dashboard():
    rid = _rep_id()
    with closing(db()) as conn:
        customers = conn.execute(
            "SELECT COUNT(*) FROM users WHERE representative_id=?", (rid,)
        ).fetchone()[0]
        orders = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE representative_id=?", (rid,)
        ).fetchone()[0]
        active = conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE representative_id=? AND status='active'", (rid,)
        ).fetchone()[0]
        revenue = conn.execute(
            "SELECT COALESCE(SUM(amount),0) FROM orders WHERE representative_id=? AND status='paid'", (rid,)
        ).fetchone()[0]
        profit = conn.execute(
            "SELECT COALESCE(SUM(profit),0) FROM representative_ledger WHERE representative_id=? AND status='paid'", (rid,)
        ).fetchone()[0]
        ensure_finance_schema(conn)
        rep_finance = conn.execute(
            "SELECT credit_limit FROM representatives WHERE id=?", (rid,)
        ).fetchone()
        rep_wallet = wallet_balance(conn, rid)
        rep_available = available_balance(conn, rid)
    try:
        reseller_balance = asyncio.run(representative_reseller_balance(load_config(), rid))
        reseller_balance_error = ""
    except Exception as exc:
        reseller_balance = None
        reseller_balance_error = str(exc)[:180]
    balance_cards = []
    if reseller_balance:
        if reseller_balance["unlimited"]:
            balance_cards = [
                ("اعتبار کل VPN-UI", "نامحدود"),
                ("حجم تخصیص‌یافته", "—"),
                ("مانده قابل تخصیص", "نامحدود"),
            ]
        else:
            balance_cards = [
                ("اعتبار کل VPN-UI", f'{reseller_balance["allowance_gb"]:,.2f} GB'),
                ("حجم تخصیص‌یافته از اعتبار", f'{reseller_balance["spent_gb"]:,.2f} GB'),
                ("مانده قابل تخصیص", f'{reseller_balance["available_gb"]:,.2f} GB'),
            ]
    body = '<section class="grid">' + "".join(
        f'<article class="glass stat"><small>{label}</small><strong>{value}</strong></article>'
        for label, value in (("مشتریان من", customers), ("سفارش‌ها", orders),
                             ("اشتراک‌های فعال", active), ("فروش قطعی (تومان)", f"{revenue:,}"),
                             ("سود فروش (تومان)", f"{profit:,}"),
                             ("کیف پول (تومان)", f"{rep_wallet:,}"),
                             ("قابل تسویه (تومان)", f"{rep_available:,}"),
                             ("اعتبار مجاز (تومان)", f"{rep_finance['credit_limit']:,}"),
                             *balance_cards)
    ) + "</section>"
    if reseller_balance_error:
        body += '<section class="glass panel"><p>همگام‌سازی اعتبار VPN-UI ناموفق بود؛ مانده فعلی قابل تأیید نیست: ' + escape(reseller_balance_error) + '</p></section>'
    body += '<section class="glass panel"><p>اعتبار حجم و مانده آن مستقیماً از حساب Reseller در VPN-UI خوانده می‌شود؛ ایجاد اکانت از پنل VPN-UI، وب‌پنل یا ربات در همین مانده مشترک منعکس می‌شود. این عدد حجم تخصیص‌یافته از اعتبار است، نه مصرف ترافیک کاربران.</p></section>'
    return _rep_page("داشبورد نماینده · " + escape(session.get("representative_name", "")), body)


@app.get("/rep/plans")
@rep_auth
def representative_plans_page():
    import json
    with closing(db()) as conn:
        rep = conn.execute("SELECT allowed_protocols_json,allowed_inbounds_json FROM representatives WHERE id=?", (_rep_id(),)).fetchone()
        rows = conn.execute("SELECT * FROM representative_plans WHERE representative_id=? ORDER BY id DESC", (_rep_id(),)).fetchall()
    if not rep: abort(403)
    try:
        import asyncio
        live = asyncio.run(list_representative_inbounds(load_config(), _rep_id())) or []
    except Exception as exc:
        live = []
        inbound_error = str(exc)[:180]
    else:
        inbound_error = ""
    choices = []
    active_choices = 0
    available_protocols = set()
    for item in live:
        try: iid = int(item.get("id"))
        except (TypeError, ValueError): continue
        proto = normalize_protocol(item.get("protocol"))
        if iid <= 0: continue
        available_protocols.add(proto)
        status = "فعال" if item.get("enable") else "غیرفعال"
        label = f'#{iid} · {protocol_display_label(proto)} · {int(item.get("port") or 0)} · {status} · {str(item.get("remark") or item.get("tag") or "")}'
        disabled = "" if item.get("enable") else " disabled"
        if item.get("enable"): active_choices += 1
        choices.append(f'<option value="{iid}" data-protocol="{escape(proto, quote=True)}"{disabled}>{escape(label)}</option>')
    protocol_options = "".join(
        f'<option value="{escape(p, quote=True)}">{escape(protocol_display_label(p))}</option>'
        for p in sorted(available_protocols)
    )
    inbound_options = '<option value="">انتخاب Inbound</option>' + ("".join(choices) or '<option value="">هیچ Inboundی در حساب VPN-UI متصل پیدا نشد</option>')
    body = (
        '<section class="glass panel"><h3>ساخت پلن اختصاصی</h3>'
        f'<p>تمام Inboundهای واقعی حساب VPN-UI خودتان نمایش داده می‌شوند؛ Inbound غیرفعال فقط جهت مشاهده است. قیمت و پلن‌های این بخش مستقل از تعرفه اصلی فروشگاه هستند.</p>{("<p>خطای دریافت Inboundها: " + escape(inbound_error) + "</p>") if inbound_error else ""}'
        '<form method="post" action="/rep/plans" class="form-grid" id="rep-plan-form">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>نام پلن</label><input class="field" name="name" maxlength="80" placeholder="مثلاً v2ray-50gig" required></div>'
        '<div><label>پروتکل</label><select class="field" name="protocol" id="rep-protocol" required>' + protocol_options + '</select></div>' +
        '<div class="wide"><label>سرور / Inbound</label><select class="field" name="inbound_id" id="rep-inbound" required>' + inbound_options + '</select><small>فهرست دقیقاً از Inboundهای حساب متصل شما خوانده می‌شود.</small></div>' +
        '<div class="wide"><label>نوع پلن</label><div style="display:flex;gap:12px;flex-wrap:wrap"><label class="glass" style="padding:12px;flex:1"><input type="radio" name="pricing_mode" value="fixed" checked> پلن ثابت</label><label class="glass" style="padding:12px;flex:1"><input type="radio" name="pricing_mode" value="per_gb"> پلن حجمی (انتخاب حجم توسط مشتری)</label></div></div>'
        '<div id="rep-fixed-fields"><label>حجم پلن (GB؛ صفر = نامحدود)</label><input class="field" type="number" name="volume_gb" min="0" max="10000" value="50"></div>'
        '<div id="rep-volume-fields" style="display:none"><label>حداقل حجم (GB)</label><input class="field" type="number" name="min_gb" min="1" max="10000" value="10"></div>'
        '<div id="rep-volume-max" style="display:none"><label>حداکثر حجم (GB)</label><input class="field" type="number" name="max_gb" min="1" max="10000" value="100"></div>'
        '<div><label>مدت اعتبار (ماه)</label><input class="field" type="number" name="months" min="1" max="120" value="1" required></div>'
        '<div><label id="rep-price-label">قیمت کل پلن (تومان)</label><input class="field" type="number" name="price" min="1" max="1000000000000" placeholder="مثلاً 250000" required></div>'
        '<div class="wide"><label>توضیحات پلن (اختیاری)</label><textarea class="field" name="description" maxlength="500" placeholder="مثلاً مخصوص اندروید و روتر"></textarea></div>'
        '<div class="wide"><button class="btn" ' + ('disabled' if not active_choices else '') + '>ساخت پلن</button></div></form>'
        '<script>(function(){const f=document.getElementById("rep-plan-form");if(!f)return;const radios=f.querySelectorAll("input[name=pricing_mode]");const fixed=document.getElementById("rep-fixed-fields"),min=document.getElementById("rep-volume-fields"),max=document.getElementById("rep-volume-max"),label=document.getElementById("rep-price-label");function sync(){const v=f.querySelector("input[name=pricing_mode]:checked").value;const volume=v==="per_gb";fixed.style.display=volume?"none":"block";min.style.display=max.style.display=volume?"block":"none";f.elements.min_gb.required=volume;f.elements.max_gb.required=volume;f.elements.volume_gb.required=!volume;label.textContent=volume?"قیمت هر گیگابایت برای هر ماه (تومان)":"قیمت کل پلن (تومان)";}radios.forEach(x=>x.addEventListener("change",sync));sync();const proto=document.getElementById("rep-protocol"),inbound=document.getElementById("rep-inbound");function filter(){let first=null;Array.from(inbound.options).forEach(o=>{const show=o.dataset.protocol===proto.value;o.hidden=!show;if(show&&!o.disabled&&first===null)first=o;});inbound.value=first?first.value:"";}proto.addEventListener("change",filter);filter();})();</script>'
        '</section><section class="glass panel"><h3>پلن‌های ساخته‌شده</h3><div style="overflow-x:auto"><table><tr><th>نام</th><th>پروتکل</th><th>حجم</th><th>مدت</th><th>قیمت</th><th>وضعیت</th><th>عملیات</th></tr>'
    )
    for row in rows:
        volume = (f'انتخاب مشتری: {row["min_gb"]} تا {row["max_gb"]} GB' if row["pricing_mode"] == "per_gb" else ("نامحدود" if int(row["volume_gb"]) == 0 else f'{row["volume_gb"]} GB'))
        price = (f'{row["price"]:,} تومان / هر گیگ / ماه' if row["pricing_mode"] == "per_gb" else f'{row["price"]:,} تومان')
        body += (f'<tr><td>{escape(row["name"])}</td><td>{escape(row["protocol"].upper())}</td><td>{volume}</td><td>{row["months"]}</td><td>{price}</td><td>{"فعال" if row["enabled"] else "غیرفعال"}</td><td>'
          f'<a class="pill" href="/rep/plans/{row["id"]}/edit">ویرایش</a> <form method="post" action="/rep/plans/{row["id"]}/toggle"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">{"غیرفعال‌سازی" if row["enabled"] else "فعال‌سازی"}</button></form> <form method="post" action="/rep/plans/{row["id"]}/delete" onsubmit="return confirm(\'این پلن برای همیشه حذف شود؟ سفارش‌های قبلی حفظ می‌شوند.\')"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="background:#9f3030">حذف کامل</button></form></td></tr>')
    body += '</table></div></section>'
    return _rep_page("پلن‌های اختصاصی من", body)

@app.post("/rep/plans")
@rep_auth
def representative_plan_create():
    check()
    import json
    try:
        name = " ".join(request.form.get("name", "").split())
        description = request.form.get("description", "").strip()
        protocol = normalize_protocol(request.form.get("protocol", ""))
        inbound_id = int(request.form.get("inbound_id", "0"))
        volume_gb = int(request.form.get("volume_gb", "0"))
        months = int(request.form.get("months", "1"))
        pricing_mode = request.form.get("pricing_mode", "fixed")
        price = int(request.form.get("price", "0"))
        min_gb = int(request.form.get("min_gb", "1"))
        max_gb = int(request.form.get("max_gb", "10000"))
        if not 2 <= len(name) <= 80 or len(description) > 500:
            raise ValueError("نام یا توضیحات پلن معتبر نیست.")
        if protocol not in SUPPORTED_PROTOCOLS:
            raise ValueError("پروتکل پشتیبانی نمی‌شود.")
        if not 0 <= volume_gb <= 10000 or not 1 <= months <= 120:
            raise ValueError("حجم یا مدت پلن خارج از محدوده است.")
        if pricing_mode not in ("fixed", "per_gb"):
            raise ValueError("نوع قیمت‌گذاری نامعتبر است.")
        if pricing_mode == "per_gb":
            if not 1 <= min_gb <= max_gb <= 10000:
                raise ValueError("بازه حجم انتخابی باید بین ۱ تا ۱۰۰۰۰ گیگابایت باشد.")
            volume_gb = max_gb
        else:
            min_gb = max_gb = max(1, volume_gb)
        if not 1 <= price <= 10**12:
            raise ValueError("قیمت پلن نامعتبر است.")
        with closing(db()) as conn:
            rep = conn.execute(
                "SELECT active,allowed_protocols_json,allowed_inbounds_json FROM representatives WHERE id=?",
                (_rep_id(),),
            ).fetchone()
            if not rep or not rep["active"]:
                abort(403)
            import asyncio
            live = asyncio.run(list_representative_inbounds(load_config(), _rep_id())) or []
            live_by_id = {}
            for item in live:
                try:
                    live_by_id[int(item.get("id"))] = (normalize_protocol(item.get("protocol")), bool(item.get("enable")))
                except (TypeError, ValueError):
                    continue
            if inbound_id <= 0 or live_by_id.get(inbound_id) != (protocol, True):
                raise ValueError("Inbound انتخاب‌شده وجود ندارد، غیرفعال است یا با پروتکل پلن سازگار نیست.")
            cur = conn.execute(
                """INSERT INTO representative_plans
                (representative_id,name,description,protocol,inbound_id,volume_gb,min_gb,max_gb,
                 months,pricing_mode,price) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (_rep_id(), name, description, protocol, inbound_id, volume_gb,min_gb,max_gb,
                 months, pricing_mode, price),
            )
            plan_id = int(cur.lastrowid)
            conn.execute(
                """INSERT INTO representative_audit
                (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
                VALUES(?,'representative',?,'plan_created','representative_plan',?,?)""",
                (_rep_id(), str(_rep_id()), str(plan_id), name),
            )
            conn.commit()
        flash("پلن اختصاصی ساخته شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/rep/plans")


@app.get("/rep/plans/<int:plan_id>/edit")
@rep_auth
def representative_plan_edit_page(plan_id):
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT * FROM representative_plans WHERE id=? AND representative_id=?",
            (plan_id, _rep_id()),
        ).fetchone()
    if not row:
        abort(404)
    body = (
        '<section class="glass panel"><form method="post" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>نام پلن</label><input class="field" name="name" maxlength="80" value="{escape(row["name"], quote=True)}" required></div>'
        f'<div><label>توضیحات</label><input class="field" name="description" maxlength="500" value="{escape(row["description"], quote=True)}"></div>'
        f'<div><label>پروتکل</label><input class="field" value="{escape(row["protocol"].upper())}" disabled></div>'
        f'<div><label>Inbound</label><input class="field" type="number" name="inbound_id" min="0" value="{row["inbound_id"]}" required></div>'
        f'<div><label>حجم ثابت (GB؛ صفر = نامحدود)</label><input class="field" type="number" name="volume_gb" min="0" max="10000" value="{row["volume_gb"]}" required></div>'
        f'<div><label>حداقل حجم (GB)</label><input class="field" type="number" name="min_gb" min="1" max="10000" value="{row["min_gb"]}" required></div>'
        f'<div><label>حداکثر حجم قابل انتخاب (GB)</label><input class="field" type="number" name="max_gb" min="1" max="10000" value="{row["max_gb"]}" required></div>'
        f'<div><label>مدت (ماه)</label><input class="field" type="number" name="months" min="1" max="120" value="{row["months"]}" required></div>'
        f'<div><label>نوع قیمت</label><select class="field" name="pricing_mode"><option value="fixed" {"selected" if row["pricing_mode"]=="fixed" else ""}>قیمت ثابت</option><option value="per_gb" {"selected" if row["pricing_mode"]=="per_gb" else ""}>هر گیگ در ماه</option></select></div>'
        f'<div><label>قیمت / نرخ (تومان)</label><input class="field" type="number" name="price" min="1" max="1000000000000" value="{row["price"]}" required></div>'
        '<div><button class="btn">ذخیره تغییرات</button></div></form></section>'
    )
    return _rep_page("ویرایش پلن اختصاصی", body)


@app.post("/rep/plans/<int:plan_id>/edit")
@rep_auth
def representative_plan_edit(plan_id):
    check()
    try:
        name = " ".join(request.form.get("name", "").split())
        description = request.form.get("description", "").strip()
        inbound_id = int(request.form.get("inbound_id", "0"))
        volume_gb = int(request.form.get("volume_gb", "0"))
        months = int(request.form.get("months", "1"))
        pricing_mode = request.form.get("pricing_mode", "fixed")
        price = int(request.form.get("price", "0"))
        min_gb = int(request.form.get("min_gb", "1"))
        max_gb = int(request.form.get("max_gb", "10000"))
        if not 2 <= len(name) <= 80 or len(description) > 500:
            raise ValueError("نام یا توضیحات پلن معتبر نیست.")
        if not 0 <= volume_gb <= 10000 or not 1 <= months <= 120:
            raise ValueError("حجم یا مدت پلن خارج از محدوده است.")
        if pricing_mode not in ("fixed", "per_gb"):
            raise ValueError("نوع قیمت‌گذاری نامعتبر است.")
        if pricing_mode == "per_gb":
            if not 1 <= min_gb <= max_gb <= 10000:
                raise ValueError("بازه حجم انتخابی باید بین ۱ تا ۱۰۰۰۰ گیگابایت باشد.")
            volume_gb = max_gb
        else:
            min_gb = max_gb = max(1, volume_gb)
        if not 1 <= price <= 10**12:
            raise ValueError("قیمت پلن نامعتبر است.")
        with closing(db()) as conn:
            row = conn.execute(
                """SELECT p.protocol FROM representative_plans p
                JOIN representatives r ON r.id=p.representative_id
                WHERE p.id=? AND p.representative_id=? AND r.active=1""",
                (plan_id, _rep_id()),
            ).fetchone()
            if not row:
                abort(404)
            import asyncio
            live = asyncio.run(list_representative_inbounds(load_config(), _rep_id())) or []
            live_by_id = {}
            for item in live:
                try:
                    live_by_id[int(item.get("id"))] = (normalize_protocol(item.get("protocol")), bool(item.get("enable")))
                except (TypeError, ValueError):
                    continue
            if inbound_id <= 0 or live_by_id.get(inbound_id) != (normalize_protocol(row["protocol"]), True):
                raise ValueError("Inbound انتخاب‌شده معتبر یا فعال نیست.")
            conn.execute(
                """UPDATE representative_plans SET name=?,description=?,inbound_id=?,
                volume_gb=?,min_gb=?,max_gb=?,months=?,pricing_mode=?,price=?,updated_at=CURRENT_TIMESTAMP
                WHERE id=? AND representative_id=?""",
                (name, description, inbound_id, volume_gb,min_gb,max_gb,months,pricing_mode,
                 price, plan_id, _rep_id()),
            )
            conn.execute(
                """INSERT INTO representative_audit
                (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
                VALUES(?,'representative',?,'plan_updated','representative_plan',?,?)""",
                (_rep_id(), str(_rep_id()), str(plan_id), name),
            )
            conn.commit()
        flash("پلن ویرایش شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect(f"/rep/plans/{plan_id}/edit")


@app.post("/rep/plans/<int:plan_id>/toggle")
@rep_auth
def representative_plan_toggle(plan_id):
    check()
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT enabled,name FROM representative_plans WHERE id=? AND representative_id=?",
            (plan_id, _rep_id()),
        ).fetchone()
        if not row:
            abort(404)
        enabled = 0 if row["enabled"] else 1
        conn.execute(
            "UPDATE representative_plans SET enabled=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND representative_id=?",
            (enabled, plan_id, _rep_id()),
        )
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'representative',?,?, 'representative_plan',?,?)""",
            (_rep_id(), str(_rep_id()), "plan_enabled" if enabled else "plan_disabled",
             str(plan_id), row["name"]),
        )
        conn.commit()
    flash("وضعیت پلن تغییر کرد.")
    return redirect("/rep/plans")


@app.post("/rep/plans/<int:plan_id>/delete")
@rep_auth
def representative_plan_delete(plan_id):
    check()
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT name FROM representative_plans WHERE id=? AND representative_id=?",
            (plan_id, _rep_id()),
        ).fetchone()
        if not row:
            abort(404)
        conn.execute(
            "DELETE FROM representative_plans WHERE id=? AND representative_id=?",
            (plan_id, _rep_id()),
        )
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'representative',?,'plan_deleted','representative_plan',?,?)""",
            (_rep_id(), str(_rep_id()), str(plan_id), row["name"]),
        )
        conn.commit()
    flash("پلن به‌طور کامل حذف شد؛ سفارش‌ها و سوابق قبلی حفظ شدند.")
    return redirect("/rep/plans")


@app.get("/rep/payments")
@rep_auth
def representative_payments_page():
    with closing(db()) as conn:
        rows = conn.execute(
            "SELECT * FROM representative_payment_methods WHERE representative_id=? ORDER BY id DESC",
            (_rep_id(),),
        ).fetchall()
        ensure_rep_crypto_schema(conn)
        crypto_rows = list_rep_crypto_methods(conn, _rep_id())
    body = (
        '<section class="glass panel"><h3>افزودن کارت بانکی</h3>'
        '<p>پرداخت مشتریان ارجاع‌شده به شما مستقیماً به کارت فعال این بخش انجام می‌شود.</p>'
        '<form method="post" action="/rep/payments" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>عنوان روش</label><input class="field" name="label" maxlength="50" value="کارت بانکی"></div>'
        '<div><label>شماره کارت ۱۶ رقمی</label><input class="field" name="card_number" inputmode="numeric" maxlength="23" required></div>'
        '<div><label>نام صاحب کارت</label><input class="field" name="cardholder" maxlength="100" required></div>'
        '<div class="wide"><label>توضیحات پرداخت</label><textarea class="field" name="instructions" maxlength="500"></textarea></div>'
        '<div><button class="btn">ثبت کارت</button></div></form></section>'
        '<section class="glass panel"><h3>کارت‌های ثبت‌شده</h3>'
        '<table><tr><th>عنوان</th><th>شماره کارت</th><th>صاحب کارت</th><th>وضعیت</th><th>عملیات</th></tr>'
    )
    for row in rows:
        number = str(row["card_number"])
        masked = "**** **** **** " + number[-4:]
        body += (
            f'<tr><td>{escape(row["label"])}</td><td><code>{escape(masked)}</code></td>'
            f'<td>{escape(row["cardholder"])}</td><td>{"فعال" if row["active"] else "غیرفعال"}</td><td>'
            + (
                "روش فعال"
                if row["active"] else
                f'<form method="post" action="/rep/payments/{row["id"]}/activate">'
                f'<input type="hidden" name="_csrf" value="{token()}">'
                '<button class="btn">فعال‌کردن</button></form>'
            )
            + '</td></tr>'
        )
    body += (
        '</table></section>'
        '<section class="glass panel"><h3>افزودن کیف پول رمزارزی</h3>'
        '<p>بررسی خودکار زنجیره فعلاً برای Bitcoin و USDT روی شبکه TRC20 فعال است. پس از بررسی تراکنش، تأیید نهایی با نماینده یا مدیر خواهد بود.</p>'
        '<form method="post" action="/rep/crypto-payments" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>دارایی</label><select class="field" name="asset"><option value="USDT">USDT</option><option value="BTC">BTC</option></select></div>'
        '<div><label>شبکه</label><select class="field" name="network"><option value="TRC20">TRC20 (TRON)</option><option value="BITCOIN">Bitcoin Mainnet</option></select></div>'
        '<div><label>عنوان روش</label><input class="field" name="label" maxlength="60" placeholder="کیف پول اصلی"></div>'
        '<div><label>آدرس دریافت</label><input class="field" name="wallet_address" maxlength="200" required></div>'
        '<div><label>نرخ هر واحد به تومان</label><input class="field" name="toman_per_coin" inputmode="decimal" required></div>'
        '<div><label>تعداد تأیید لازم</label><input class="field" name="confirmations" type="number" min="1" max="10000" value="20" required></div>'
        '<p class="wide">اعشار به‌صورت خودکار بر اساس شبکه تنظیم می‌شود: USDT=۶ و BTC=۸.</p>'
        '<div><button class="btn">ثبت و فعال‌سازی کیف پول</button></div></form></section>'
        '<section class="glass panel"><h3>کیف پول‌های رمزارزی</h3>'
        '<table><tr><th>عنوان</th><th>ارز/شبکه</th><th>آدرس</th><th>نرخ تومان</th><th>تأیید لازم</th><th>وضعیت</th><th>عملیات</th></tr>'
    )
    for row in crypto_rows:
        address = str(row["wallet_address"])
        masked = address[:7] + "…" + address[-5:] if len(address) > 16 else address
        action_label = "غیرفعال‌کردن" if row["active"] else "فعال‌کردن"
        body += (
            f'<tr><td>{escape(row["label"])}</td><td>{escape(row["asset"])} / {escape(row["network"])}</td>'
            f'<td><code>{escape(masked)}</code></td><td>{escape(row["toman_per_coin"])}</td>'
            f'<td>{int(row["confirmations"])}</td><td>{"فعال" if row["active"] else "غیرفعال"}</td>'
            f'<td><form method="post" action="/rep/crypto-payments/{int(row["id"])}/toggle">'
            f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">{action_label}</button></form></td></tr>'
        )
    return _rep_page("روش‌های پرداخت من", body + "</table></section>")


@app.post("/rep/crypto-payments")
@rep_auth
def representative_crypto_method_add():
    check()
    asset = request.form.get("asset", "").strip().upper()
    network = request.form.get("network", "").strip().upper()
    address = request.form.get("wallet_address", "").strip()
    label = request.form.get("label", "").strip()
    rate = request.form.get("toman_per_coin", "").strip()
    try:
        confirmations = int(request.form.get("confirmations", "20"))
        decimals = 6 if asset == "USDT" else 8
        with closing(db()) as conn:
            ensure_rep_crypto_schema(conn)
            method_id = save_rep_crypto_method(
                conn, _rep_id(), label, asset, network, address, rate,
                decimals, confirmations
            )
            conn.execute(
                """INSERT INTO representative_audit
                (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
                VALUES(?,'representative',?,'crypto_method_added','crypto_method',?,?)""",
                (_rep_id(), str(_rep_id()), str(method_id), asset + "/" + network)
            )
            conn.commit()
        flash("کیف پول رمزارزی ثبت و فعال شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/rep/payments")


@app.post("/rep/crypto-payments/<int:method_id>/toggle")
@rep_auth
def representative_crypto_method_toggle(method_id):
    check()
    with closing(db()) as conn:
        ensure_rep_crypto_schema(conn)
        row = conn.execute(
            "SELECT id,label,active FROM representative_crypto_methods WHERE id=? AND representative_id=?",
            (method_id, _rep_id()),
        ).fetchone()
        if not row:
            abort(404)
        active = 0 if row["active"] else 1
        conn.execute(
            "UPDATE representative_crypto_methods SET active=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND representative_id=?",
            (active, method_id, _rep_id()),
        )
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'representative',?,?, 'crypto_method',?,?)""",
            (_rep_id(), str(_rep_id()), "crypto_method_activated" if active else "crypto_method_disabled",
             str(method_id), row["label"]),
        )
        conn.commit()
    flash("وضعیت کیف پول رمزارزی تغییر کرد.")
    return redirect("/rep/payments")


@app.post("/rep/payments")
@rep_auth
def representative_payment_add():
    check()
    label = " ".join(request.form.get("label", "کارت بانکی").split())[:50] or "کارت بانکی"
    digits = "".join(ch for ch in request.form.get("card_number", "") if ch.isdigit())
    cardholder = " ".join(request.form.get("cardholder", "").split())
    instructions = request.form.get("instructions", "").strip()
    if len(digits) != 16 or not 2 <= len(cardholder) <= 100 or len(instructions) > 500:
        flash("شماره کارت باید ۱۶ رقم و نام صاحب کارت معتبر باشد.")
        return redirect("/rep/payments")
    with closing(db()) as conn:
        current = conn.execute(
            "SELECT COUNT(*) FROM representative_payment_methods WHERE representative_id=? AND active=1",
            (_rep_id(),),
        ).fetchone()[0]
        cur = conn.execute(
            """INSERT INTO representative_payment_methods
            (representative_id,label,card_number,cardholder,instructions,active)
            VALUES(?,?,?,?,?,?)""",
            (_rep_id(), label, digits, cardholder, instructions, 0 if current else 1),
        )
        method_id = int(cur.lastrowid)
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'representative',?,'payment_method_added','payment_method',?,?)""",
            (_rep_id(), str(_rep_id()), str(method_id), label),
        )
        conn.commit()
    flash("روش پرداخت ثبت شد.")
    return redirect("/rep/payments")


@app.post("/rep/payments/<int:method_id>/activate")
@rep_auth
def representative_payment_activate(method_id):
    check()
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT id,label FROM representative_payment_methods WHERE id=? AND representative_id=?",
            (method_id, _rep_id()),
        ).fetchone()
        if not row:
            abort(404)
        conn.execute(
            "UPDATE representative_payment_methods SET active=0,updated_at=CURRENT_TIMESTAMP WHERE representative_id=?",
            (_rep_id(),),
        )
        conn.execute(
            "UPDATE representative_payment_methods SET active=1,updated_at=CURRENT_TIMESTAMP WHERE id=? AND representative_id=?",
            (method_id, _rep_id()),
        )
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'representative',?,'payment_method_activated','payment_method',?,?)""",
            (_rep_id(), str(_rep_id()), str(method_id), row["label"]),
        )
        conn.commit()
    flash("کارت فعال پرداخت تغییر کرد.")
    return redirect("/rep/payments")


@app.get("/rep/orders")
@rep_auth
def representative_orders():
    if not _can("orders.view"):
        abort(403)
    with closing(db()) as conn:
        ensure_rep_crypto_schema(conn)
        rows = conn.execute(
            """SELECT o.*,cp.status AS crypto_status FROM orders o
            LEFT JOIN representative_crypto_payments cp ON cp.order_id=o.id
            WHERE o.representative_id=? ORDER BY o.id DESC LIMIT 300""",
            (_rep_id(),),
        ).fetchall()
    body = '<section class="glass panel"><p>رسیدها را از همین صفحه باز کنید و سفارش‌های در انتظار بررسی را تأیید یا رد کنید.</p><table><tr><th>#</th><th>مشتری</th><th>نام کاربری</th><th>پروتکل</th><th>حجم</th><th>مدت</th><th>مبلغ</th><th>وضعیت</th><th>رسید</th><th>عملیات</th></tr>'
    for row in rows:
        order_type = row["order_type"] if "order_type" in row.keys() else "sale"
        rid=int(row["id"])
        receipt = (f'<a href="/rep/orders/{rid}/receipt" target="_blank" rel="noopener">'
                   f'<img src="/rep/orders/{rid}/receipt" alt="رسید سفارش {rid}" loading="lazy" '
                   'style="width:96px;height:72px;object-fit:cover;border-radius:9px;border:1px solid #6f91b5"></a>') if row["receipt_file_id"] else "—"
        status = str(row["status"])
        if row["crypto_status"] in ("submitted","verified"):
            status += " · رمزارز " + str(row["crypto_status"])
        actions = "—"
        if row["status"] == "review":
            actions = (
                f'<form method="post" action="/rep/orders/{rid}/approve" style="display:inline">'
                f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">{ "تأیید و افزایش حجم" if order_type == "topup" else "تأیید و ساخت اکانت" }</button></form> '
                f'<form method="post" action="/rep/orders/{rid}/reject" style="display:inline">'
                f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">رد رسید</button></form>'
            )
        elif row["status"] == "provisioning_unknown":
            actions = '<span class="pill">نیازمند بررسی دستی پنل؛ تأیید مجدد ممنوع</span>'
        body += (
            f'<tr><td>{rid}</td><td>{row["telegram_id"]}</td>'
            f'<td>{escape(str(row["username"]))}</td><td>{escape(order_display_label(row))}</td>'
            f'<td>{"نامحدود" if int(row["volume_gb"] or 0)==0 else str(row["volume_gb"])+" GB"}</td>'
            f'<td>{"—" if order_type == "topup" else str(row["months"]) + " ماه"}</td><td>{row["amount"]:,} تومان</td>'
            f'<td>{escape(status)}</td><td>{receipt}</td><td>{actions}</td></tr>'
        )
    return _rep_page("سفارش‌های نمایندگی", body + "</table></section>")


@app.get("/rep/orders/<int:order_id>/receipt")
@rep_auth
def representative_receipt(order_id):
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT receipt_file_id FROM orders WHERE id=? AND representative_id=?",
            (order_id, _rep_id()),
        ).fetchone()
    if not row or not row["receipt_file_id"]:
        abort(404)
    data = run_receipt_download(row["receipt_file_id"])
    from io import BytesIO
    from flask import send_file
    return send_file(BytesIO(data), mimetype="image/jpeg",
                     download_name=f"receipt-{order_id}", as_attachment=False)


@app.post("/rep/orders/<int:order_id>/approve")
@rep_auth
def representative_order_approve(order_id):
    check()
    if not _can("orders.view"):
        abort(403)
    with closing(db()) as conn:
        ensure_rep_crypto_schema(conn)
        row = conn.execute(
            "SELECT status,representative_id FROM orders WHERE id=? AND representative_id=?",
            (order_id, _rep_id()),
        ).fetchone()
        crypto = conn.execute(
            "SELECT status FROM representative_crypto_payments WHERE order_id=?",
            (order_id,),
        ).fetchone()
    if not row:
        abort(404)
    if row["status"] != "review":
        flash("این سفارش در وضعیت انتظار بررسی نیست یا قبلاً بررسی شده است.")
        return redirect("/rep/orders")
    if crypto and crypto["status"] != "verified":
        flash("پرداخت رمزارزی هنوز تأیید زنجیره‌ای معتبر ندارد.")
        return redirect("/rep/orders")
    try:
        result = run_approve_order(order_id)
        with closing(db()) as conn:
            conn.execute(
                """INSERT INTO representative_audit
                (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
                VALUES(?,'representative',?,'payment_approved_web','order',?,'تأیید از وب‌پنل نماینده')""",
                (_rep_id(), str(_rep_id()), str(order_id)),
            )
            conn.commit()
        flash(result)
    except Exception as exc:
        flash(str(exc)[:300])
    return redirect("/rep/orders")


@app.post("/rep/orders/<int:order_id>/reject")
@rep_auth
def representative_order_reject(order_id):
    check()
    if not _can("orders.view"):
        abort(403)
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT status,representative_id FROM orders WHERE id=? AND representative_id=?",
            (order_id, _rep_id()),
        ).fetchone()
    if not row:
        abort(404)
    if row["status"] != "review":
        flash("این سفارش در وضعیت انتظار بررسی نیست یا قبلاً بررسی شده است.")
        return redirect("/rep/orders")
    try:
        result = run_reject_order(order_id)
        with closing(db()) as conn:
            conn.execute(
                """INSERT INTO representative_audit
                (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
                VALUES(?,'representative',?,'payment_rejected_web','order',?,'رد از وب‌پنل نماینده')""",
                (_rep_id(), str(_rep_id()), str(order_id)),
            )
            conn.commit()
        flash(result)
    except Exception as exc:
        flash(str(exc)[:300])
    return redirect("/rep/orders")


@app.get("/rep/customers")
@rep_auth
def representative_customers():
    if not _can("customers.view"):
        abort(403)
    with closing(db()) as conn:
        rows = conn.execute(
            """SELECT u.telegram_id,u.username,u.first_seen,COUNT(a.id) account_count
            FROM users u LEFT JOIN accounts a
            ON a.telegram_id=u.telegram_id AND a.representative_id=u.representative_id
            WHERE u.representative_id=? GROUP BY u.telegram_id
            ORDER BY u.first_seen DESC LIMIT 300""",
            (_rep_id(),),
        ).fetchall()
    heads = ("شناسه تلگرام", "نام کاربری", "اشتراک‌ها", "اولین حضور")
    body = '<section class="glass panel"><table><tr>' + "".join(f"<th>{x}</th>" for x in heads) + "</tr>"
    for row in rows:
        body += f'<tr><td>{row["telegram_id"]}</td><td>{escape(str(row["username"]))}</td><td>{row["account_count"]}</td><td>{escape(str(row["first_seen"]))}</td></tr>'
    return _rep_page("مشتریان نمایندگی", body + "</table></section>")


@app.get("/rep/accounts")
@rep_auth
def representative_accounts():
    if not _can("accounts.view"):
        abort(403)
    with closing(db()) as conn:
        rows = conn.execute(
            "SELECT * FROM accounts WHERE representative_id=? ORDER BY id DESC LIMIT 300",
            (_rep_id(),),
        ).fetchall()
    body = (
        '<section class="glass panel"><h3>واردکردن حساب قدیمی از VPN-UI نمایندگی</h3>'
        '<p class="muted">تمام اکانت‌های قابل‌دسترسی از حساب VPN-UI نمایندگی شما نمایش داده می‌شوند.</p>'
        '<form method="post" action="/rep/accounts/import" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<input type="hidden" name="inbound_id" id="rep-legacy-client-inbound">'
        '<div class="wide"><label>جستجوی کاربر <span aria-hidden="true">🔎</span></label><input class="field" id="rep-legacy-client-search" type="search" placeholder="نام یا ایمیل کاربر را جستجو کنید..." disabled></div>'
        '<div class="wide"><label>انتخاب کاربر از فهرست VPN-UI</label><select class="field" id="rep-legacy-client-email" name="email" required disabled><option value="">در حال بارگذاری فهرست اکانت‌ها...</option></select><small id="rep-legacy-client-status" class="muted">فهرست همه کاربران پس از بارگذاری پنل نمایش داده می‌شود.</small></div>'
        '<div><label>Telegram ID مشتری شما</label><input class="field" name="telegram_id" type="text" placeholder="123456789 یا @username" required></div>'
        '<div><button class="btn">بررسی و واردکردن حساب</button></div></form>'
        '<p class="muted">برای پیدا کردن سریع‌تر، بخشی از ایمیل یا نام کاربر را جستجو کنید.</p>'
        '</section>'
        '<section class="glass panel"><table><tr><th>#</th><th>مشتری</th><th>نام کاربری</th><th>پروتکل</th><th>Inbound</th><th>حجم</th><th>وضعیت</th><th>انقضا</th><th>عملیات</th></tr>'
    )
    for row in rows:
        expiry = "بدون انقضا" if not row["expiry_ms"] else __import__("datetime").datetime.fromtimestamp(row["expiry_ms"]/1000).strftime("%Y-%m-%d %H:%M")
        actions = "—"
        if row["status"] != "deleted":
            action = "disable" if row["status"] == "active" else "enable"
            label = "غیرفعال‌سازی" if action == "disable" else "فعال‌سازی"
            actions = (
                f'<form method="post" action="/rep/accounts/{row["id"]}/{action}">'
                f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">{label}</button></form>'
            )
        link_form = (
            f'<form method="post" action="/rep/accounts/{row["id"]}/link" style="display:flex;gap:4px;min-width:190px">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            '<input class="field" name="telegram_id" type="text" placeholder="ID یا @username" required>'
            '<button class="btn">اتصال</button></form>'
        )
        body += (
            f'<tr><td>{row["id"]}</td><td>{row["telegram_id"]}</td>'
            f'<td>{escape(str(row["username"]))}</td><td>{escape(str(row["protocol"]))}</td>'
            f'<td>{row["inbound_id"]}</td><td>{row["volume_gb"]} GB</td>'
            f'<td>{escape(str(row["status"]))}</td><td>{expiry}</td><td>{actions}<br>{link_form}</td></tr>'
        )
    return _rep_page("اشتراک‌های نمایندگی", body + "</table></section>" + """<script>(function(){const f=document.querySelector('form[action="/rep/accounts/import"]');if(!f)return;const q=f.querySelector("#rep-legacy-client-search"),sel=f.querySelector("#rep-legacy-client-email"),ib=f.querySelector("#rep-legacy-client-inbound"),st=f.querySelector("#rep-legacy-client-status");let all=[];function filter(){const term=q.value.trim().toLowerCase();for(const o of sel.options)if(o.value)o.hidden=!!term&&!o.dataset.search.includes(term);const shown=Array.from(sel.options).filter(o=>o.value&&!o.hidden).length;st.textContent=all.length+" اکانت بارگذاری شد · "+shown+" نتیجه";}async function load(){sel.disabled=true;q.disabled=true;sel.innerHTML='<option value="">در حال دریافت همه اکانت‌ها...</option>';st.textContent="در حال دریافت کاربران از VPN-UI نمایندگی...";try{const r=await fetch("/rep/accounts/import/clients",{credentials:"same-origin"});const d=await r.json();if(!r.ok||!d.success)throw Error(d.error||"دریافت ناموفق بود");all=d.clients||[];sel.innerHTML='<option value="">انتخاب اکانت موردنظر</option>';for(const c of all){const o=document.createElement("option");o.value=c.email;o.textContent=c.label;o.dataset.search=(c.email+" "+c.label).toLowerCase();o.dataset.inbound=c.inbound_id;sel.appendChild(o);}sel.disabled=!all.length;q.disabled=!all.length;st.textContent=all.length?all.length+" اکانت از سرویس‌های حساب نمایندگی دریافت شد.":"اکانتی برای نمایش پیدا نشد.";}catch(e){sel.innerHTML='<option value="">خطا در دریافت فهرست</option>';st.textContent=e.message;}}sel.addEventListener("change",()=>{const o=sel.selectedOptions[0];ib.value=o?o.dataset.inbound||"":"";});q.addEventListener("input",filter);load();})();</script>""")


@app.get("/rep/accounts/import/clients")
@rep_auth
def representative_account_import_clients():
 if not _can("accounts.manage"): abort(403)
 client=None
 try:
  cfg=load_config()
  live=asyncio.run(list_representative_inbounds(cfg,_rep_id()))
  client=__import__("app.representative_panel",fromlist=["panel_for_representative"]).panel_for_representative(cfg,_rep_id())
  result=[]
  for row in live:
   inbound_id=int(row.get("id") or 0)
   if inbound_id<=0 or not row.get("enable"): continue
   settings=row.get("settings",{})
   if isinstance(settings,str):
    try: settings=json.loads(settings)
    except (TypeError,ValueError): settings={}
   items=settings.get("clients",[]) if isinstance(settings,dict) else []
   if not isinstance(items,list) or not items:
    detail=asyncio.run(client.get_inbound(inbound_id))
    settings=detail.get("settings",{})
    if isinstance(settings,str):
     try: settings=json.loads(settings)
     except (TypeError,ValueError): settings={}
    items=settings.get("clients",[]) if isinstance(settings,dict) else []
   protocol=protocol_display_label(normalize_protocol(row.get("protocol") or "unknown"))
   service=f'{protocol} · پورت {int(row.get("port") or 0)} · {str(row.get("remark") or "بدون نام")[:60]}'
   for item in items if isinstance(items,list) else []:
    if not isinstance(item,dict): continue
    email=str(item.get("email") or "").strip()
    if not email or len(email)>254: continue
    comment=str(item.get("comment") or "").strip()
    label=email+((" · "+comment) if comment and comment.casefold()!=email.casefold() else "")+" — "+service
    result.append({"email":email,"inbound_id":inbound_id,"label":label})
  return jsonify(success=True,clients=result)
 except Exception as exc:
  app.logger.exception("representative VPN-UI client list for account import failed")
  return jsonify(success=False,error=str(exc)[:240]),502
 finally:
  if client:
   try: asyncio.run(client.close())
   except Exception: pass

@app.post("/rep/accounts/import")
@rep_auth
def representative_account_import():
    check()
    if not _can("accounts.manage"):
        abort(403)
    client = None
    try:
        from .account_linking import import_existing_panel_account
        from .security import SecretBox
        cfg = load_config()
        inbound_id = int(request.form.get("inbound_id", "0"))
        telegram_id = request.form.get("telegram_id", "").strip()
        email = request.form.get("email", "").strip()
        from .representative_panel import panel_for_representative, list_representative_inbounds
        available = asyncio.run(list_representative_inbounds(cfg, _rep_id()))
        selected = next((x for x in available if int(x.get("id") or 0) == inbound_id), None)
        if not selected or not selected.get("enable"):
            raise ValueError("سرویس انتخاب‌شده در پنل نمایندگی پیدا نشد یا غیرفعال است؛ فهرست را تازه‌سازی کنید.")
        client = panel_for_representative(cfg, _rep_id())
        import asyncio
        message = asyncio.run(import_existing_panel_account(
            cfg.database_path, client, SecretBox(cfg.encryption_key),
            inbound_id, email, telegram_id, representative_id=_rep_id(),
            panel_id=None,
        ))
        flash(message)
    except Exception as exc:
        app.logger.exception("representative legacy VPN-UI account import failed")
        flash(str(exc)[:300])
    finally:
        if client:
            try:
                import asyncio
                asyncio.run(client.close())
            except Exception:
                pass
    return redirect("/rep/accounts")


@app.post("/rep/accounts/<int:account_id>/link")
@rep_auth
def representative_account_link(account_id):
    check()
    if not _can("accounts.manage"):
        abort(403)
    try:
        from .account_linking import link_existing_account, queue_pending_username_link
        telegram_id = request.form.get("telegram_id", "").strip()
        try:
            message = link_existing_account(
                str(dbpath()), account_id, telegram_id, representative_id=_rep_id()
            )
        except ValueError as link_error:
            if "هنوز در ربات شناخته نشده" not in str(link_error):
                raise
            message = queue_pending_username_link(
                str(dbpath()), account_id, telegram_id,
                representative_id=_rep_id(), actor_id=str(_rep_id())
            )
        flash(message)
    except Exception as exc:
        flash(str(exc)[:300])
    return redirect("/rep/accounts")


@app.post("/rep/accounts/<int:account_id>/<action>")
@rep_auth
def representative_account_action(account_id, action):
    check()
    if not _can("accounts.manage"):
        abort(403)
    if action not in ("enable", "disable", "delete"):
        abort(404)
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT id FROM accounts WHERE id=? AND representative_id=?",
            (account_id, _rep_id()),
        ).fetchone()
    if not row:
        abort(404)
    try:
        from .web_ops import run_account_action
        flash(run_account_action(account_id, action))
    except Exception as exc:
        app.logger.exception("representative account action failed")
        flash(str(exc)[:300])
    return redirect("/rep/accounts")


@app.get("/rep/password")
@rep_auth
def representative_password_page():
    body = (
        '<section class="glass panel"><form method="post" action="/rep/password">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<label>رمز فعلی</label><input class="field" type="password" name="current" required>'
        '<label>رمز جدید (حداقل ۱۲ نویسه)</label><input class="field" type="password" name="new" minlength="12" required>'
        '<button class="btn">تغییر رمز</button></form></section>'
    )
    return _rep_page("تغییر رمز عبور", body)


@app.post("/rep/password")
@rep_auth
def representative_password_change():
    check()
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT password_hash FROM representatives WHERE id=?", (_rep_id(),)
        ).fetchone()
        if not row or not verify_password(request.form.get("current", ""), row["password_hash"]):
            flash("رمز فعلی صحیح نیست.")
            return redirect("/rep/password")
        try:
            new_hash = hash_password(request.form.get("new", ""))
        except ValueError as exc:
            flash(str(exc))
            return redirect("/rep/password")
        conn.execute(
            "UPDATE representatives SET password_hash=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (new_hash, _rep_id()),
        )
        conn.commit()
    flash("رمز عبور تغییر کرد.")
    return redirect("/rep")


@app.get("/representatives/<int:rep_id>/payments")
@auth
def representative_admin_payments(rep_id):
    with closing(db()) as conn:
        rep = conn.execute(
            "SELECT display_name FROM representatives WHERE id=?", (rep_id,)
        ).fetchone()
        if not rep:
            abort(404)
        rows = conn.execute(
            "SELECT * FROM representative_payment_methods WHERE representative_id=? ORDER BY id DESC",
            (rep_id,),
        ).fetchall()
        ensure_rep_crypto_schema(conn)
        crypto_methods = list_rep_crypto_methods(conn, rep_id)
        crypto_payments = conn.execute(
            """SELECT p.*,o.username,o.amount AS order_amount,m.asset,m.network
            FROM representative_crypto_payments p JOIN orders o ON o.id=p.order_id
            JOIN representative_crypto_methods m ON m.id=p.method_id
            WHERE p.representative_id=? ORDER BY p.id DESC LIMIT 200""", (rep_id,)
        ).fetchall()
    body = '<section class="glass panel"><h3>روش‌های پرداخت · ' + escape(rep["display_name"]) + '</h3>'
    body += '<table><tr><th>عنوان</th><th>شماره کارت</th><th>صاحب کارت</th><th>توضیحات</th><th>وضعیت</th><th>عملیات</th></tr>'
    for row in rows:
        action = (
            f'<form method="post" action="/representatives/{rep_id}/payments/{row["id"]}/disable">'
            f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">غیرفعال‌کردن</button></form>'
            if row["active"] else "—"
        )
        body += (
            f'<tr><td>{escape(row["label"])}</td><td><code>{escape(row["card_number"])}</code></td>'
            f'<td>{escape(row["cardholder"])}</td><td>{escape(row["instructions"])}</td>'
            f'<td>{"فعال" if row["active"] else "غیرفعال"}</td><td>{action}</td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>کیف پول‌های رمزارزی نماینده</h3>'
    body += '<table><tr><th>عنوان</th><th>ارز/شبکه</th><th>آدرس دریافت</th><th>نرخ</th><th>تأیید لازم</th><th>وضعیت</th><th>عملیات</th></tr>'
    for row in crypto_methods:
        action = (
            f'<form method="post" action="/representatives/{rep_id}/crypto-payments/{row["id"]}/disable">'
            f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">غیرفعال‌کردن</button></form>'
            if row["active"] else "—"
        )
        body += (
            f'<tr><td>{escape(row["label"])}</td><td>{escape(row["asset"])} / {escape(row["network"])}</td>'
            f'<td><code>{escape(row["wallet_address"])}</code></td><td>{escape(row["toman_per_coin"])}</td>'
            f'<td>{int(row["confirmations"])}</td><td>{"فعال" if row["active"] else "غیرفعال"}</td><td>{action}</td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>پرداخت‌های رمزارزی و وضعیت بررسی</h3>'
    body += '<table><tr><th>سفارش</th><th>مشتری</th><th>مبلغ تومان</th><th>ارز/شبکه</th><th>TXID</th><th>مقدار دریافت‌شده</th><th>تأییدها</th><th>وضعیت</th><th>بررسی‌کننده</th></tr>'
    for row in crypto_payments:
        body += (
            f'<tr><td>#{int(row["order_id"])}</td><td>{escape(row["username"])}</td>'
            f'<td>{int(row["order_amount"]):,}</td><td>{escape(row["asset"])} / {escape(row["network"])}</td><td><code>{escape(row["txid"])}</code></td>'
            f'<td>{escape(row["verified_amount"])}</td><td>{int(row["confirmations"])}</td>'
            f'<td>{escape(row["status"])}</td><td>{escape(row["reviewed_by"] or "—")}</td></tr>'
        )
    return page("روش‌های پرداخت نماینده", body + "</table></section>")


@app.post("/representatives/<int:rep_id>/crypto-payments/<int:method_id>/disable")
@auth
def representative_admin_crypto_payment_disable(rep_id, method_id):
    check()
    with closing(db()) as conn:
        ensure_rep_crypto_schema(conn)
        row = conn.execute(
            "SELECT id,label FROM representative_crypto_methods WHERE id=? AND representative_id=?",
            (method_id, rep_id),
        ).fetchone()
        if not row:
            abort(404)
        conn.execute(
            "UPDATE representative_crypto_methods SET active=0,updated_at=CURRENT_TIMESTAMP WHERE id=? AND representative_id=?",
            (method_id, rep_id),
        )
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'admin',?,'crypto_method_disabled','crypto_method',?,?)""",
            (rep_id, str(session.get("user", "admin")), str(method_id), row["label"]),
        )
        conn.commit()
    flash("کیف پول رمزارزی نماینده غیرفعال شد.")
    return redirect(f"/representatives/{rep_id}/payments")


@app.post("/representatives/<int:rep_id>/payments/<int:method_id>/disable")
@auth
def representative_admin_payment_disable(rep_id, method_id):
    check()
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT id,label FROM representative_payment_methods WHERE id=? AND representative_id=?",
            (method_id, rep_id),
        ).fetchone()
        if not row:
            abort(404)
        conn.execute(
            "UPDATE representative_payment_methods SET active=0,updated_at=CURRENT_TIMESTAMP WHERE id=? AND representative_id=?",
            (method_id, rep_id),
        )
        conn.execute(
            """INSERT INTO representative_audit
            (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
            VALUES(?,'admin',?,'payment_method_disabled','payment_method',?,?)""",
            (rep_id, str(session.get("user", "admin")), str(method_id), row["label"]),
        )
        conn.commit()
    flash("روش پرداخت نماینده غیرفعال شد.")
    return redirect(f"/representatives/{rep_id}/payments")


@app.get("/representatives/<int:rep_id>/settings")
@auth
def representative_settings(rep_id):
    with closing(db()) as conn:
        ensure_schema(conn)
        row = conn.execute("SELECT * FROM representatives WHERE id=?", (rep_id,)).fetchone()
    if not row:
        abort(404)
    import json
    try:
        protocols = ", ".join(json.loads(row["allowed_protocols_json"] or "[]"))
    except (TypeError, ValueError):
        protocols = ""
    try:
        selected_inbounds = {int(x) for x in json.loads(row["allowed_inbounds_json"] or "[]")}
    except (TypeError, ValueError):
        selected_inbounds = set()
    inbound_error = None
    try:
        live_inbounds = fetch_live_inbounds() or []
    except Exception:
        app.logger.exception("could not load live Inbounds for representative settings")
        live_inbounds = []
        inbound_error = "دریافت فهرست Inboundها از VPN-UI ناموفق بود؛ اتصال پنل را بررسی کنید."
    inbound_choices = []
    seen_inbound_ids = set()
    for inbound in live_inbounds:
        try:
            inbound_id = int(inbound.get("id"))
        except (TypeError, ValueError):
            continue
        if inbound_id <= 0 or inbound_id in seen_inbound_ids:
            continue
        seen_inbound_ids.add(inbound_id)
        protocol = str(inbound.get("protocol") or "unknown").upper()
        remark = str(inbound.get("remark") or inbound.get("tag") or "").strip()
        port = inbound.get("port")
        details = " · ".join(x for x in (protocol, str(port) if port else "", remark) if x)
        checked_attr = "checked" if inbound_id in selected_inbounds else ""
        inbound_choices.append(
            f'<label style="display:flex;align-items:center;gap:9px;padding:8px 10px;'
            f'border:1px solid #ffffff22;border-radius:10px;margin:5px 0">'
            f'<input type="checkbox" name="inbounds" value="{inbound_id}" {checked_attr}>'
            f'<span>#{inbound_id} · {escape(details or "Inbound")}</span></label>'
        )
    stale_ids = sorted(selected_inbounds - seen_inbound_ids)
    for inbound_id in stale_ids:
        inbound_choices.append(
            f'<label style="display:flex;align-items:center;gap:9px;padding:8px 10px;'
            f'border:1px solid #d9770622;border-radius:10px;margin:5px 0">'
            f'<input type="checkbox" name="inbounds" value="{inbound_id}" checked>'
            f'<span>#{inbound_id} · در VPN-UI فعلی پیدا نشد؛ برای حذف، تیک را بردارید</span></label>'
        )
    inbound_picker = "".join(inbound_choices) or '<p class="muted">هیچ Inboundی از VPN-UI دریافت نشد.</p>'
    try:
        permissions = json.loads(row["permissions_json"] or "{}")
    except (TypeError, ValueError):
        permissions = {}
    try:
        price_rules = json.loads(row["price_rules_json"] or "{}")
    except (TypeError, ValueError):
        price_rules = {}
    def checked(key):
        return "checked" if permissions.get(key, True) else ""
    fields = [
        ("حداکثر مشتری", "max_customers", row["max_customers"]),
        ("حداکثر اشتراک فعال", "max_active_accounts", row["max_active_accounts"]),
        ("سقف فروش روزانه (تعداد)", "daily_sales_limit", row["daily_sales_limit"]),
        ("سقف فروش ماهانه (تعداد)", "monthly_sales_limit", row["monthly_sales_limit"]),
        ("سقف مبلغ فروش روزانه (تومان)", "daily_sales_amount_limit", row["daily_sales_amount_limit"]),
        ("سقف مبلغ فروش ماهانه (تومان)", "monthly_sales_amount_limit", row["monthly_sales_amount_limit"]),
        ("حداکثر سفارش‌های در انتظار", "max_pending_orders", row["max_pending_orders"]),
        ("حداکثر مبلغ هر سفارش (تومان)", "max_order_amount", row["max_order_amount"]),
        ("سقف کل تعداد اکانت‌های فروخته‌شده", "max_total_accounts", row["max_total_accounts"]),
        ("سقف کل حجم فروش (GB)", "max_total_volume_gb", row["max_total_volume_gb"]),
        ("سقف حجم فروش روزانه (GB)", "daily_volume_limit_gb", row["daily_volume_limit_gb"]),
        ("سقف حجم فروش ماهانه (GB)", "monthly_volume_limit_gb", row["monthly_volume_limit_gb"]),
        ("سقف مصرف واقعی همه اکانت‌ها (GB)", "max_actual_usage_gb", row["max_actual_usage_gb"]),
        ("سقف اعتبار باز (تومان؛ صفر = نامحدود)", "credit_limit", row["credit_limit"]),
        ("درصد کمیسیون نماینده (۰ تا ۵۰)", "commission_percent", row["commission_percent"]),
    ]
    body = '<section class="glass panel"><form method="post" class="form-grid">'
    body += f'<input type="hidden" name="_csrf" value="{token()}">'
    body += f'<div><label>پروتکل‌های مجاز (خالی = همه)</label><input class="field" name="protocols" value="{escape(protocols, quote=True)}"></div>'
    body += '<div class="wide"><label>Inboundهای مجاز (خالی = همه Inboundها)</label>'
    body += '<p class="muted">از فهرست واقعی VPN-UI انتخاب کن؛ امکان انتخاب چند Inbound وجود دارد.</p>'
    if inbound_error:
        body += f'<p class="flash">{escape(inbound_error)}</p>'
    body += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:6px">'
    body += inbound_picker
    body += '</div></div>'
    body += f'<div><label>درصد افزایش قیمت (۰ تا ۵۰۰)</label><input class="field" type="number" min="0" max="500" step="0.1" name="markup_percent" value="{price_rules.get("markup_percent", 0)}"></div>'
    body += f'<div><label>درصد تخفیف (۰ تا ۱۰۰)</label><input class="field" type="number" min="0" max="100" step="0.1" name="discount_percent" value="{price_rules.get("discount_percent", 0)}"></div>'
    for label, key, value in fields:
        body += f'<div><label>{label}</label><input class="field" type="number" name="{key}" min="0" value="{"" if value is None else value}"></div>'
    body += '<div class="wide"><label>دسترسی‌ها</label>'
    for key, label in (
        ("sales", "ثبت فروش"), ("orders.view", "مشاهده سفارش‌ها"),
        ("customers.view", "مشاهده مشتریان"), ("accounts.view", "مشاهده اشتراک‌ها"),
        ("accounts.manage", "مدیریت اشتراک‌های خود"),
        ("finance.view", "مشاهده گردش مالی و کیف پول"),
        ("finance.request", "درخواست تسویه کیف پول"),
        ("performance.view", "مشاهده گزارش عملکرد فروش"),
    ):
        body += f'<label style="display:inline-flex;gap:8px;margin:8px 18px 8px 0"><input type="checkbox" name="perm_{key}" value="1" {checked(key)}>{label}</label>'
    body += '</div><div><button class="btn">ذخیره محدودیت‌ها و دسترسی‌ها</button></div></form></section>'
    return page("تنظیمات نماینده · " + escape(row["display_name"]), body)


@app.post("/representatives/<int:rep_id>/settings")
@auth
def representative_settings_save(rep_id):
    check()
    import json
    def optional_int(key, maximum=10**12):
        raw = request.form.get(key, "").strip()
        if not raw:
            return None
        value = int(raw)
        if value < 0 or value > maximum:
            raise ValueError("مقدار محدودیت خارج از محدوده است.")
        return value
    try:
        protocols = [x.strip().lower() for x in request.form.get("protocols", "").split(",") if x.strip()]
        raw_inbounds = request.form.getlist("inbounds")
        inbounds = sorted({int(x) for x in raw_inbounds if str(x).strip()})
        if any(x <= 0 for x in inbounds):
            raise ValueError("شناسه Inbound باید عدد مثبت باشد.")
        if inbounds:
            live_rows = fetch_live_inbounds() or []
            live_ids = set()
            for item in live_rows:
                try:
                    live_id = int(item.get("id"))
                except (TypeError, ValueError):
                    continue
                if live_id > 0:
                    live_ids.add(live_id)
            missing_ids = sorted(set(inbounds) - live_ids)
            if missing_ids:
                raise ValueError(
                    "این Inboundها دیگر در VPN-UI وجود ندارند؛ تیک آن‌ها را بردارید: "
                    + ", ".join(str(x) for x in missing_ids)
                )
        permissions = {key: request.form.get("perm_" + key) == "1" for key in (
            "sales", "orders.view", "customers.view", "accounts.view", "accounts.manage",
            "finance.view", "finance.request", "performance.view"
        )}
        markup = float(request.form.get("markup_percent", "0") or 0)
        discount = float(request.form.get("discount_percent", "0") or 0)
        commission = float(request.form.get("commission_percent", "0") or 0)
        if not 0 <= markup <= 500 or not 0 <= discount <= 100:
            raise ValueError("درصد افزایش یا تخفیف نامعتبر است.")
        if not 0 <= commission <= 50:
            raise ValueError("درصد کمیسیون باید بین صفر تا ۵۰ باشد.")
        with closing(db()) as conn:
            existing_rules_row = conn.execute(
                "SELECT price_rules_json FROM representatives WHERE id=?", (rep_id,)
            ).fetchone()
        try:
            price_rules = json.loads(existing_rules_row["price_rules_json"] or "{}") if existing_rules_row else {}
        except (TypeError, ValueError):
            price_rules = {}
        price_rules.update({"markup_percent": markup, "discount_percent": discount})
        price_rules_json = json.dumps(price_rules, ensure_ascii=False)
        values = (
            json.dumps(permissions, ensure_ascii=False),
            price_rules_json,
            json.dumps(protocols),
            json.dumps(inbounds),
            optional_int("max_customers", 10**9),
            optional_int("max_active_accounts", 10**9),
            optional_int("daily_sales_limit", 10**9),
            optional_int("monthly_sales_limit", 10**9),
            optional_int("daily_sales_amount_limit"),
            optional_int("monthly_sales_amount_limit"),
            optional_int("max_pending_orders", 10**9),
            optional_int("max_order_amount"),
            optional_int("max_total_accounts", 10**9),
            optional_int("max_total_volume_gb", 10**12),
            optional_int("daily_volume_limit_gb", 10**12),
            optional_int("monthly_volume_limit_gb", 10**12),
            optional_int("max_actual_usage_gb", 10**12),
            optional_int("credit_limit"),
            float(request.form.get("commission_percent", "0") or 0),
            rep_id,
        )
        with closing(db()) as conn:
            cur = conn.execute(
                """UPDATE representatives SET permissions_json=?,price_rules_json=?,allowed_protocols_json=?,
                allowed_inbounds_json=?,max_customers=?,max_active_accounts=?,daily_sales_limit=?,
                monthly_sales_limit=?,daily_sales_amount_limit=?,monthly_sales_amount_limit=?,
                max_pending_orders=?,max_order_amount=?,max_total_accounts=?,max_total_volume_gb=?,
                daily_volume_limit_gb=?,monthly_volume_limit_gb=?,max_actual_usage_gb=?,credit_limit=COALESCE(?,credit_limit),
                commission_percent=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                values,
            )
            conn.commit()
            if cur.rowcount != 1:
                abort(404)
        flash("محدودیت‌ها و دسترسی‌های نماینده ذخیره شد.")
    except (ValueError, TypeError) as exc:
        flash(str(exc)[:250] or "مقادیر نامعتبر است.")
    return redirect(f"/representatives/{rep_id}/settings")




@app.get("/representatives/<int:rep_id>/finance")
@auth
def representative_finance_admin(rep_id):
    with closing(db()) as conn:
        ensure_schema(conn)
        ensure_finance_schema(conn)
        rep = conn.execute(
            "SELECT id,display_name,commission_percent FROM representatives WHERE id=?",
            (rep_id,),
        ).fetchone()
        if not rep:
            abort(404)
        balance = wallet_balance(conn, rep_id)
        available = available_balance(conn, rep_id)
        ledger = conn.execute(
            "SELECT * FROM representative_finance_ledger WHERE representative_id=? ORDER BY id DESC LIMIT 200",
            (rep_id,),
        ).fetchall()
        requests = conn.execute(
            "SELECT * FROM representative_settlements WHERE representative_id=? ORDER BY id DESC LIMIT 100",
            (rep_id,),
        ).fetchall()
    body = (
        f'<section class="grid"><article class="glass stat"><small>موجودی کیف پول</small><strong>{balance:,} تومان</strong></article>'
        f'<article class="glass stat"><small>قابل تسویه</small><strong>{available:,} تومان</strong></article>'
        f'<article class="glass stat"><small>کمیسیون</small><strong>{float(rep["commission_percent"] or 0):g}%</strong></article></section>'
        '<section class="glass panel"><h3>ثبت افزایش یا کاهش موجودی</h3>'
        f'<form method="post" action="/representatives/{rep_id}/finance/adjust" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>مبلغ (مثبت برای افزایش، منفی برای کاهش)</label><input class="field" type="number" name="amount" required></div>'
        '<div><label>شرح تراکنش</label><input class="field" name="description" maxlength="300" required></div>'
        '<div><button class="btn">ثبت تراکنش</button></div></form></section>'
        '<section class="glass panel"><h3>درخواست‌های تسویه</h3><table><tr><th>#</th><th>مبلغ</th><th>وضعیت</th><th>یادداشت نماینده</th><th>عملیات</th></tr>'
    )
    for item in requests:
        action = "—"
        if item["status"] == "pending":
            action = (
                f'<form method="post" action="/representatives/settlements/{item["id"]}/approve" style="display:inline">'
                f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">تأیید و تسویه</button></form> '
                f'<form method="post" action="/representatives/settlements/{item["id"]}/reject" style="display:inline">'
                f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">رد</button></form>'
            )
        body += (
            f'<tr><td>{item["id"]}</td><td>{item["amount"]:,}</td>'
            f'<td>{escape(item["status"])}</td><td>{escape(item["note"])}</td><td>{action}</td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>گردش مالی</h3><table><tr><th>زمان</th><th>نوع</th><th>مبلغ</th><th>شرح</th></tr>'
    for item in ledger:
        body += (
            f'<tr><td>{escape(item["created_at"])}</td><td>{escape(item["entry_type"])}</td>'
            f'<td>{item["amount"]:,}</td><td>{escape(item["description"])}</td></tr>'
        )
    body += '</table></section>'
    return page("کیف پول نماینده · " + escape(rep["display_name"]), body)


@app.post("/representatives/<int:rep_id>/finance/adjust")
@auth
def representative_finance_adjust(rep_id):
    check()
    try:
        amount = int(request.form.get("amount", "0"))
        description = request.form.get("description", "")
        with closing(db()) as conn:
            ensure_schema(conn)
            adjust_wallet(conn, rep_id, amount, description, str(session.get("user", "admin")))
            conn.execute(
                """INSERT INTO representative_audit(representative_id,actor_type,actor_id,action,
                entity_type,entity_id,detail) VALUES(?, 'admin', ?, 'wallet.adjust',
                'representative', ?, ?)""",
                (rep_id, str(session.get("user", "admin")), str(rep_id), description[:300]),
            )
            conn.commit()
        flash("تراکنش کیف پول ثبت شد.")
    except (ValueError, TypeError) as exc:
        flash(str(exc)[:250])
    return redirect(f"/representatives/{rep_id}/finance")


@app.post("/representatives/settlements/<int:settlement_id>/<action>")
@auth
def representative_settlement_process(settlement_id, action):
    check()
    if action not in ("approve", "reject"):
        abort(404)
    try:
        with closing(db()) as conn:
            ensure_schema(conn)
            process_settlement(
                conn, settlement_id, action == "approve",
                str(session.get("user", "admin")),
                request.form.get("admin_note", ""),
            )
            settled = conn.execute(
                "SELECT representative_id,amount,status FROM representative_settlements WHERE id=?",
                (settlement_id,),
            ).fetchone()
            if settled:
                conn.execute(
                    """INSERT INTO representative_audit(representative_id,actor_type,actor_id,action,
                    entity_type,entity_id,detail) VALUES(?, 'admin', ?, 'settlement.' || ?,
                    'settlement', ?, ?)""",
                    (settled["representative_id"], str(session.get("user", "admin")),
                     settled["status"], str(settlement_id), str(settled["amount"])),
                )
                conn.commit()
        flash("درخواست تسویه بررسی شد.")
    except ValueError as exc:
        flash(str(exc)[:250])
    return redirect("/representatives")


@app.get("/rep/finance")
@rep_auth
def representative_finance_page():
    if not _can("finance.view"):
        abort(403)
    rid = _rep_id()
    with closing(db()) as conn:
        ensure_schema(conn)
        balance = wallet_balance(conn, rid)
        available = available_balance(conn, rid)
        ledger = conn.execute(
            "SELECT * FROM representative_finance_ledger WHERE representative_id=? ORDER BY id DESC LIMIT 100",
            (rid,),
        ).fetchall()
        requests = conn.execute(
            "SELECT * FROM representative_settlements WHERE representative_id=? ORDER BY id DESC LIMIT 50",
            (rid,),
        ).fetchall()
    body = (
        f'<section class="grid"><article class="glass stat"><small>موجودی کیف پول</small><strong>{balance:,} تومان</strong></article>'
        f'<article class="glass stat"><small>قابل تسویه</small><strong>{available:,} تومان</strong></article></section>'
    )
    if _can("finance.request"):
        body += (
            '<section class="glass panel"><h3>درخواست تسویه</h3>'
            '<form method="post" action="/rep/finance/request" class="form-grid">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            '<div><label>مبلغ به تومان</label><input class="field" type="number" name="amount" min="1" required></div>'
            '<div><label>یادداشت (اختیاری)</label><input class="field" name="note" maxlength="500"></div>'
            '<div><button class="btn">ارسال درخواست تسویه</button></div></form></section>'
        )
    body += '<section class="glass panel"><h3>درخواست‌های تسویه من</h3><table><tr><th>#</th><th>مبلغ</th><th>وضعیت</th><th>تاریخ</th></tr>'
    for item in requests:
        body += (
            f'<tr><td>{item["id"]}</td><td>{item["amount"]:,}</td>'
            f'<td>{escape(item["status"])}</td><td>{escape(item["created_at"])}</td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>گردش کیف پول</h3><table><tr><th>زمان</th><th>نوع</th><th>مبلغ</th><th>شرح</th></tr>'
    for item in ledger:
        body += (
            f'<tr><td>{escape(item["created_at"])}</td><td>{escape(item["entry_type"])}</td>'
            f'<td>{item["amount"]:,}</td><td>{escape(item["description"])}</td></tr>'
        )
    body += '</table></section>'
    return _rep_page("کیف پول و تسویه", body)


@app.post("/rep/finance/request")
@rep_auth
def representative_finance_request():
    check()
    if not _can("finance.request"):
        abort(403)
    try:
        amount = int(request.form.get("amount", "0"))
        with closing(db()) as conn:
            ensure_schema(conn)
            request_settlement(conn, _rep_id(), amount, request.form.get("note", ""))
        flash("درخواست تسویه برای بررسی مدیر ارسال شد.")
    except (ValueError, TypeError) as exc:
        flash(str(exc)[:250])
    return redirect("/rep/finance")




@app.get("/representatives/<int:rep_id>/price-book")
@auth
def representative_price_book(rep_id):
    with closing(db()) as conn:
        ensure_schema(conn)
        ensure_plan_catalog_schema(conn)
        rep = conn.execute(
            "SELECT id,display_name FROM representatives WHERE id=?", (rep_id,)
        ).fetchone()
        if not rep:
            abort(404)
        rules = conn.execute(
            "SELECT * FROM representative_price_rules WHERE representative_id=? ORDER BY scope_type,scope_key",
            (rep_id,),
        ).fetchall()
        plans = conn.execute(
            "SELECT p.code,p.protocol,p.volume_gb,p.months FROM plans p WHERE "
            + manager_plan_catalog_filter("p") + " ORDER BY p.code LIMIT 500"
        ).fetchall()
    plan_codes = ", ".join(row["code"] for row in plans)
    plan_options = "".join(
        '<option value="' + escape(row["code"], quote=True) + '">'
        for row in plans
    )
    body = (
        '<section class="glass panel"><h3>افزودن یا به‌روزرسانی قیمت اختصاصی</h3>'
        f'<form method="post" action="/representatives/{rep_id}/price-book" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>نوع قانون</label><select class="field" name="scope_type">'
        '<option value="plan">پلن مشخص</option><option value="inbound">Inbound</option>'
        '<option value="protocol">پروتکل</option></select></div>'
        f'<div><label>کد پلن / شناسه Inbound / پروتکل</label><input class="field" name="scope_key" list="rep-plan-codes" maxlength="80" required>'
        f'<datalist id="rep-plan-codes">{plan_options}</datalist></div>'
        '<div><label>قیمت نهایی به تومان</label><input class="field" type="number" name="price" min="1" max="1000000000000" required></div>'
        '<div><button class="btn">ذخیره قیمت اختصاصی</button></div></form>'
        '<p class="muted">اولویت اعمال: پلن مشخص، سپس Inbound، سپس پروتکل. اگر قانون اختصاصی وجود نداشته باشد، درصد افزایش/تخفیف عمومی نماینده اعمال می‌شود.</p>'
        f'<p class="muted">پلن‌های موجود: {escape(plan_codes or "هنوز پلنی تعریف نشده است.")}</p></section>'
        '<section class="glass panel"><h3>قیمت‌نامه فعال نماینده</h3>'
        '<table><tr><th>نوع</th><th>محدوده</th><th>قیمت (تومان)</th><th>وضعیت</th><th>عملیات</th></tr>'
    )
    labels = {"plan": "پلن", "inbound": "Inbound", "protocol": "پروتکل"}
    for rule in rules:
        body += (
            f'<tr><td>{labels.get(rule["scope_type"], escape(rule["scope_type"]))}</td>'
            f'<td>{escape(rule["scope_key"])}</td><td>{int(rule["price"]):,}</td>'
            f'<td>{"فعال" if rule["enabled"] else "غیرفعال"}</td><td>'
            f'<form method="post" action="/representatives/{rep_id}/price-book/{rule["id"]}/delete">'
            f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">حذف</button></form></td></tr>'
        )
    if not rules:
        body += '<tr><td colspan="5">قیمت اختصاصی ثبت نشده است.</td></tr>'
    body += '</table></section>'
    return page("قیمت‌نامه اختصاصی · " + escape(rep["display_name"]), body)


@app.post("/representatives/<int:rep_id>/price-book")
@auth
def representative_price_book_save(rep_id):
    check()
    scope_type = request.form.get("scope_type", "").strip().lower()
    scope_key = request.form.get("scope_key", "").strip()
    try:
        price = int(request.form.get("price", "0"))
        if scope_type not in ("plan", "inbound", "protocol"):
            raise ValueError("نوع قیمت‌گذاری نامعتبر است.")
        if not scope_key or len(scope_key) > 80 or not 1 <= price <= 10**12:
            raise ValueError("محدوده یا مبلغ قیمت اختصاصی نامعتبر است.")
        with closing(db()) as conn:
            ensure_schema(conn)
            ensure_plan_catalog_schema(conn)
            if not conn.execute("SELECT 1 FROM representatives WHERE id=?", (rep_id,)).fetchone():
                abort(404)
            if scope_type == "plan":
                if not conn.execute(
                    "SELECT 1 FROM plans p WHERE p.code=? AND " + manager_plan_catalog_filter("p"),
                    (scope_key,),
                ).fetchone():
                    raise ValueError("کد پلن در کاتالوگ مدیر پیدا نشد.")
            elif scope_type == "protocol":
                from .protocols import SUPPORTED_PROTOCOLS
                scope_key = scope_key.lower()
                if scope_key not in SUPPORTED_PROTOCOLS:
                    raise ValueError("پروتکل پشتیبانی‌نشده است.")
            else:
                if not scope_key.isdigit() or int(scope_key) <= 0:
                    raise ValueError("شناسه Inbound باید عدد مثبت باشد.")
                live = fetch_live_inbounds() or []
                live_ids = {int(x["id"]) for x in live if str(x.get("id", "")).isdigit()}
                if int(scope_key) not in live_ids:
                    raise ValueError("Inbound انتخاب‌شده در VPN-UI فعلی پیدا نشد.")
                scope_key = str(int(scope_key))
            conn.execute("""
                INSERT INTO representative_price_rules
                (representative_id,scope_type,scope_key,price,enabled)
                VALUES(?,?,?,?,1)
                ON CONFLICT(representative_id,scope_type,scope_key) DO UPDATE SET
                    price=excluded.price,enabled=1,updated_at=CURRENT_TIMESTAMP
            """, (rep_id, scope_type, scope_key, price))
            conn.execute(
                """INSERT INTO representative_audit(representative_id,actor_type,actor_id,action,
                entity_type,entity_id,detail) VALUES(?, 'admin', ?, 'price_rule.save',
                'price_rule', ?, ?)""",
                (rep_id, str(session.get("user", "admin")), scope_key, f"{scope_type}:{price}"),
            )
            conn.commit()
        flash("قیمت اختصاصی ذخیره شد.")
    except (ValueError, TypeError) as exc:
        flash(str(exc)[:250])
    return redirect(f"/representatives/{rep_id}/price-book")


@app.post("/representatives/<int:rep_id>/price-book/<int:rule_id>/delete")
@auth
def representative_price_book_delete(rep_id, rule_id):
    check()
    with closing(db()) as conn:
        ensure_schema(conn)
        cur = conn.execute(
            "DELETE FROM representative_price_rules WHERE id=? AND representative_id=?",
            (rule_id, rep_id),
        )
        if cur.rowcount != 1:
            abort(404)
        conn.execute(
            """INSERT INTO representative_audit(representative_id,actor_type,actor_id,action,
            entity_type,entity_id,detail) VALUES(?, 'admin', ?, 'price_rule.delete',
            'price_rule', ?, '')""",
            (rep_id, str(session.get("user", "admin")), str(rule_id)),
        )
        conn.commit()
    flash("قیمت اختصاصی حذف شد.")
    return redirect(f"/representatives/{rep_id}/price-book")


def _representative_performance_body(rep_id):
    with closing(db()) as conn:
        ensure_schema(conn)
        rep = conn.execute(
            "SELECT id,display_name FROM representatives WHERE id=?", (rep_id,)
        ).fetchone()
        if not rep:
            abort(404)
        metrics = conn.execute("""
            SELECT COUNT(*) orders,
                   SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END) paid_orders,
                   COALESCE(SUM(CASE WHEN status='paid' THEN amount ELSE 0 END),0) revenue,
                   COALESCE(SUM(CASE WHEN status IN ('awaiting_receipt','review','processing','provisioning_unknown') THEN amount ELSE 0 END),0) pending_amount
            FROM orders WHERE representative_id=?
        """, (rep_id,)).fetchone()
        customers = conn.execute(
            "SELECT COUNT(*) FROM users WHERE representative_id=?", (rep_id,)
        ).fetchone()[0]
        active_accounts = conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE representative_id=? AND status='active'",
            (rep_id,),
        ).fetchone()[0]
        commissions = conn.execute("""
            SELECT COALESCE(SUM(amount),0) FROM representative_finance_ledger
            WHERE representative_id=? AND entry_type='commission'
        """, (rep_id,)).fetchone()[0]
        settlements = conn.execute("""
            SELECT COALESCE(SUM(amount),0) FROM representative_settlements
            WHERE representative_id=? AND status='paid'
        """, (rep_id,)).fetchone()[0]
        daily = conn.execute("""
            SELECT date(created_at) day,COUNT(*) orders,
                   COALESCE(SUM(CASE WHEN status='paid' THEN amount ELSE 0 END),0) revenue
            FROM orders WHERE representative_id=? AND date(created_at)>=date('now','-29 days')
            GROUP BY date(created_at) ORDER BY day DESC
        """, (rep_id,)).fetchall()
        balance = wallet_balance(conn, rep_id)
    body = (
        '<section class="grid">'
        f'<article class="glass stat"><small>فروش قطعی</small><strong>{int(metrics["revenue"] or 0):,} تومان</strong></article>'
        f'<article class="glass stat"><small>سفارش موفق</small><strong>{int(metrics["paid_orders"] or 0)}</strong></article>'
        f'<article class="glass stat"><small>کل مشتریان</small><strong>{customers}</strong></article>'
        f'<article class="glass stat"><small>اشتراک فعال</small><strong>{active_accounts}</strong></article>'
        f'<article class="glass stat"><small>کمیسیون ثبت‌شده</small><strong>{int(commissions or 0):,} تومان</strong></article>'
        f'<article class="glass stat"><small>تسویه انجام‌شده</small><strong>{int(settlements or 0):,} تومان</strong></article>'
        f'<article class="glass stat"><small>موجودی کیف پول</small><strong>{balance:,} تومان</strong></article>'
        f'<article class="glass stat"><small>سفارش‌های باز</small><strong>{int(metrics["pending_amount"] or 0):,} تومان</strong></article>'
        '</section><section class="glass panel"><h3>عملکرد روزانه ۳۰ روز اخیر</h3>'
        '<table><tr><th>روز</th><th>تعداد سفارش</th><th>فروش قطعی (تومان)</th></tr>'
    )
    for row in daily:
        body += (
            f'<tr><td>{escape(row["day"])}</td><td>{row["orders"]}</td>'
            f'<td>{int(row["revenue"] or 0):,}</td></tr>'
        )
    body += '</table></section>'
    return escape(rep["display_name"]), body


@app.get("/representatives/<int:rep_id>/performance")
@auth
def representative_performance_admin(rep_id):
    name, body = _representative_performance_body(rep_id)
    return page("عملکرد فروش · " + name, body)


@app.get("/rep/performance")
@rep_auth
def representative_performance_self():
    if not _can("performance.view"):
        abort(403)
    name, body = _representative_performance_body(_rep_id())
    return _rep_page("عملکرد فروش", body)



@app.post("/representatives/transfer")
@auth
def representative_transfer():
    check()
    try:
        telegram_id = int(request.form.get("telegram_id", ""))
        raw_rep = request.form.get("representative_id", "").strip()
        rep_id = int(raw_rep) if raw_rep else None
        with closing(db()) as conn:
            ensure_schema(conn)
            exists = conn.execute("SELECT 1 FROM users WHERE telegram_id=?", (telegram_id,)).fetchone()
            if not exists:
                raise ValueError("مشتری پیدا نشد.")
            transfer_customer(conn, telegram_id, rep_id)
            conn.execute(
                """INSERT INTO representative_audit(representative_id,actor_type,actor_id,action,
                entity_type,entity_id,detail) VALUES(?, 'admin', ?, 'customer.transfer',
                'customer', ?, ?)""",
                (rep_id, str(session.get("user", "admin")), str(telegram_id),
                 "ownership transferred by main admin"),
            )
            conn.commit()
        flash("مالکیت مشتری، سفارش‌ها و اشتراک‌های او منتقل شد.")
    except (ValueError, TypeError) as exc:
        flash(str(exc)[:250] or "اطلاعات انتقال نامعتبر است.")
    return redirect("/representatives")


@app.post("/representatives/<int:rep_id>/telegram-bot")
@auth
def representative_bot_admin_save(rep_id):
    check()
    cfg = load_config()
    raw = request.form.get("bot_token", "")
    try:
        result = save_representative_bot(dbpath(), cfg.encryption_key, rep_id, raw, int(cfg.bot_token.split(":", 1)[0]))
        flash("ربات @" + result["username"] + " اعتبارسنجی و ذخیره شد. برای شروع دریافت پیام‌ها، سرویس ربات را یک‌بار restart کنید.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/representatives")


@app.post("/representatives/<int:rep_id>/telegram-bot/unlink")
@auth
def representative_bot_admin_unlink(rep_id):
    check()
    remove_representative_bot(dbpath(), rep_id)
    flash("اتصال ربات اختصاصی نماینده قطع شد. برای اعمال قطع اتصال، سرویس ربات را restart کنید.")
    return redirect("/representatives")


@app.get("/rep/telegram-bot")
@rep_auth
def representative_bot_self():
    rid = _rep_id()
    with closing(db()) as conn:
        ensure_representative_bot_schema(conn)
        row = conn.execute("SELECT bot_username,active FROM representative_telegram_bots WHERE representative_id=?", (rid,)).fetchone()
        rep = conn.execute("SELECT referral_code FROM representatives WHERE id=?", (rid,)).fetchone()
    status = ("متصل · @" + escape(row["bot_username"]) if row and row["active"] else "هنوز متصل نشده")
    from .telegram_identity import resolve_bot_username
    registered_bot_name = row["bot_username"] if row and row["active"] else ""
    referral_bot_name = referral_bot_username(registered_bot_name, resolve_bot_username())
    referral_url = representative_referral_link(referral_bot_name, rep["referral_code"]) if rep else None
    link = (f'<p>لینک اختصاصی ارجاع مشتریان: <a href="{escape(referral_url, quote=True)}" target="_blank" rel="noopener">{escape(referral_url)}</a></p>' if referral_url else "")
    body = (
        '<section class="glass panel"><h3>🤖 ربات اختصاصی تلگرام</h3>'
        '<p>وضعیت: ' + status + '</p>' + link +
        '<p class="muted">توکن BotFather را وارد کنید. توکن پس از اعتبارسنجی به‌صورت رمزنگاری‌شده ذخیره می‌شود و دوباره نمایش داده نخواهد شد.</p>'
        '<form method="post" action="/rep/telegram-bot" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div class="wide"><label>توکن ربات</label><input class="field" type="password" name="bot_token" autocomplete="new-password" required></div>'
        '<div><button class="btn">اتصال / تغییر توکن</button></div></form>'
        + ('<form method="post" action="/rep/telegram-bot/unlink"><input type="hidden" name="_csrf" value="' + token() + '"><button class="btn" style="border-color:#ff6588">قطع اتصال</button></form>' if row else '')
        + '</section>'
    )
    return _rep_page("ربات اختصاصی تلگرام", body)


@app.post("/rep/telegram-bot")
@rep_auth
def representative_bot_self_save():
    check()
    cfg = load_config()
    try:
        result = save_representative_bot(dbpath(), cfg.encryption_key, _rep_id(), request.form.get("bot_token", ""), int(cfg.bot_token.split(":", 1)[0]))
        flash("ربات @" + result["username"] + " اعتبارسنجی و ذخیره شد. برای فعال‌شدن دریافت پیام‌ها، سرویس ربات را restart کنید.")
    except ValueError as exc:
        flash(str(exc)[:250])
    except Exception:
        flash("اعتبارسنجی ربات ناموفق بود؛ توکن و دسترسی اتصال تلگرام را بررسی کنید. توکن در گزارش‌ها ثبت نمی‌شود.")
    return redirect("/rep/telegram-bot")


@app.post("/rep/telegram-bot/unlink")
@rep_auth
def representative_bot_self_unlink():
    check()
    remove_representative_bot(dbpath(), _rep_id())
    flash("اتصال ربات اختصاصی قطع شد. برای اعمال تغییر، سرویس ربات را restart کنید.")
    return redirect("/rep/telegram-bot")



@app.get("/representative-quota")
@auth
def representative_quota_admin():
    with closing(db()) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS representative_quota_packages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,
            volume_gb INTEGER NOT NULL CHECK(volume_gb>0),
            price_toman INTEGER NOT NULL CHECK(price_toman>0),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        vals={r["key"]:r["value"] for r in conn.execute(
            "SELECT key,value FROM settings WHERE key LIKE 'representative_quota_%' OR key IN ('card_number','cardholder_name','payment_instructions')")}
        packages=conn.execute("SELECT * FROM representative_quota_packages ORDER BY volume_gb,id").fetchall()
    payment_cfg=load_config()
    try:
        pending=rep_quota_pending(str(dbpath()))
    except Exception as exc:
        pending=[]; flash("خواندن سفارش‌های اعتبار ناموفق بود: "+str(exc)[:180])
    body=(
        '<section class="glass panel"><h2>تنظیمات خرید اعتبار نمایندگی</h2>'
        '<p>این اعتبار به حساب Reseller نماینده در VPN-UI اضافه می‌شود؛ با اعتبار حجمی مشتریان و تمدید اشتراک متفاوت است.</p>'
        '<form method="post" action="/representative-quota/settings" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>قیمت هر GB (تومان)</label><input class="field" type="number" min="1" name="price_per_gb" value="{escape(vals.get("representative_quota_price_per_gb",""))}"></div>'
        f'<div><label>حداقل خرید (GB)</label><input class="field" type="number" min="1" name="min_gb" value="{escape(vals.get("representative_quota_min_gb","1"))}" required></div>'
        f'<div><label>حداکثر خرید (GB)</label><input class="field" type="number" min="1" name="max_gb" value="{escape(vals.get("representative_quota_max_gb","10000"))}" required></div>'
        f'<div><label>شماره کارت مدیر</label><input class="field" name="card_number" maxlength="23" value="{escape(vals.get("card_number",payment_cfg.card_number))}"></div>'
        f'<div><label>نام صاحب کارت</label><input class="field" name="cardholder_name" value="{escape(vals.get("cardholder_name",payment_cfg.cardholder_name))}"></div>'
        f'<div class="wide"><label>توضیحات پرداخت</label><textarea class="field" name="payment_instructions">{escape(vals.get("payment_instructions",payment_cfg.payment_instructions))}</textarea></div>'
        '<div><button class="btn">ذخیره تنظیمات</button></div></form></section>'
        '<section class="glass panel"><h2>بسته‌های ثابت</h2>'
        '<form method="post" action="/representative-quota/packages" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>نام بسته</label><input class="field" name="name" maxlength="60" required></div>'
        '<div><label>حجم (GB)</label><input class="field" type="number" name="volume_gb" min="1" required></div>'
        '<div><label>قیمت کل (تومان)</label><input class="field" type="number" name="price_toman" min="1" required></div>'
        '<div><button class="btn">افزودن بسته</button></div></form>'
        '<table><tr><th>بسته</th><th>حجم</th><th>قیمت</th><th>عملیات</th></tr>'
        + "".join(f'<tr><td>{escape(p["name"])}</td><td>{p["volume_gb"]} GB</td><td>{int(p["price_toman"]):,}</td>'
          f'<td><form method="post" action="/representative-quota/packages/{p["id"]}/delete"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">حذف</button></form></td></tr>' for p in packages)
        + '</table></section><section class="glass panel"><h2>درخواست‌های خرید اعتبار</h2>'
        '<table><tr><th>سفارش</th><th>نماینده</th><th>حجم</th><th>مبلغ</th><th>وضعیت</th><th>رسید تلگرام</th><th>عملیات</th></tr>'
        + "".join(f'<tr><td>#{q["id"]}</td><td>{escape(q["display_name"])} / {escape(q["vpnui_username"] or "")}</td>'
          f'<td>{q["volume_gb"]} GB</td><td>{int(q["amount"]):,} تومان</td><td>{escape(q["status"])}</td>'
          f'<td><code>{escape((q["receipt_file_id"] or "")[:24])}</code></td><td>'
          + (f'<form method="post" action="/representative-quota/{q["id"]}/approve"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">تأیید و شارژ VPN-UI</button></form>'
             f'<form method="post" action="/representative-quota/{q["id"]}/reject"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">رد</button></form>' if q["status"]=="pending" else "نیازمند تطبیق دستی")
          + '</td></tr>' for q in pending)
        + '</table></section>'
    )
    return page("خرید اعتبار نمایندگی",body)


@app.post("/representative-quota/settings")
@auth
def representative_quota_settings_save():
    check()
    try:
        price=int(request.form.get("price_per_gb") or 0)
        minimum=int(request.form.get("min_gb") or 0)
        maximum=int(request.form.get("max_gb") or 0)
        card="".join(ch for ch in request.form.get("card_number","") if ch.isdigit())
        holder=request.form.get("cardholder_name","").strip()
        instructions=request.form.get("payment_instructions","").strip()[:1000]
        if not 1<=price<=10**12: raise ValueError("قیمت هر گیگ باید مثبت باشد.")
        if not 1<=minimum<=maximum<=2**31-1: raise ValueError("محدوده حداقل و حداکثر حجم معتبر نیست.")
        if len(card)!=16 or not holder: raise ValueError("شماره کارت ۱۶ رقمی و نام صاحب کارت الزامی است.")
        with closing(db()) as conn:
            for k,v in (("representative_quota_price_per_gb",price),("representative_quota_min_gb",minimum),
                        ("representative_quota_max_gb",maximum),("card_number",card),
                        ("cardholder_name",holder),("payment_instructions",instructions)):
                conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(k,str(v)))
            conn.commit()
        flash("تنظیمات خرید اعتبار نمایندگی ذخیره شد.")
    except (ValueError,TypeError) as exc: flash(str(exc))
    return redirect("/representative-quota")


@app.post("/representative-quota/packages")
@auth
def representative_quota_package_create():
    check()
    try:
        name=request.form.get("name","").strip(); volume=int(request.form.get("volume_gb","0")); price=int(request.form.get("price_toman","0"))
        if not name or len(name)>60 or not 1<=volume<=2**31-1 or not 1<=price<=10**12: raise ValueError("اطلاعات بسته ثابت معتبر نیست.")
        with closing(db()) as conn:
            conn.execute("INSERT INTO representative_quota_packages(name,volume_gb,price_toman) VALUES(?,?,?)",(name,volume,price)); conn.commit()
        flash("بسته ثابت اعتبار ایجاد شد.")
    except (ValueError,TypeError) as exc: flash(str(exc))
    return redirect("/representative-quota")


@app.post("/representative-quota/packages/<int:package_id>/delete")
@auth
def representative_quota_package_delete(package_id):
    check()
    with closing(db()) as conn: conn.execute("DELETE FROM representative_quota_packages WHERE id=?",(package_id,)); conn.commit()
    flash("بسته حذف شد."); return redirect("/representative-quota")


@app.post("/representative-quota/<int:order_id>/approve")
@auth
def representative_quota_order_approve(order_id):
    check()
    try:
        result=asyncio.run(approve_rep_quota_order(str(dbpath()),order_id,str(session.get("username") or "manager")))
        flash(f'پرداخت تأیید و {result["volume_gb"]} GB به Reseller در VPN-UI اضافه شد.')
    except Exception as exc: flash("شارژ انجام نشد یا نیازمند تطبیق است: "+str(exc)[:250])
    return redirect("/representative-quota")


@app.post("/representative-quota/<int:order_id>/reject")
@auth
def representative_quota_order_reject(order_id):
    check()
    try: reject_rep_quota_order(str(dbpath()),order_id,str(session.get("username") or "manager"),"رد توسط مدیر")
    except Exception as exc: flash(str(exc)[:200])
    else: flash("درخواست رد شد.")
    return redirect("/representative-quota")


@app.get("/rep/quota")
@rep_auth
def representative_quota_page():
    rid=_rep_id()
    try: opt=rep_quota_options(str(dbpath()))
    except Exception as exc: abort(503,str(exc))
    with closing(db()) as conn:
        vals={r["key"]:r["value"] for r in conn.execute("SELECT key,value FROM settings WHERE key IN ('card_number','cardholder_name','payment_instructions')")}
    payment_cfg=load_config()
        orders=conn.execute("SELECT * FROM representative_quota_orders WHERE representative_id=? ORDER BY id DESC LIMIT 30",(rid,)).fetchall()
    buttons=''
    if opt["custom_enabled"]:
        buttons+=f'<form method="post" action="/rep/quota/create" class="form-grid"><input type="hidden" name="_csrf" value="{token()}"><div><label>حجم دلخواه (GB) · حداقل {opt["min_gb"]} / حداکثر {opt["max_gb"]}</label><input class="field" type="number" name="volume_gb" min="{opt["min_gb"]}" max="{opt["max_gb"]}" required></div><div><button class="btn">ثبت سفارش حجم دلخواه</button></div></form>'
    body='<section class="glass panel"><h2>خرید اعتبار Reseller در VPN-UI</h2><p>این خرید اعتبار فروش شما را افزایش می‌دهد؛ به اکانت مشتری اضافه نمی‌شود.</p>'
    body+=f'<p>قیمت هر GB: {opt["price_per_gb"]:,} تومان · محدوده خرید: {opt["min_gb"]} تا {opt["max_gb"]} GB</p>{buttons}'
    body+='<h3>بسته‌های ثابت</h3>'
    for p in opt["packages"]:
        body+=f'<form method="post" action="/rep/quota/package/{p["id"]}"><input type="hidden" name="_csrf" value="{token()}"><p>{escape(p["name"])} · {p["volume_gb"]} GB · {int(p["price_toman"]):,} تومان <button class="btn">خرید بسته</button></p></form>'
    body+='</section><section class="glass panel"><h3>روش پرداخت مدیر</h3>'
    body+=f'<p>شماره کارت: <code>{escape(vals.get("card_number",payment_cfg.card_number or "تنظیم نشده"))}</code><br>به نام: {escape(vals.get("cardholder_name",payment_cfg.cardholder_name or ""))}<br>{escape(vals.get("payment_instructions",payment_cfg.payment_instructions or ""))}</p>'
    body+='<p>پس از ثبت سفارش، رسید را از طریق ربات تلگرام نمایندگی ارسال کنید.</p></section><section class="glass panel"><h3>سوابق سفارش اعتبار</h3><table><tr><th>شناسه</th><th>حجم</th><th>مبلغ</th><th>وضعیت</th><th>زمان</th></tr>'
    for q in orders: body+=f'<tr><td>#{q["id"]}</td><td>{q["volume_gb"]} GB</td><td>{int(q["amount"]):,}</td><td>{escape(q["status"])}</td><td>{escape(q["created_at"])}</td></tr>'
    body+='</table></section>'
    return _rep_page("خرید اعتبار VPN-UI",body)


@app.post("/rep/quota/create")
@rep_auth
def representative_quota_order_create():
    check()
    try:
        oid,info=create_rep_quota_order(str(dbpath()),_rep_id(),request.form.get("volume_gb"))
        flash(f'سفارش #{oid} ثبت شد؛ {info["volume_gb"]} GB · {info["amount"]:,} تومان. رسید را در ربات تلگرام ارسال کنید.')
    except Exception as exc: flash(str(exc)[:250])
    return redirect("/rep/quota")


@app.post("/rep/quota/package/<int:package_id>")
@rep_auth
def representative_quota_package_order(package_id):
    check()
    try:
        oid,info=create_rep_quota_order(str(dbpath()),_rep_id(),package_id=package_id)
        flash(f'سفارش #{oid} ثبت شد؛ {info["volume_gb"]} GB · {info["amount"]:,} تومان. رسید را در ربات تلگرام ارسال کنید.')
    except Exception as exc: flash(str(exc)[:250])
    return redirect("/rep/quota")


@app.get("/rep/traffic-topups")
@rep_auth
def representative_traffic_topups():
    if not _can("accounts.manage"):
        abort(403)
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT price_rules_json FROM representatives WHERE id=?",
            (_rep_id(),),
        ).fetchone()
    try:
        rules = json.loads(row["price_rules_json"] or "{}") if row else {}
    except (TypeError, ValueError):
        rules = {}
    price = int(rules.get("topup_price_per_gb") or 0)
    body = (
        '<section class="glass panel"><h2>قیمت افزایش حجم اکانت</h2>'
        '<p>این قیمت فقط برای مشتریان و اکانت‌های همین نمایندگی استفاده می‌شود و مستقل از قیمت مدیر اصلی است.</p>'
        '<form method="post" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>قیمت هر گیگابایت (تومان)</label><input class="field" type="number" name="price_per_gb" min="1" max="1000000000000" step="1" value="{price or ""}" required></div>'
        '<div><button class="btn">ذخیره قیمت هر گیگ</button></div></form></section>'
    )
    return _rep_page("قیمت افزایش حجم", body)


@app.post("/rep/traffic-topups")
@rep_auth
def representative_traffic_topups_save():
    check()
    if not _can("accounts.manage"):
        abort(403)
    try:
        price = int(request.form.get("price_per_gb", "0"))
        if not 1 <= price <= 10**12:
            raise ValueError("قیمت هر گیگ باید عددی مثبت و معتبر باشد.")
        with closing(db()) as conn:
            row = conn.execute(
                "SELECT price_rules_json FROM representatives WHERE id=?",
                (_rep_id(),),
            ).fetchone()
            rules = json.loads(row["price_rules_json"] or "{}") if row else {}
            rules["topup_price_per_gb"] = price
            conn.execute(
                "UPDATE representatives SET price_rules_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (json.dumps(rules, ensure_ascii=False), _rep_id()),
            )
            conn.commit()
        flash("قیمت هر گیگ افزایش حجم ذخیره شد.")
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        flash(str(exc)[:250])
    return redirect("/rep/traffic-topups")

