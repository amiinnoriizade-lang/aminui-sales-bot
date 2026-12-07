"""Representative administration and tenant-scoped web views."""
import secrets
from contextlib import closing
from functools import wraps
from html import escape

from flask import abort, flash, redirect, request, session

from .web import app, auth, check, db, page, token, run_receipt_download
from .resellers import (
    authenticate_representative, create_representative, ensure_schema,
    hash_password, verify_password,
)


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
        if not row or not row["active"]:
            session.clear()
            return redirect("/login")
        return fn(*args, **kwargs)
    return wrapped


def _rep_id():
    return int(session["representative_id"])


def _rep_page(title, body):
    nav = (
        '<nav style="display:flex;gap:12px;flex-wrap:wrap;margin:15px 0">'
        '<a href="/rep">داشبورد</a><a href="/rep/orders">سفارش‌های من</a>'
        '<a href="/rep/customers">مشتریان من</a><a href="/rep/accounts">اشتراک‌های من</a>'
        '<a href="/rep/password">تغییر رمز</a><a href="/logout">خروج</a></nav>'
    )
    return page(title, nav + body, nav=False)


@app.get("/representatives")
@auth
def representatives_admin():
    with closing(db()) as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT * FROM representatives ORDER BY id DESC"
        ).fetchall()
    html = (
        '<section class="glass panel"><h3>افزودن نماینده</h3>'
        '<form method="post" action="/representatives/add" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>نام کاربری ورود</label><input class="field" name="username" minlength="3" maxlength="64" required></div>'
        '<div><label>نام نمایشی</label><input class="field" name="display_name" maxlength="100" required></div>'
        '<div><label>رمز اولیه (حداقل ۱۲ نویسه)</label><input class="field" type="password" name="password" minlength="12" required></div>'
        '<div><button class="btn">ساخت نماینده</button></div></form></section>'
        '<section class="glass panel"><h3>نمایندگان و لینک ارجاع</h3>'
        '<table><tr><th>#</th><th>نام</th><th>ورود</th><th>کد ارجاع</th><th>وضعیت</th><th>محدودیت‌ها</th><th>عملیات</th></tr>'
    )
    bot_name = __import__("os").getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
    for row in rows:
        rid = int(row["id"])
        link = f"https://t.me/{bot_name}?start=ref_{row['referral_code']}" if bot_name else f"ref_{row['referral_code']} (TELEGRAM_BOT_USERNAME تنظیم نشده)"
        status = "فعال" if row["active"] else "معلق"
        html += (
            f'<tr><td>{rid}</td><td>{escape(row["display_name"])}</td>'
            f'<td>{escape(row["username"])}</td><td><code>{escape(link)}</code></td>'
            f'<td>{status}</td><td>مشتری: {row["max_customers"] or "نامحدود"} · '
            f'اشتراک فعال: {row["max_active_accounts"] or "نامحدود"} · '
            f'اعتبار: {row["credit_limit"]:,}</td><td>'
            f'<form method="post" action="/representatives/{rid}/toggle" style="display:inline">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            f'<button class="btn">{"فعال‌سازی" if not row["active"] else "تعلیق"}</button></form> '
            f'<a class="pill" href="/representatives/{rid}/settings">تنظیمات و محدودیت‌ها</a> '
            + f'<form method="post" action="/representatives/{rid}/reset-password" style="display:inline">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            f'<button class="btn">بازنشانی رمز</button></form></td></tr>'
        )
    html += "</table></section>"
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
    return page("مدیریت نمایندگان", html)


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
    body = '<section class="grid">' + "".join(
        f'<article class="glass stat"><small>{label}</small><strong>{value}</strong></article>'
        for label, value in (("مشتریان من", customers), ("سفارش‌ها", orders),
                             ("اشتراک‌های فعال", active), ("فروش قطعی (تومان)", f"{revenue:,}"))
    ) + "</section>"
    body += '<section class="glass panel"><p>فروش از طریق ربات مرکزی با لینک اختصاصی شما ثبت می‌شود. مشتریان و سفارش‌های این بخش فقط متعلق به حساب نمایندگی شما هستند.</p></section>'
    return _rep_page("داشبورد نماینده · " + escape(session.get("representative_name", "")), body)


@app.get("/rep/orders")
@rep_auth
def representative_orders():
    with closing(db()) as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE representative_id=? ORDER BY id DESC LIMIT 300",
            (_rep_id(),),
        ).fetchall()
    body = '<section class="glass panel"><table><tr><th>#</th><th>مشتری</th><th>نام کاربری</th><th>پروتکل</th><th>مبلغ</th><th>وضعیت</th><th>رسید</th></tr>'
    for row in rows:
        receipt = f'<a class="pill" href="/rep/orders/{row["id"]}/receipt">مشاهده رسید</a>' if row["receipt_file_id"] else "—"
        body += (
            f'<tr><td>{row["id"]}</td><td>{row["telegram_id"]}</td>'
            f'<td>{escape(str(row["username"]))}</td><td>{escape(str(row["protocol"]))}</td>'
            f'<td>{row["amount"]:,}</td><td>{escape(str(row["status"]))}</td><td>{receipt}</td></tr>'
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
    return send_file(BytesIO(data), mimetype="application/octet-stream",
                     download_name=f"receipt-{order_id}", as_attachment=False)


@app.get("/rep/customers")
@rep_auth
def representative_customers():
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
    with closing(db()) as conn:
        rows = conn.execute(
            "SELECT * FROM accounts WHERE representative_id=? ORDER BY id DESC LIMIT 300",
            (_rep_id(),),
        ).fetchall()
    body = '<section class="glass panel"><table><tr><th>#</th><th>مشتری</th><th>نام کاربری</th><th>پروتکل</th><th>Inbound</th><th>حجم</th><th>وضعیت</th><th>انقضا</th><th>عملیات</th></tr>'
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
        body += (
            f'<tr><td>{row["id"]}</td><td>{row["telegram_id"]}</td>'
            f'<td>{escape(str(row["username"]))}</td><td>{escape(str(row["protocol"]))}</td>'
            f'<td>{row["inbound_id"]}</td><td>{row["volume_gb"]} GB</td>'
            f'<td>{escape(str(row["status"]))}</td><td>{expiry}</td><td>{actions}</td></tr>'
        )
    return _rep_page("اشتراک‌های نمایندگی", body + "</table></section>")


@app.post("/rep/accounts/<int:account_id>/<action>")
@rep_auth
def representative_account_action(account_id, action):
    check()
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
