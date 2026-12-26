"""Web settings, owner-bound checkout links, and verified callbacks for IDPay,
PayPing, NextPay and Vandar.
"""
import hashlib
import json
import os
from contextlib import closing
from html import escape

from flask import abort, flash, redirect, request
from .web import app, auth, check, db, page, token
from .tenant_gateways import (
    PROVIDERS, ensure_tenant_gateway_tables, save_tenant_gateway_config,
    get_tenant_gateway_config, list_tenant_gateway_configs,
    create_tenant_gateway_payment, verify_tenant_gateway_payment,
    new_tenant_checkout_token,
)


LABELS = {
    "idpay": ("آیدی‌پی", "کلید API"),
    "payping": ("پی‌پینگ", "API Key"),
    "nextpay": ("نکست‌پی", "API Key"),
    "vandar": ("وند‌ار", "API Key"),
}


def _base():
    value = os.getenv("WEB_PUBLIC_URL", "").strip().rstrip("/")
    if not value.startswith("https://"):
        raise RuntimeError("برای پرداخت بانکی، WEB_PUBLIC_URL باید دامنه عمومی HTTPS باشد.")
    return value


def ensure_tenant_payment_table(conn):
    ensure_tenant_gateway_tables(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS tenant_gateway_payments(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL UNIQUE,
        owner_type TEXT NOT NULL CHECK(owner_type IN ('manager','representative')),
        owner_id INTEGER NOT NULL CHECK(owner_id>=0),
        provider TEXT NOT NULL CHECK(provider IN ('idpay','payping','nextpay','vandar')),
        token_hash TEXT NOT NULL UNIQUE,
        gateway_token TEXT NOT NULL DEFAULT '',
        checkout_url TEXT NOT NULL DEFAULT '',
        amount_toman INTEGER NOT NULL CHECK(amount_toman>0),
        status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','failed')),
        reference TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        paid_at TEXT,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK((owner_type='manager' AND owner_id=0) OR
              (owner_type='representative' AND owner_id>0))
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tenant_gateway_payments_status ON tenant_gateway_payments(status,created_at)")


def _settings_body(owner_type, owner_id, is_rep=False):
    with closing(db()) as conn:
        ensure_tenant_payment_table(conn)
        rows = {x["provider"]: x for x in list_tenant_gateway_configs(conn, owner_type, owner_id)}
    body = (
        '<section class="glass panel"><h3>درگاه‌های بانکی مستقیم</h3>'
        '<p>کلید هر پذیرنده جداگانه و رمز‌شده ذخیره می‌شود. کلید مدیر و نماینده با یکدیگر مشترک نیست. '
        'پس از ثبت کلید معتبر، ابتدا حالت آزمایشی را بررسی کنید.</p></section><section class="grid">'
    )
    for provider, (label, field_label) in LABELS.items():
        row = rows.get(provider)
        status = "فعال" if row and row["enabled"] else "غیرفعال"
        sandbox = True if not row else bool(row["sandbox"])
        body += (
            f'<article class="glass panel"><h3>{label}</h3><p>وضعیت: <b>{status}</b></p>'
            f'<form method="post" action="/{"rep/" if is_rep else ""}gateways/{provider}" class="form-grid">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            f'<div class="wide"><label>{field_label}</label><input class="field" type="password" name="secret" '
            f'maxlength="2000" autocomplete="new-password" placeholder="کلید پذیرنده؛ مقدار قبلی نمایش داده نمی‌شود" '
            f'{"required" if not row else ""}></div>'
            f'<div><label><input type="checkbox" name="sandbox" value="1" {"checked" if sandbox else ""}> حالت آزمایشی</label></div>'
            f'<div><label><input type="checkbox" name="enabled" value="1" {"checked" if row and row["enabled"] else ""}> فعال‌سازی</label></div>'
            '<div class="wide"><button class="btn">ذخیره تنظیمات</button></div></form>'
            '<p class="muted">اطلاعات محرمانه در خروجی صفحه و فهرست تنظیمات نمایش داده نمی‌شود.</p></article>'
        )
    body += '</section>'
    body += (
        '<section class="glass panel"><h3>ساخت لینک پرداخت سفارش</h3>'
        '<p>لینک فقط برای سفارش متعلق به همین حساب ساخته می‌شود. سفارش نماینده از کلید خودش استفاده می‌کند.</p>'
        f'<form method="post" action="/{"rep/" if is_rep else ""}gateways/order-link" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>شماره سفارش</label><input class="field" type="number" name="order_id" min="1" required></div>'
        '<div><label>درگاه</label><select class="field" name="provider">'
        + ''.join(f'<option value="{p}">{LABELS[p][0]}</option>' for p in PROVIDERS) +
        '</select></div><div><button class="btn">ساخت لینک امن پرداخت</button></div></form></section>'
    )
    return body


@app.get("/payments/gateways")
@auth
def tenant_gateway_settings():
    return page("درگاه‌های بانکی", _settings_body("manager", 0))


@app.post("/gateways/<provider>")
@auth
def tenant_gateway_save(provider):
    check()
    if provider not in PROVIDERS:
        abort(404)
    secret = request.form.get("secret", "").strip()
    enabled = request.form.get("enabled") == "1"
    sandbox = request.form.get("sandbox") == "1"
    try:
        with closing(db()) as conn:
            old = get_tenant_gateway_config(conn, "manager", 0, provider)
            if not secret:
                if not old:
                    raise ValueError("کلید پذیرنده را وارد کنید.")
                secret = old["secret"]
            save_tenant_gateway_config(conn, "manager", 0, provider, secret, enabled, sandbox)
            conn.commit()
        flash("تنظیمات درگاه مدیر ذخیره شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/payments/gateways")


@app.get("/rep/gateways")
def tenant_rep_gateway_settings():
    from .web_representatives import rep_auth, _rep_id, _rep_page
    @rep_auth
    def render():
        return _rep_page("درگاه‌های بانکی من", _settings_body("representative", _rep_id(), True))
    return render()


@app.post("/rep/gateways/<provider>")
def tenant_rep_gateway_save(provider):
    from .web_representatives import rep_auth, _rep_id
    @rep_auth
    def save():
        check()
        if provider not in PROVIDERS:
            abort(404)
        secret = request.form.get("secret", "").strip()
        enabled = request.form.get("enabled") == "1"
        sandbox = request.form.get("sandbox") == "1"
        try:
            with closing(db()) as conn:
                old = get_tenant_gateway_config(conn, "representative", _rep_id(), provider)
                if not secret:
                    if not old:
                        raise ValueError("کلید پذیرنده را وارد کنید.")
                    secret = old["secret"]
                save_tenant_gateway_config(conn, "representative", _rep_id(), provider, secret, enabled, sandbox)
                conn.commit()
            flash("تنظیمات درگاه نمایندگی ذخیره شد.")
        except Exception as exc:
            flash(str(exc)[:250])
        return redirect("/rep/gateways")
    return save()


def _create_order_link(order_id, provider, owner_type, owner_id):
    if provider not in PROVIDERS:
        raise ValueError("درگاه انتخاب‌شده معتبر نیست.")
    base = _base()
    with closing(db()) as conn:
        ensure_tenant_payment_table(conn)
        order = conn.execute(
            "SELECT id,amount,status,representative_id FROM orders WHERE id=?", (order_id,)
        ).fetchone()
        if not order or order["status"] != "awaiting_receipt":
            raise ValueError("سفارش پیدا نشد یا در انتظار پرداخت نیست.")
        actual_owner_type = "representative" if order["representative_id"] else "manager"
        actual_owner_id = int(order["representative_id"] or 0)
        if (actual_owner_type, actual_owner_id) != (owner_type, int(owner_id)):
            raise ValueError("این سفارش متعلق به حساب شما نیست.")
        config = get_tenant_gateway_config(conn, owner_type, owner_id, provider)
        if not config or not config["enabled"]:
            raise ValueError("این درگاه برای مالک سفارش تنظیم و فعال نشده است.")
        existing = conn.execute(
            "SELECT status FROM tenant_gateway_payments WHERE order_id=?", (order_id,)
        ).fetchone()
        if existing and existing["status"] == "paid":
            raise ValueError("این سفارش قبلاً پرداخت شده است.")
        if existing and existing["status"] == "pending":
            raise ValueError("برای این سفارش قبلاً لینک پرداخت صادر شده است؛ همان لینک قبلی را استفاده کنید.")
        raw, digest = new_tenant_checkout_token()
        conn.execute("""INSERT INTO tenant_gateway_payments
            (order_id,owner_type,owner_id,provider,token_hash,amount_toman,status)
            VALUES(?,?,?,?,?,?,'pending')
            ON CONFLICT(order_id) DO UPDATE SET owner_type=excluded.owner_type,
              owner_id=excluded.owner_id,provider=excluded.provider,token_hash=excluded.token_hash,
              gateway_token='',checkout_url='',amount_toman=excluded.amount_toman,
              status='pending',reference='',updated_at=CURRENT_TIMESTAMP""",
            (order_id, owner_type, int(owner_id), provider, digest, int(order["amount"])))
        conn.commit()
    return base + "/tenant-checkout/" + raw


@app.post("/gateways/order-link")
@auth
def tenant_gateway_order_link():
    check()
    try:
        link = _create_order_link(int(request.form.get("order_id", "0")),
            request.form.get("provider", ""), "manager", 0)
        flash("لینک پرداخت ساخته شد: " + link)
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/payments/gateways")


@app.post("/rep/gateways/order-link")
def tenant_rep_gateway_order_link():
    from .web_representatives import rep_auth, _rep_id
    @rep_auth
    def create():
        check()
        try:
            link = _create_order_link(int(request.form.get("order_id", "0")),
                request.form.get("provider", ""), "representative", _rep_id())
            flash("لینک پرداخت ساخته شد: " + link)
        except Exception as exc:
            flash(str(exc)[:250])
        return redirect("/rep/gateways")
    return create()


@app.route("/tenant-checkout/<raw_token>", methods=["GET", "POST"])
def tenant_checkout(raw_token):
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    with closing(db()) as conn:
        ensure_tenant_payment_table(conn)
        row = conn.execute("""SELECT p.*,o.username,o.plan_code,o.protocol,o.volume_gb,o.months
            FROM tenant_gateway_payments p JOIN orders o ON o.id=p.order_id
            WHERE p.token_hash=?""", (digest,)).fetchone()
        if not row:
            abort(404)
        if row["status"] == "paid":
            return page("پرداخت تأیید شد", '<section class="glass panel">این سفارش قبلاً پرداخت شده است.</section>')
        if row["status"] != "pending":
            abort(404)
        if request.method == "GET":
            body = ('<section class="glass panel"><h2>پرداخت امن سفارش</h2>'
                f'<p>سفارش: #{int(row["order_id"])}</p><p>نام کاربری: {escape(str(row["username"]))}</p>'
                f'<p><strong>مبلغ: {int(row["amount_toman"]):,} تومان</strong></p>'
                f'<p>درگاه: {LABELS[row["provider"]][0]}</p>'
                '<p>پس از انتقال به درگاه، تأیید نهایی فقط از API رسمی درگاه انجام می‌شود.</p><form method="post">'
                + ('<div><label>نام پرداخت‌کننده</label><input class="field" name="payer_name" maxlength="100" required></div>'
                   '<div><label>شماره موبایل یا ایمیل پرداخت‌کننده</label><input class="field" name="payer_identity" maxlength="150" required></div>'
                   if row["provider"] == "payping" else '')
                + '<button class="btn">انتقال به درگاه بانکی</button></form></section>')
            return page("پرداخت سفارش", body)
        config = get_tenant_gateway_config(conn, row["owner_type"], row["owner_id"], row["provider"])
        if not config or not config["enabled"]:
            abort(503)
        if row["gateway_token"] and row["checkout_url"]:
            checkout_url = row["checkout_url"]
        else:
            callback = _base() + "/tenant-gateway/callback/" + raw_token
            gateway_token, checkout_url, _meta = create_tenant_gateway_payment(
                row["provider"], config["secret"], config["sandbox"], int(row["amount_toman"]),
                callback, int(row["order_id"]), "AMIN SALES order " + str(row["order_id"]),
                customer={"payer_name": request.form.get("payer_name", "").strip(),
                          "payer_identity": request.form.get("payer_identity", "").strip()})
            conn.execute("""UPDATE tenant_gateway_payments SET gateway_token=?,checkout_url=?,
                updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'""",
                (gateway_token, checkout_url, int(row["id"])))
            conn.commit()
    return redirect(checkout_url, code=303)


@app.route("/tenant-gateway/callback/<raw_token>", methods=["GET", "POST"])
def tenant_gateway_callback(raw_token):
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    callback_data = dict(request.args)
    callback_data.update(request.form.to_dict())
    with closing(db()) as conn:
        ensure_tenant_payment_table(conn)
        row = conn.execute("SELECT * FROM tenant_gateway_payments WHERE token_hash=?", (digest,)).fetchone()
        if not row:
            abort(404)
        if row["status"] == "paid":
            return page("پرداخت تأیید شد", '<section class="glass panel">این پرداخت قبلاً تأیید شده است.</section>')
        if row["status"] != "pending" or not row["gateway_token"]:
            abort(409)
        config = get_tenant_gateway_config(conn, row["owner_type"], row["owner_id"], row["provider"])
        if not config or not config["enabled"]:
            abort(503)
        ok, reference = verify_tenant_gateway_payment(
            row["provider"], config["secret"], config["sandbox"], int(row["amount_toman"]),
            row["gateway_token"], callback_data, int(row["order_id"]))
        if not ok:
            if reference in ("payment_not_successful", "verification_failed"):
                conn.execute("UPDATE tenant_gateway_payments SET status='failed',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (int(row["id"]),))
                conn.commit()
            return page("تأیید پرداخت ناموفق", '<section class="glass panel">تأیید سمت سرور انجام نشد؛ سفارش تحویل داده نشده است. در صورت لغو پرداخت، لینک جدیدی برای سفارش صادر کنید.</section>'), 400
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT status,amount,telegram_id,representative_id FROM orders WHERE id=?", (int(row["order_id"]),)).fetchone()
        current_owner_type = "representative" if current and current["representative_id"] else "manager"
        current_owner_id = int(current["representative_id"] or 0) if current else -1
        if (not current or current["status"] != "awaiting_receipt"
                or int(current["amount"]) != int(row["amount_toman"])
                or (current_owner_type, current_owner_id) != (row["owner_type"], int(row["owner_id"]))):
            conn.rollback()
            abort(409)
        cur = conn.execute("""UPDATE tenant_gateway_payments SET status='paid',reference=?,
            paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'""",
            (str(reference)[:200], int(row["id"])))
        if cur.rowcount != 1:
            conn.rollback()
            abort(409)
        conn.execute("""UPDATE orders SET status='review',paid_at=CURRENT_TIMESTAMP,
            updated_at=CURRENT_TIMESTAMP,error=NULL WHERE id=? AND status='awaiting_receipt'""",
            (int(row["order_id"]),))
        conn.execute("""INSERT INTO payment_reconciliations
            (order_id,telegram_id,amount,method,reference,receipt_file_id,status,reconciled_by,reconciled_at,updated_at)
            VALUES(?,?,?,?,?,NULL,'matched','gateway',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
            ON CONFLICT(order_id) DO UPDATE SET telegram_id=excluded.telegram_id,
              amount=excluded.amount,method=excluded.method,reference=excluded.reference,
              receipt_file_id=NULL,status='matched',reconciled_by='gateway',
              reconciled_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP""",
            (int(row["order_id"]), int(current["telegram_id"]), int(current["amount"]),
             "tenant_gateway_" + row["provider"], str(reference)[:200]))
        conn.commit()
    return page("پرداخت موفق", '<section class="glass panel"><h2>پرداخت با موفقیت تأیید شد</h2>'
        '<p>سفارش برای بررسی و تحویل سرویس به مدیر یا نماینده ارسال شد.</p></section>')
