"""Additional real web-admin pages for AMIN SALES.

These routes reuse the existing Flask app, SQLite database, session auth,
CSRF token and visual theme. They intentionally do not introduce a new theme.
"""
import asyncio
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from contextlib import closing
from html import escape
from io import BytesIO

from flask import Blueprint, request, redirect, flash, abort, send_file, jsonify, session

from .web import app, auth, check, token, db, dbpath, page, fetch_live_inbounds, SUPPORTED_PLAN_PROTOCOLS
from .system_health import collect_system_health
from .catalog_order import set_catalog_item_order, ensure_catalog_order_schema

bp = Blueprint("web_extra", __name__)




@bp.get("/support/macros")
@auth
def support_macros():
    with closing(db()) as c:
        _ensure_tables(c)
        rows=c.execute("SELECT * FROM support_macros ORDER BY name").fetchall()
    body=('<section class="glass panel"><h3>ساخت پاسخ آماده</h3>'
          '<form method="post" action="/support/macros" class="form-grid">'
          f'<input type="hidden" name="_csrf" value="{token()}">'
          '<div><label>نام پاسخ</label><input class="field" name="name" maxlength="80" required></div>'
          '<div class="wide"><label>متن پاسخ</label><textarea class="field" name="body" rows="4" maxlength="2500" required></textarea></div>'
          '<div><button class="btn">ذخیره پاسخ آماده</button></div></form></section>'
          '<section class="glass panel"><h3>پاسخ‌های آماده</h3><table><tr><th>نام</th><th>متن</th><th>عملیات</th></tr>')
    for row in rows:
        body+=(f'<tr><td>{escape(row["name"])}</td><td>{escape(row["body"])}</td><td>'
               f'<form method="post" action="/support/macros/{int(row["id"])}/delete">'
               f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">حذف</button></form></td></tr>')
    body+='</table></section>'
    return page("پاسخ‌های آماده پشتیبانی",body)


@bp.post("/support/macros")
@auth
def support_macro_add():
    check()
    name=request.form.get("name","").strip()
    body=request.form.get("body","").strip()
    if not name or len(name)>80 or not body or len(body)>2500:
        flash("نام یا متن پاسخ آماده نامعتبر است.")
        return redirect("/support/macros")
    try:
        with closing(db()) as c:
            _ensure_tables(c)
            c.execute("INSERT INTO support_macros(name,body,created_by) VALUES(?,?,?)",
                      (name,body,str(session.get("user","admin"))[:120]))
            c.commit()
        _audit("support.macro.add",name)
        flash("پاسخ آماده ذخیره شد.")
    except sqlite3.IntegrityError:
        flash("این نام پاسخ آماده قبلاً ثبت شده است.")
    return redirect("/support/macros")


@bp.post("/support/macros/<int:macro_id>/delete")
@auth
def support_macro_delete(macro_id):
    check()
    with closing(db()) as c:
        _ensure_tables(c)
        cur=c.execute("DELETE FROM support_macros WHERE id=?",(macro_id,))
        c.commit()
    if not cur.rowcount: abort(404)
    _audit("support.macro.delete",str(macro_id))
    flash("پاسخ آماده حذف شد.")
    return redirect("/support/macros")


@bp.get("/support/settings")
@auth
def support_settings():
    default='{"urgent":4,"high":8,"normal":24,"low":48}'
    with closing(db()) as c:
        _ensure_tables(c)
        try: values=json.loads(_setting(c,"support_sla_hours",default))
        except (ValueError,TypeError): values=json.loads(default)
    defaults={"urgent":4,"high":8,"normal":24,"low":48}
    if not isinstance(values,dict): values=defaults
    for key,default_value in defaults.items():
        try: values[key]=min(720,max(1,int(values.get(key,default_value))))
        except (TypeError,ValueError): values[key]=default_value
    body=('<section class="glass panel"><h3>زمان هدف پاسخ‌گویی (SLA)</h3>'
          '<form method="post" action="/support/settings" class="form-grid">'
          f'<input type="hidden" name="_csrf" value="{token()}">')
    for key,label in (("urgent","فوری"),("high","زیاد"),("normal","عادی"),("low","کم")):
        body+=f'<div><label>{label} (ساعت)</label><input class="field" type="number" min="1" max="720" name="{key}" value="{int(values.get(key,24))}" required></div>'
    body+='<div><button class="btn">ذخیره SLA</button></div></form><p class="muted">مهلت SLA از زمان ثبت تیکت یا آخرین تغییر اولویت محاسبه می‌شود.</p></section>'
    return page("تنظیم SLA پشتیبانی",body)


@bp.post("/support/settings")
@auth
def support_settings_save():
    check()
    values={}
    try:
        for key in ("urgent","high","normal","low"):
            value=int(request.form.get(key,"0"))
            if not 1<=value<=720:
                raise ValueError("زمان SLA هر اولویت باید بین ۱ تا ۷۲۰ ساعت باشد.")
            values[key]=value
        with closing(db()) as c:
            _ensure_tables(c)
            c.execute("""
                INSERT INTO settings(key,value) VALUES('support_sla_hours',?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """,(json.dumps(values,ensure_ascii=False),))
            c.commit()
        _audit("support.sla.update",json.dumps(values,ensure_ascii=False))
        flash("زمان‌های SLA ذخیره شد.")
    except (ValueError,TypeError) as exc:
        flash(str(exc))
    return redirect("/support/settings")



def _panel_client():
    from .config import load_config
    from .vpnui import VPNUIClient
    cfg=load_config()
    return VPNUIClient(cfg.panel_base_url,cfg.panel_username,cfg.panel_password,
                       cfg.verify_tls,cfg.dry_run)

def _ensure_tables(c):
    c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS promotion_codes(code TEXT PRIMARY KEY COLLATE NOCASE, discount_type TEXT NOT NULL CHECK(discount_type IN ('percent','fixed')), discount_value INTEGER NOT NULL CHECK(discount_value>0), max_uses INTEGER, starts_at TEXT, ends_at TEXT, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    c.execute("CREATE TABLE IF NOT EXISTS promotion_redemptions(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL COLLATE NOCASE, telegram_id INTEGER NOT NULL, order_id INTEGER NOT NULL UNIQUE, discount_amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'reserved', created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(code,telegram_id))")
    c.execute("CREATE INDEX IF NOT EXISTS idx_promotion_redemptions_code ON promotion_redemptions(code,status)")
    c.execute("CREATE TABLE IF NOT EXISTS customer_portal_tokens(token_hash TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_customer_portal_user ON customer_portal_tokens(telegram_id)")
    c.execute("CREATE TABLE IF NOT EXISTS support_messages(id INTEGER PRIMARY KEY AUTOINCREMENT,telegram_id INTEGER NOT NULL,message TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    c.execute("""CREATE TABLE IF NOT EXISTS support_replies(
        id INTEGER PRIMARY KEY AUTOINCREMENT,ticket_id INTEGER NOT NULL,
        actor_type TEXT NOT NULL CHECK(actor_type IN ('customer','admin','system')),
        actor_id TEXT NOT NULL DEFAULT '',message TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_support_replies_ticket ON support_replies(ticket_id,id)")
    c.execute("""CREATE TABLE IF NOT EXISTS support_macros(
        id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        body TEXT NOT NULL,created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS api_keys(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        key_hash TEXT NOT NULL UNIQUE, scopes_json TEXT NOT NULL DEFAULT '[]',
        created_by TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        last_used_at TEXT, revoked_at TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS web_audit(
        id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    # Keep the web service compatible when it starts before the bot's additive DB migration.
    account_columns={r[1] for r in c.execute("PRAGMA table_info(accounts)").fetchall()}
    if account_columns and "panel_id" not in account_columns:
        c.execute("ALTER TABLE accounts ADD COLUMN panel_id INTEGER")
    if account_columns and "representative_id" not in account_columns:
        c.execute("ALTER TABLE accounts ADD COLUMN representative_id INTEGER")
    order_columns={r[1] for r in c.execute("PRAGMA table_info(orders)").fetchall()}
    if order_columns and "panel_id" not in order_columns:
        c.execute("ALTER TABLE orders ADD COLUMN panel_id INTEGER")
    cols={r[1] for r in c.execute("PRAGMA table_info(support_messages)").fetchall()}
    if "admin_reply" not in cols:
        c.execute("ALTER TABLE support_messages ADD COLUMN admin_reply TEXT")
    if "replied_at" not in cols:
        c.execute("ALTER TABLE support_messages ADD COLUMN replied_at TEXT")
    if "status" not in cols:
        c.execute("ALTER TABLE support_messages ADD COLUMN status TEXT NOT NULL DEFAULT 'open'")
    if "priority" not in cols:
        c.execute("ALTER TABLE support_messages ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'")
    if "category" not in cols:
        c.execute("ALTER TABLE support_messages ADD COLUMN category TEXT NOT NULL DEFAULT 'general'")
    if "assigned_to" not in cols:
        c.execute("ALTER TABLE support_messages ADD COLUMN assigned_to TEXT NOT NULL DEFAULT ''")
    for column,definition in (
        ("sla_due_at","TEXT"),("first_response_at","TEXT"),("closed_at","TEXT"),
        ("satisfaction_score","INTEGER"),("satisfaction_comment","TEXT"),
        ("satisfaction_requested_at","TEXT"),("updated_at","TEXT")
    ):
        if column not in cols:
            c.execute(f"ALTER TABLE support_messages ADD COLUMN {column} {definition}")

    c.execute("""
        INSERT INTO support_replies(ticket_id,actor_type,actor_id,message,created_at)
        SELECT s.id,'customer',CAST(s.telegram_id AS TEXT),s.message,s.created_at
        FROM support_messages s
        WHERE NOT EXISTS(SELECT 1 FROM support_replies r WHERE r.ticket_id=s.id)
    """)
    c.execute("""
        INSERT INTO support_replies(ticket_id,actor_type,actor_id,message,created_at)
        SELECT s.id,'admin','legacy',s.admin_reply,COALESCE(s.replied_at,s.updated_at,s.created_at)
        FROM support_messages s
        WHERE s.admin_reply IS NOT NULL AND trim(s.admin_reply)<>''
          AND NOT EXISTS(SELECT 1 FROM support_replies r
                         WHERE r.ticket_id=s.id AND r.actor_type='admin')
    """)

def _audit(action, detail=""):
    with closing(db()) as c:
        _ensure_tables(c)
        c.execute("INSERT INTO web_audit(action,detail) VALUES(?,?)",
                  (action[:80], detail[:500]))
        c.commit()

def _setting(c, key, default=""):
    row=c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default

def _field(label, name, value="", kind="text", required=False, wide=False):
    req=" required" if required else ""
    span=' class="wide"' if wide else ""
    return (f'<div{span}><label>{escape(label)}</label>'
            f'<input class="field" type="{kind}" name="{name}" value="{escape(str(value), quote=True)}"{req}></div>')

@bp.get("/welcome")
@auth
def welcome_settings():
    default=("سلام به فروشگاه ما خوش آمدید 🌹\\n\\nلطفاً پلن و حجم مورد نظر خود را انتخاب کنید.\\n\\n"
             "حداکثر ۱۰ دقیقه بعد از ارسال رسید، اکانت شما تحویل داده می‌شود. ✅")
    with closing(db()) as c:
        _ensure_tables(c)
        value=_setting(c,"welcome_message",default)
    body=('<section class="glass panel"><h3>پیام خوش‌آمدگویی ربات</h3>'
          '<form method="post" action="/welcome"><input type="hidden" name="_csrf" value="'+token()+'">'
          '<div><label>متن پیام</label><textarea class="field" name="message" rows="9" '
          'style="width:100%;max-width:none;resize:vertical" maxlength="3500" required>'
          +escape(value)+'</textarea></div><p class="muted">متن در همان تنظیم مشترک ربات ذخیره می‌شود. '
          'می‌توانی از ایموجی، چند خط متن و لینک استفاده کنی.</p>'
          '<button class="btn">ذخیره پیام خوش‌آمد</button></form></section>')
    return page("مدیریت پیام خوش‌آمد",body)

@bp.post("/welcome")
@auth
def welcome_save():
    check()
    value=request.form.get("message","").strip()
    if not value or len(value)>3500:
        flash("متن پیام باید بین ۱ تا ۳۵۰۰ نویسه باشد.")
        return redirect("/welcome")
    with closing(db()) as c:
        _ensure_tables(c)
        c.execute("INSERT INTO settings(key,value) VALUES('welcome_message',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value",(value,))
        c.commit()
    _audit("welcome.update","welcome message updated")
    flash("پیام خوش‌آمد ذخیره شد؛ ربات از همین مقدار مشترک استفاده می‌کند.")
    return redirect("/welcome")

@bp.get("/admins")
@auth
def admin_users_page():
    if session.get("role")!="admin": abort(403)
    with closing(db()) as c:
        _ensure_tables(c)
        c.execute("CREATE TABLE IF NOT EXISTS admin_users(id INTEGER PRIMARY KEY AUTOINCREMENT,username TEXT NOT NULL UNIQUE COLLATE NOCASE,password_hash TEXT NOT NULL,permissions_json TEXT NOT NULL DEFAULT '[]',active INTEGER NOT NULL DEFAULT 1,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        rows=c.execute("SELECT id,username,permissions_json,active,created_at FROM admin_users ORDER BY id DESC").fetchall()
    permission_html=(
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="dashboard.view"> مشاهده داشبورد</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="orders.view"> مشاهده سفارش‌ها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="orders.manage"> مدیریت سفارش‌ها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="customers.view"> مشاهده مشتریان</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="customers.manage"> مدیریت پرونده مشتری و یادداشت‌ها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="accounts.view"> مشاهده اشتراک‌ها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="accounts.manage"> مدیریت اشتراک‌ها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="catalog.manage"> مدیریت پلن‌ها و سرویس‌ها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="finance.view"> مشاهده حسابداری و گزارش مالی</label>'+ 
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="finance.manage"> مدیریت پرداخت‌ها و ثبت هزینه</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="reports.view"> مشاهده گزارش‌ها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="promotions.manage"> مدیریت تخفیف‌ها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="support.manage"> مدیریت پشتیبانی</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="representatives.manage"> مدیریت نمایندگان</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="settings.manage"> تنظیمات پیام و ربات</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="monitoring.view"> پایش Inboundها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="audit.view"> مشاهده رخدادها</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="system.view"> مشاهده وضعیت سیستم</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="security.view"> مشاهده نشست‌ها و رخدادهای امنیتی</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="security.manage"> لغو نشست‌های کاربران</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="system.backup"> دریافت بکاپ</label>'+
          '<label style="display:inline-flex;gap:8px;align-items:center;margin:7px 12px 7px 0"><input type="checkbox" name="permissions" value="system.restore"> بازیابی بکاپ</label>'
    )
    body=('<section class="glass panel"><h3>افزودن مدیر یا اپراتور جدید</h3>'
          '<form method="post" action="/admins/add"><input type="hidden" name="_csrf" value="'+token()+'">'
          '<div class="form-grid"><div><label>نام کاربری</label><input class="field" name="username" pattern="[A-Za-z0-9_.-]{3,40}" maxlength="40" required></div>'
          '<div><label>رمز عبور اولیه (حداقل ۱۲ نویسه)</label><input class="field" type="password" name="password" minlength="12" maxlength="256" required></div></div>'
          '<h4>دسترسی‌های این حساب</h4><div class="glass panel">'+permission_html+'</div>'
          '<button class="btn">ایجاد حساب با دسترسی انتخاب‌شده</button></form>'
          '<p class="muted">این حساب مدیر کل نیست. فقط دسترسی‌های انتخاب‌شده را خواهد داشت. ورود دومرحله‌ای اضافه نشده است.</p></section>')
    body+='<section class="glass panel"><h3>مدیران و اپراتورها</h3>'
    if not rows: body+='<div class="empty">حساب مدیریتی جداگانه‌ای ساخته نشده است.</div>'
    else:
        body+='<table><tr><th>نام کاربری</th><th>دسترسی‌ها</th><th>وضعیت</th><th>ایجاد</th><th>عملیات</th></tr>'
        for row in rows:
            try: perms=json.loads(row["permissions_json"] or "[]")
            except (TypeError,ValueError): perms=[]
            body+=(f'<tr><td>{escape(row["username"])}</td><td>{len(perms)} دسترسی</td>'
                   f'<td>{"فعال" if row["active"] else "غیرفعال"}</td><td>{escape(str(row["created_at"]))}</td>'
                   f'<td><form method="post" action="/admins/{row["id"]}/toggle"><input type="hidden" name="_csrf" value="{token()}">'
                   f'<button class="btn">{"غیرفعال‌سازی" if row["active"] else "فعال‌سازی"}</button></form></td></tr>')
        body+='</table>'
    return page("مدیریت مدیران و دسترسی‌ها",body)


@bp.post("/admins/add")
@auth
def admin_user_add():
    if session.get("role")!="admin": abort(403)
    check()
    import re
    from werkzeug.security import generate_password_hash
    username=request.form.get("username","").strip()
    password=request.form.get("password","")
    allowed={"dashboard.view","orders.view","orders.manage","customers.view","customers.manage","accounts.view","accounts.manage","catalog.manage","finance.view","finance.manage","reports.view","promotions.manage","support.manage","representatives.manage","settings.manage","monitoring.view","audit.view","system.view","security.view","security.manage","system.backup","system.restore"}
    permissions=sorted(set(request.form.getlist("permissions")) & allowed)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,40}",username) or len(password)<12 or len(password)>256 or not permissions:
        flash("نام کاربری، رمز عبور یا دسترسی‌های انتخاب‌شده معتبر نیست.")
        return redirect("/admins")
    with closing(db()) as c:
        _ensure_tables(c)
        c.execute("CREATE TABLE IF NOT EXISTS admin_users(id INTEGER PRIMARY KEY AUTOINCREMENT,username TEXT NOT NULL UNIQUE COLLATE NOCASE,password_hash TEXT NOT NULL,permissions_json TEXT NOT NULL DEFAULT '[]',active INTEGER NOT NULL DEFAULT 1,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        try:
            c.execute("INSERT INTO admin_users(username,password_hash,permissions_json) VALUES(?,?,?)",
                      (username,generate_password_hash(password),json.dumps(permissions)))
            c.commit()
        except sqlite3.IntegrityError:
            flash("این نام کاربری قبلاً استفاده شده است.")
            return redirect("/admins")
    _audit("admin.create",f"staff account {username} created with {len(permissions)} permissions")
    flash("حساب مدیریتی جدید ایجاد شد.")
    return redirect("/admins")


@bp.post("/admins/<int:admin_id>/toggle")
@auth
def admin_user_toggle(admin_id):
    if session.get("role")!="admin": abort(403)
    check()
    with closing(db()) as c:
        cur=c.execute("UPDATE admin_users SET active=CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id=?",(admin_id,))
        c.commit()
    if not cur.rowcount: abort(404)
    _audit("admin.toggle",f"staff account {admin_id} toggled")
    flash("وضعیت حساب مدیریتی تغییر کرد؛ نشست‌های قبلی آن نیز در ورود بعدی بررسی می‌شوند.")
    return redirect("/admins")


API_SCOPES={"summary.read","orders.read","inbounds.read"}

def _api_key_for(scope):
    import hashlib
    header=request.headers.get("Authorization","")
    scheme,_,raw=header.partition(" ")
    if scheme.lower()!="bearer" or not raw or len(raw)>256: return None
    digest=hashlib.sha256(raw.encode("utf-8")).hexdigest()
    with closing(db()) as c:
        _ensure_tables(c)
        row=c.execute("SELECT id,scopes_json FROM api_keys WHERE key_hash=? AND revoked_at IS NULL",(digest,)).fetchone()
        if not row: return None
        try: scopes=set(json.loads(row["scopes_json"] or "[]"))
        except (TypeError,ValueError): scopes=set()
        if scope not in scopes: return None
        c.execute("UPDATE api_keys SET last_used_at=CURRENT_TIMESTAMP WHERE id=?",(row["id"],))
        c.commit()
        return int(row["id"])


@bp.get("/api/v1/summary")
def api_v1_summary():
    if not _api_key_for("summary.read"): return jsonify({"error":"unauthorized_or_scope_missing"}),401
    with closing(db()) as c:
        row=c.execute("""SELECT COUNT(*) total_orders,
            SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END) paid_orders,
            SUM(CASE WHEN status IN ('review','awaiting_receipt','processing') THEN 1 ELSE 0 END) pending_orders,
            COALESCE(SUM(CASE WHEN status='paid' THEN amount ELSE 0 END),0) revenue FROM orders""").fetchone()
        customers=c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        accounts=c.execute("SELECT COUNT(*) n FROM accounts WHERE status='active'").fetchone()["n"]
    return jsonify({"ok":True,"customers":int(customers),"active_accounts":int(accounts),
                    "orders":{"total":int(row["total_orders"] or 0),"paid":int(row["paid_orders"] or 0),
                              "pending":int(row["pending_orders"] or 0)},
                    "revenue_toman":int(row["revenue"] or 0)})


@bp.get("/api/v1/orders")
def api_v1_orders():
    if not _api_key_for("orders.read"): return jsonify({"error":"unauthorized_or_scope_missing"}),401
    try: limit=max(1,min(100,int(request.args.get("limit","50"))))
    except (TypeError,ValueError): return jsonify({"error":"invalid_limit"}),400
    with closing(db()) as c:
        rows=c.execute("SELECT id,telegram_id,username,protocol,volume_gb,months,amount,status,created_at FROM orders ORDER BY id DESC LIMIT ?",(limit,)).fetchall()
    return jsonify({"ok":True,"orders":[dict(x) for x in rows]})


@bp.get("/api/v1/inbounds")
def api_v1_inbounds():
    if not _api_key_for("inbounds.read"): return jsonify({"error":"unauthorized_or_scope_missing"}),401
    try:
        live=fetch_live_inbounds()
        data=[]
        for item in live or []:
            if not isinstance(item,dict): continue
            try: iid=int(item.get("id"))
            except (TypeError,ValueError): continue
            try: port=int(item.get("port") or 0)
            except (TypeError,ValueError): port=0
            data.append({"id":iid,"protocol":str(item.get("protocol") or "unknown").lower(),
                         "port":port,"remark":str(item.get("remark") or "")[:100],
                         "enabled":item.get("enable") in (True,1,"1")})
        return jsonify({"ok":True,"count":len(data),"inbounds":data})
    except Exception:
        app.logger.exception("API v1 inbound query failed")
        return jsonify({"ok":False,"status":"unknown","error":"vpn_panel_unavailable"}),503


@bp.get("/api-keys")
@auth
def api_keys_page():
    if session.get("role")!="admin": abort(403)
    with closing(db()) as c:
        _ensure_tables(c)
        rows=c.execute("SELECT id,name,scopes_json,created_at,last_used_at,revoked_at FROM api_keys ORDER BY id DESC").fetchall()
    fresh=session.pop("new_api_key",None)
    body='<section class="glass panel"><h3>ساخت کلید API</h3>'
    if fresh:
        body+=('<div class="flash">کلید جدید فقط همین یک‌بار نمایش داده می‌شود؛ آن را امن ذخیره کنید.'
               f'<p><code>{escape(fresh)}</code></p></div>')
    body+=('<form method="post" action="/api-keys/add"><input type="hidden" name="_csrf" value="'+token()+'">'
           '<div><label>نام کلید</label><input class="field" name="name" maxlength="80" required></div>'
           '<h4>محدوده دسترسی</h4>'
           '<label><input type="checkbox" name="scopes" value="summary.read"> آمار کلی</label> '
           '<label><input type="checkbox" name="scopes" value="orders.read"> سفارش‌ها (فقط خواندن)</label> '
           '<label><input type="checkbox" name="scopes" value="inbounds.read"> Inboundها (فقط خواندن)</label>'
           '<p><button class="btn">ساخت کلید امن</button></p></form>'
           '<p class="muted">کلید خام ذخیره نمی‌شود؛ فقط SHA-256 آن نگهداری می‌شود. کلیدها دسترسی نوشتن ندارند و قابل لغو هستند.</p></section>')
    body+='<section class="glass panel"><h3>کلیدهای API</h3>'
    if not rows: body+='<div class="empty">کلیدی ساخته نشده است.</div>'
    else:
        body+='<table><tr><th>نام</th><th>دسترسی‌ها</th><th>ساخته‌شده</th><th>آخرین استفاده</th><th>وضعیت</th><th>عملیات</th></tr>'
        for row in rows:
            try: scopes=json.loads(row["scopes_json"] or "[]")
            except (TypeError,ValueError): scopes=[]
            body+=(f'<tr><td>{escape(row["name"])}</td><td>{escape(", ".join(scopes))}</td>'
                   f'<td>{escape(str(row["created_at"]))}</td><td>{escape(str(row["last_used_at"] or "هرگز"))}</td>'
                   f'<td>{"لغوشده" if row["revoked_at"] else "فعال"}</td><td>')
            if not row["revoked_at"]:
                body+=(f'<form method="post" action="/api-keys/{int(row["id"])}/revoke"><input type="hidden" name="_csrf" value="{token()}">'
                       '<button class="btn">لغو کلید</button></form>')
            body+='</td></tr>'
        body+='</table>'
    return page("مدیریت API",body+'</section>')


@bp.post("/api-keys/add")
@auth
def api_key_add():
    if session.get("role")!="admin": abort(403)
    check()
    import hashlib,secrets
    name=request.form.get("name","").strip()[:80]
    scopes=sorted(set(request.form.getlist("scopes")) & API_SCOPES)
    if not name or not scopes:
        flash("نام و حداقل یک سطح دسترسی معتبر لازم است."); return redirect("/api-keys")
    raw="amin_"+secrets.token_urlsafe(36)
    digest=hashlib.sha256(raw.encode("utf-8")).hexdigest()
    with closing(db()) as c:
        _ensure_tables(c)
        c.execute("INSERT INTO api_keys(name,key_hash,scopes_json,created_by) VALUES(?,?,?,?)",
                  (name,digest,json.dumps(scopes),str(session.get("staff_username") or os.getenv("WEB_ADMIN_USER","admin"))[:80]))
        c.commit()
    session["new_api_key"]=raw
    _audit("api.key.create",f"API key created: {name}; scopes={','.join(scopes)}")
    return redirect("/api-keys")


@bp.post("/api-keys/<int:key_id>/revoke")
@auth
def api_key_revoke(key_id):
    if session.get("role")!="admin": abort(403)
    check()
    with closing(db()) as c:
        cur=c.execute("UPDATE api_keys SET revoked_at=CURRENT_TIMESTAMP WHERE id=? AND revoked_at IS NULL",(key_id,))
        c.commit()
    if not cur.rowcount: abort(404)
    _audit("api.key.revoke",f"API key {key_id} revoked")
    flash("کلید API لغو شد.")
    return redirect("/api-keys")


@bp.get("/promotions")
@auth
def promotions_page():
    with closing(db()) as c:
        _ensure_tables(c)
        rows=c.execute("SELECT p.*,COUNT(CASE WHEN r.status IN ('reserved','used') THEN 1 END) uses FROM promotion_codes p LEFT JOIN promotion_redemptions r ON r.code=p.code GROUP BY p.code ORDER BY p.created_at DESC").fetchall()
        reward_amount=_setting(c,"referral_reward_amount","10000")
    body=(f'<section class="glass panel"><h3>تنظیم پاداش معرفی دوستان</h3><form method="post" action="/promotions/referral-reward" class="form-grid">'
          f'<input type="hidden" name="_csrf" value="{token()}">'
          f'<div><label>اعتبار کیف پول به ازای اولین خرید موفق دوست (تومان)</label><input class="field" type="number" name="reward_amount" min="0" max="100000000" value="{escape(str(reward_amount),quote=True)}" required></div>'
          '<div><button class="btn">ذخیره مبلغ پاداش</button></div></form>'
          '<p class="muted">پاداش فقط یک‌بار و پس از پرداخت و ساخت موفق اولین سفارش مشتری معرفی‌شده ثبت می‌شود.</p></section>')
    body+=('<section class="glass panel"><h3>ساخت کد تخفیف</h3><form method="post" action="/promotions/add" class="form-grid">'
          f'<input type="hidden" name="_csrf" value="{token()}">'
          '<div><label>کد تخفیف</label><input class="field" name="code" pattern="[A-Za-z0-9_-]{3,40}" maxlength="40" required></div>'
          '<div><label>نوع تخفیف</label><select class="field" name="discount_type"><option value="percent">درصدی</option><option value="fixed">مبلغ ثابت (تومان)</option></select></div>'
          '<div><label>مقدار تخفیف</label><input class="field" type="number" name="discount_value" min="1" max="1000000000" required></div>'
          '<div><label>حداکثر استفاده (۰ = نامحدود)</label><input class="field" type="number" name="max_uses" min="0" max="1000000"></div>'
          '<div><label>شروع کمپین</label><input class="field" type="datetime-local" name="starts_at"></div>'
          '<div><label>پایان کمپین</label><input class="field" type="datetime-local" name="ends_at"></div>'
          '<div><button class="btn">ایجاد کد تخفیف</button></div></form>'
          '<p class="muted">کدها هنگام ثبت سفارش رزرو می‌شوند و پس از پرداخت موفق قطعی خواهند شد.</p></section>')
    body+='<section class="glass panel"><h3>کمپین‌ها و کدها</h3>'
    if not rows: body+='<div class="empty">هنوز کد تخفیفی ایجاد نشده است.</div>'
    else:
        body+='<table><tr><th>کد</th><th>تخفیف</th><th>استفاده</th><th>محدودیت</th><th>وضعیت</th><th>عملیات</th></tr>'
        for r in rows:
            amount=(f'{r["discount_value"]}٪' if r["discount_type"]=="percent" else f'{int(r["discount_value"]):,} تومان')
            limit=str(r["max_uses"]) if int(r["max_uses"] or 0)>0 else "نامحدود"
            body+=(f'<tr><td><b>{escape(r["code"])}</b></td><td>{amount}</td><td>{r["uses"]}</td><td>{limit}</td>'
                   f'<td>{"فعال" if r["enabled"] else "غیرفعال"}</td><td>'
                   f'<form method="post" action="/promotions/{escape(r["code"],quote=True)}/toggle"><input type="hidden" name="_csrf" value="{token()}">'
                   f'<button class="btn">{"غیرفعال‌سازی" if r["enabled"] else "فعال‌سازی"}</button></form></td></tr>')
        body+='</table>'
    return page("تخفیف‌ها و کمپین‌ها",body)


@bp.post("/promotions/referral-reward")
@auth
def referral_reward_save():
    check()
    try:
        amount=int(request.form.get("reward_amount",""))
        if not 0<=amount<=100000000: raise ValueError()
    except (ValueError,TypeError):
        flash("مبلغ پاداش باید بین صفر تا ۱۰۰ میلیون تومان باشد.")
        return redirect("/promotions")
    with closing(db()) as c:
        _ensure_tables(c)
        c.execute("INSERT INTO settings(key,value) VALUES('referral_reward_amount',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(amount),))
        c.commit()
    _audit("referral.reward.update",f"customer referral reward set to {amount}")
    flash("مبلغ پاداش معرفی دوستان ذخیره شد.")
    return redirect("/promotions")


@bp.post("/promotions/add")
@auth
def promotion_add():
    check()
    import re
    code=request.form.get("code","").strip().upper()
    kind=request.form.get("discount_type","")
    try:
        value=int(request.form.get("discount_value",""))
        limit_raw=request.form.get("max_uses","").strip()
        limit=int(limit_raw) if limit_raw else None
        start=request.form.get("starts_at","").strip().replace("T"," ") or None
        end=request.form.get("ends_at","").strip().replace("T"," ") or None
        if not re.fullmatch(r"[A-Z0-9_-]{3,40}",code): raise ValueError()
        if kind not in ("percent","fixed") or value<1 or value>1000000000: raise ValueError()
        if kind=="percent" and value>90: raise ValueError()
        if limit is not None and not 0<=limit<=1000000: raise ValueError()
        if limit == 0: limit = None
        if start and end and start>=end: raise ValueError()
        with closing(db()) as c:
            _ensure_tables(c)
            c.execute("INSERT INTO promotion_codes(code,discount_type,discount_value,max_uses,starts_at,ends_at) VALUES(?,?,?,?,?,?)",(code,kind,value,limit,start,end))
            c.commit()
        _audit("promotion.create",f"promotion {code} created")
        flash("کد تخفیف ایجاد شد.")
    except sqlite3.IntegrityError:
        flash("این کد قبلاً ثبت شده است.")
    except (ValueError,TypeError):
        flash("اطلاعات کمپین نامعتبر است.")
    return redirect("/promotions")


@bp.post("/promotions/<code>/toggle")
@auth
def promotion_toggle(code):
    check()
    with closing(db()) as c:
        _ensure_tables(c)
        cur=c.execute("UPDATE promotion_codes SET enabled=CASE enabled WHEN 1 THEN 0 ELSE 1 END WHERE code=?",(code,))
        c.commit()
    if not cur.rowcount: abort(404)
    _audit("promotion.toggle",f"promotion {code} toggled")
    flash("وضعیت کد تخفیف تغییر کرد.")
    return redirect("/promotions")


@bp.get("/monitoring")
@auth
def inbound_monitoring():
    checked_at=datetime.now().astimezone().isoformat(timespec="seconds")
    error=None
    rows=[]
    try:
        live=fetch_live_inbounds()
        for item in live or []:
            if not isinstance(item,dict): continue
            try: iid=int(item.get("id"))
            except (TypeError,ValueError): continue
            try: port=int(item.get("port") or 0)
            except (TypeError,ValueError): port=0
            enabled=item.get("enable") in (True,1,"1")
            rows.append({"id":iid,"protocol":str(item.get("protocol") or "unknown").lower(),
                         "port":port,"remark":str(item.get("remark") or "")[:100],
                         "enabled":enabled,"status":"enabled" if enabled else "disabled"})
    except Exception:
        app.logger.exception("live inbound monitoring request failed")
        error="اتصال یا API پنل پاسخ نداد؛ وضعیت Inboundها نامشخص است و نباید آن‌ها را Down تلقی کرد."
    enabled_count=sum(1 for x in rows if x["enabled"])
    body='<section class="grid">'
    stats=[("وضعیت اتصال پنل","نامشخص" if error else "متصل"),
           ("کل Inboundها",len(rows)),("فعال",enabled_count),("غیرفعال",len(rows)-enabled_count)]
    body+=''.join(f'<article class="glass stat"><small>{escape(k)}</small><strong>{escape(str(v))}</strong></article>' for k,v in stats)
    body+='</section><section class="glass panel"><h3>پایش Inboundهای VPN-UI</h3>'
    body+=f'<p class="muted">آخرین بررسی: {escape(checked_at)}</p>'
    if error: body+=f'<div class="flash">{escape(error)}</div>'
    elif not rows: body+='<div class="empty">API پنل پاسخ داد اما Inboundی گزارش نکرد.</div>'
    else:
        body+='<table><tr><th>ID</th><th>پروتکل</th><th>پورت</th><th>توضیح</th><th>وضعیت گزارش‌شده</th></tr>'
        for row in rows:
            body+=(f'<tr><td>#{row["id"]}</td><td>{escape(row["protocol"].upper())}</td><td>{row["port"]}</td>'
                   f'<td>{escape(row["remark"] or "—")}</td><td>{"فعال" if row["enabled"] else "غیرفعال"}</td></tr>')
        body+='</table>'
    body+='<p class="muted">این پایش فقط‌خواندنی است؛ وضعیت غیرفعال با قطع API اشتباه گرفته نمی‌شود و هیچ Inbound یا سرویسی به‌صورت خودکار restart نمی‌شود.</p>'
    body+='<a class="btn" href="/monitoring">بررسی دوباره</a></section>'
    return page("پایش هوشمند Inboundها",body)


@bp.get("/api/inbound-health")
@auth
def inbound_health_api():
    checked_at=datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        live=fetch_live_inbounds()
        rows=[]
        for item in live or []:
            if not isinstance(item,dict): continue
            try: iid=int(item.get("id"))
            except (TypeError,ValueError): continue
            try: port=int(item.get("port") or 0)
            except (TypeError,ValueError): port=0
            enabled=item.get("enable") in (True,1,"1")
            rows.append({"id":iid,"protocol":str(item.get("protocol") or "unknown").lower(),
                         "port":port,"remark":str(item.get("remark") or "")[:100],
                         "enabled":enabled,"status":"enabled" if enabled else "disabled"})
        return jsonify({"ok":True,"checked_at":checked_at,"count":len(rows),
                        "enabled":sum(1 for x in rows if x["enabled"]),"inbounds":rows})
    except Exception:
        app.logger.exception("inbound health API failed")
        return jsonify({"ok":False,"checked_at":checked_at,"status":"unknown",
                        "error":"VPN-UI API unavailable; inbound state is unknown"}),503


def _ensure_dynamic_service_description(conn):
    columns={row["name"] for row in conn.execute("PRAGMA table_info(dynamic_services)").fetchall()}
    if "description" not in columns:
        conn.execute("ALTER TABLE dynamic_services ADD COLUMN description TEXT NOT NULL DEFAULT ''")
    if "discount_from_gb" not in columns:
        conn.execute("ALTER TABLE dynamic_services ADD COLUMN discount_from_gb INTEGER NOT NULL DEFAULT 0")
    if "discount_rate" not in columns:
        conn.execute("ALTER TABLE dynamic_services ADD COLUMN discount_rate INTEGER NOT NULL DEFAULT 0")
    conn.execute("UPDATE dynamic_services SET discount_from_gb=50,discount_rate=7500 WHERE rate=10000 AND discount_from_gb=0 AND discount_rate=0")
    conn.commit()


@bp.get("/services")
@auth
def dynamic_service_admin():
    with closing(db()) as c:
        _ensure_dynamic_service_description(c)
        ensure_catalog_order_schema(c)
        rows=c.execute("SELECT * FROM dynamic_services ORDER BY sort_order,code").fetchall()
    inbound_error=None
    try:
        live=fetch_live_inbounds()
    except Exception:
        app.logger.exception("could not load live Inbounds for dynamic services")
        live=[]; inbound_error="دریافت Inboundها از VPN-UI ناموفق بود؛ اتصال پنل را بررسی کنید."
    normalized=[]
    for item in live or []:
        if not isinstance(item,dict): continue
        try: iid=int(item.get("id"))
        except (TypeError,ValueError): continue
        proto=str(item.get("protocol") or "unknown").strip().lower()
        try: port=int(item.get("port") or 0)
        except (TypeError,ValueError): port=0
        enabled=item.get("enable") in (True,1,"1")
        normalized.append({"id":iid,"protocol":proto,"port":port,
                           "remark":str(item.get("remark") or "")[:100],"enable":enabled})
    saleable=[x for x in normalized if x["enable"] and x["protocol"] in SUPPORTED_PLAN_PROTOCOLS]
    add_options=''.join(
        f'<option value="{x["id"]}" data-protocol="{escape(x["protocol"],quote=True)}" '
        f'{" " if x["enable"] and x["protocol"] in SUPPORTED_PLAN_PROTOCOLS else "disabled "}>'
        f'#{x["id"]} · {escape(x["protocol"].upper())} · {x["port"]} · {escape(x["remark"] or "بدون توضیح")}'
        f'{" · غیرفعال" if not x["enable"] else ""}'
        f'{" · هنوز قابل فروش نیست" if x["protocol"] not in SUPPORTED_PLAN_PROTOCOLS else ""}</option>'
        for x in normalized)
    body='<section class="glass panel"><h3>افزودن سرویس حجمی</h3>'
    if not saleable:
        body+='<div class="flash">هیچ Inbound فعال و قابل‌فروش برای موتور فعلی پیدا نشد.</div>'
    body+=('<form method="post" action="/services/add" class="form-grid">'
           f'<input type="hidden" name="_csrf" value="{token()}">'
           '<div><label>کد یکتا</label><input class="field" name="code" pattern="[A-Za-z0-9_-]{2,40}" required placeholder="volume-vless-2m"></div>'
           '<div><label>Inbound واقعی پنل</label><select class="field" id="service-inbound" name="inbound_id" required>'
           '<option value="">انتخاب Inbound</option>'+add_options+'</select></div>'
           '<div><label>پروتکل</label><input class="field" id="service-protocol-label" readonly value="از Inbound انتخاب می‌شود"></div>'
           '<div><label>نرخ هر گیگابایت در هر ماه (تومان)</label><input class="field" type="number" name="rate" min="1" max="10000000" required></div>'
           '<div><label>مدت (ماه)</label><input class="field" type="number" name="months" min="1" max="36" value="1" required></div>'
           '<div><label>حداقل حجم (GB)</label><input class="field" type="number" name="min_gb" min="1" max="1000" value="1" required></div>'
           '<div><label>حداکثر حجم (GB؛ صفر = بدون سقف)</label><input class="field" type="number" name="max_gb" min="0" max="1000" value="100" required></div>'
           '<div><label>آستانه تخفیف حجمی (GB؛ صفر = غیرفعال)</label><input class="field" type="number" name="discount_from_gb" min="0" max="10000" value="50"></div>'
           '<div><label>نرخ هر گیگ از آستانه به بالا (تومان)</label><input class="field" type="number" name="discount_rate" min="0" max="10000000" value="7500"></div>'
           '<div class="wide"><label>توضیحات سرویس (اختیاری، حداکثر ۱۰۰۰ نویسه)</label><textarea class="field" name="description" maxlength="1000" rows="3" placeholder="مثلاً مناسب اندروید و ویندوز"></textarea></div>'
           '<div><label>انتقال OpenVPN</label><select class="field" name="transport"><option value="udp">UDP</option><option value="tcp">TCP</option></select></div>'
           '<div><button class="btn" '+("disabled" if not saleable else "")+'>＋ افزودن سرویس حجمی</button></div></form>'
           '<script>const s=document.getElementById("service-inbound"),p=document.getElementById("service-protocol-label");s.addEventListener("change",()=>{const o=s.selectedOptions[0];p.value=o&&o.dataset.protocol?o.dataset.protocol.toUpperCase():"از Inbound انتخاب می‌شود";});</script></section>')
    body+='<section class="glass panel"><h3>تمام Inboundهای موجود در VPN-UI</h3>'
    if inbound_error: body+='<p class="flash">'+escape(inbound_error)+'</p>'
    elif normalized:
        body+='<table><tr><th>ID</th><th>پروتکل</th><th>پورت</th><th>توضیح</th><th>وضعیت</th><th>وضعیت فروش</th></tr>'
        for x in normalized:
            supported=x["protocol"] in SUPPORTED_PLAN_PROTOCOLS
            body+=(f'<tr><td>#{x["id"]}</td><td>{escape(x["protocol"].upper())}</td><td>{x["port"]}</td>'
                   f'<td>{escape(x["remark"] or "—")}</td><td>{"فعال" if x["enable"] else "غیرفعال"}</td>'
                   f'<td>{"قابل انتخاب" if supported and x["enable"] else "فقط نمایش"}</td></tr>')
        body+='</table>'
    else: body+='<div class="empty">VPN-UI هیچ Inboundی برنگرداند.</div>'
    body+='</section><section class="grid">'
    for r in rows:
        code=escape(str(r["code"]),quote=True)
        choices=''.join(
            f'<option value="{x["id"]}" {"selected" if x["id"]==r["inbound_id"] else ""}>'
            f'#{x["id"]} · {escape(x["protocol"].upper())} · {x["port"]}</option>'
            for x in saleable if x["protocol"]==r["protocol"])
        body+=(f'<article class="glass panel"><div style="display:flex;justify-content:space-between"><b>{escape(r["protocol"].upper())}</b><span class="pill">{"فعال" if r["enabled"] else "غیرفعال"}</span></div>'
          f'<form method="post" action="/services/{code}" class="form-grid" style="grid-template-columns:repeat(2,minmax(0,1fr))"><input type="hidden" name="_csrf" value="{token()}">'
          f'<div class="wide"><label>Inbound فعال همین پروتکل</label><select class="field" name="inbound_id" required>{choices}</select></div>'
          f'<div><label>قیمت هر گیگ در ماه (تومان)</label><input class="field" type="number" name="rate" min="1" max="10000000" value="{r["rate"]}" required></div>'
          f'<div><label>مدت (ماه)</label><input class="field" type="number" name="months" min="1" max="36" value="{r["months"]}" required></div>'
          f'<div><label>حداقل حجم قابل انتخاب (GB)</label><input class="field" type="number" name="min_gb" min="1" max="1000" value="{r["min_gb"]}" required></div>'
          f'<div><label>حداکثر حجم قابل انتخاب (GB؛ صفر = بدون سقف)</label><input class="field" type="number" name="max_gb" min="0" max="1000" value="{r["max_gb"]}" required></div>'
          f'<div><label>آستانه تخفیف حجمی (GB؛ صفر = غیرفعال)</label><input class="field" type="number" name="discount_from_gb" min="0" max="10000" value="{r["discount_from_gb"]}" required></div>'
          f'<div><label>نرخ هر گیگ از آستانه به بالا (تومان)</label><input class="field" type="number" name="discount_rate" min="0" max="10000000" value="{r["discount_rate"]}" required></div>'
          f'<div class="wide"><label>توضیحات سرویس (حداکثر ۱۰۰۰ نویسه)</label><textarea class="field" name="description" maxlength="1000" rows="3">{escape(str(r["description"] or ""))}</textarea></div>'
          f'<div><label>انتقال</label><select class="field" name="transport"><option value="udp" {"selected" if r["transport"]=="udp" else ""}>UDP</option><option value="tcp" {"selected" if r["transport"]=="tcp" else ""}>TCP</option></select></div>'
          f'<div><label>وضعیت</label><select class="field" name="enabled"><option value="1" {"selected" if r["enabled"] else ""}>فعال</option><option value="0" {"selected" if not r["enabled"] else ""}>غیرفعال</option></select></div>'
          f'<div><button class="btn">ذخیره تغییرات</button></div></form>'
          f'<form method="post" action="/services/{code}/order" style="display:flex;align-items:end;gap:6px;flex-wrap:wrap"><input type="hidden" name="_csrf" value="{token()}"><div><label>شماره ترتیب نمایش</label><input class="field" type="number" name="position" min="1" max="{len(rows)}" value="{r["sort_order"]}" required style="width:90px"></div><button class="btn" type="submit">ثبت ترتیب</button></form>'
          f'<form method="post" action="/services/{code}/delete" onsubmit="return confirm(\'سرویس غیرفعال شود؟\')"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">حذف / غیرفعال‌سازی</button></form></article>')
    if not rows: body+='<div class="empty">سرویس حجمی تعریف نشده است.</div>'
    return page("مدیریت سرویس‌های حجمی",body+'</section>')

@bp.post("/services/<code>/order")
@auth
def dynamic_service_set_order(code):
    check()
    try:
        position=int(request.form.get("position",""))
        with closing(db()) as conn:
            ensure_catalog_order_schema(conn)
            if not set_catalog_item_order(conn,"dynamic_services",code,position):
                flash("سرویس حجمی پیدا نشد.")
            else:
                flash("شماره ترتیب نمایش سرویس حجمی ذخیره شد.")
    except (TypeError,ValueError) as exc:
        flash(str(exc) if str(exc).startswith("position must be") else "شماره ترتیب نامعتبر است.")
    return redirect("/services")


@bp.post("/services/add")
@auth
def dynamic_service_add():
    check()
    import re
    try:
        code=request.form.get("code","").strip()
        inbound_id=int(request.form.get("inbound_id",""))
        rate=int(request.form.get("rate","")); months=int(request.form.get("months",""))
        minimum=int(request.form.get("min_gb","")); maximum=int(request.form.get("max_gb",""))
        discount_from=int(request.form.get("discount_from_gb",0) or 0); discount_rate=int(request.form.get("discount_rate",0) or 0)
        description=request.form.get("description","").strip()
        if len(description)>1000: raise ValueError("توضیحات حداکثر ۱۰۰۰ نویسه باشد.")
        transport=request.form.get("transport","udp")
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,40}",code): raise ValueError("کد سرویس نامعتبر است.")
        if not (1<=rate<=10000000 and 1<=months<=36 and 1<=minimum<=1000 and (maximum==0 or minimum<=maximum<=1000) and 0<=discount_from<=10000 and ((discount_from==0 and discount_rate==0) or (discount_from>0 and 1<=discount_rate<rate))): raise ValueError("مقادیر قیمت، مدت، حجم یا تخفیف نامعتبر است.")
        if transport not in ("tcp","udp"): raise ValueError("نوع انتقال نامعتبر است.")
        from .web import live_plan_inbounds, saleable_inbounds
        selected=next((x for x in saleable_inbounds(live_plan_inbounds()) if x["id"]==inbound_id),None)
        if not selected: raise ValueError("Inbound انتخابی در پنل فعال نیست یا موتور فروش فعلی از آن پشتیبانی نمی‌کند.")
        if selected["protocol"]!="openvpn": transport="udp"
        with closing(db()) as c:
            _ensure_dynamic_service_description(c)
            c.execute("INSERT INTO dynamic_services(code,protocol,inbound_id,months,rate,min_gb,max_gb,enabled,transport,description,discount_from_gb,discount_rate) VALUES(?,?,?,?,?,?,?,1,?,?,?,?)",
                      (code,selected["protocol"],inbound_id,months,rate,minimum,maximum,transport,description,discount_from,discount_rate))
            c.commit()
        _audit("service.create",f"dynamic service {code} created")
        flash("سرویس حجمی جدید اضافه شد.")
    except sqlite3.IntegrityError:
        flash("کد سرویس تکراری است.")
    except (ValueError,TypeError) as exc:
        flash(str(exc) or "اطلاعات سرویس نامعتبر است.")
    except Exception:
        app.logger.exception("dynamic service creation failed")
        flash("ساخت سرویس ناموفق بود؛ اتصال پنل را بررسی کنید.")
    return redirect("/services")

@bp.post("/services/<code>")
@auth
def dynamic_service_update(code):
    check()
    try:
        rate=int(request.form["rate"]); months=int(request.form["months"])
        minimum=int(request.form["min_gb"]); maximum=int(request.form["max_gb"])
        discount_from=int(request.form.get("discount_from_gb",0) or 0); discount_rate=int(request.form.get("discount_rate",0) or 0)
        enabled=int(request.form["enabled"]); inbound_id=int(request.form["inbound_id"])
        description=request.form.get("description","").strip()
        if len(description)>1000: raise ValueError()
        transport=request.form.get("transport","udp")
        if not (1<=rate<=10000000 and 1<=months<=36 and 1<=minimum<=1000 and (maximum==0 or minimum<=maximum<=1000) and enabled in (0,1) and 0<=discount_from<=10000 and ((discount_from==0 and discount_rate==0) or (discount_from>0 and 1<=discount_rate<rate))):
            raise ValueError()
        if transport not in ("tcp","udp"): raise ValueError()
        with closing(db()) as c:
            _ensure_dynamic_service_description(c)
            old=c.execute("SELECT protocol FROM dynamic_services WHERE code=?",(code,)).fetchone()
        if not old: abort(404)
        from .web import live_plan_inbounds, saleable_inbounds
        selected=next((x for x in saleable_inbounds(live_plan_inbounds()) if x["id"]==inbound_id),None)
        if not selected or selected["protocol"]!=old["protocol"]:
            raise ValueError("Inbound باید فعال و هم‌پروتکل با سرویس باشد.")
        if old["protocol"]!="openvpn": transport="udp"
        with closing(db()) as c:
            cur=c.execute("UPDATE dynamic_services SET inbound_id=?,rate=?,months=?,min_gb=?,max_gb=?,enabled=?,transport=?,description=?,discount_from_gb=?,discount_rate=? WHERE code=?",
                          (inbound_id,rate,months,minimum,maximum,enabled,transport,description,discount_from,discount_rate,code))
            c.commit()
        if not cur.rowcount: abort(404)
        _audit("service.update",f"dynamic service {code} updated")
        flash("سرویس حجمی ذخیره شد.")
    except (ValueError,KeyError):
        flash("مقادیر سرویس یا Inbound انتخابی نامعتبر است.")
    return redirect("/services")

@bp.post("/services/<code>/delete")
@auth
def dynamic_service_delete(code):
    check()
    with closing(db()) as c:
        cur=c.execute("UPDATE dynamic_services SET enabled=0 WHERE code=?",(code,))
        c.commit()
    if not cur.rowcount: abort(404)
    _audit("service.disable",f"dynamic service {code} disabled; record preserved")
    flash("سرویس غیرفعال شد؛ سابقه آن حفظ شد.")
    return redirect("/services")

def _report_filters():
    from datetime import date
    start=request.args.get("from","").strip()
    end=request.args.get("to","").strip()
    status=request.args.get("status","all").strip()
    for value in (start,end):
        if value:
            try: date.fromisoformat(value)
            except ValueError: abort(400,"تاریخ باید با قالب YYYY-MM-DD باشد.")
    if start and end and start>end:
        abort(400,"تاریخ شروع نباید بعد از تاریخ پایان باشد.")
    if status not in ("all","paid","pending","rejected"):
        abort(400,"فیلتر وضعیت نامعتبر است.")
    clauses=[]; params=[]
    if start: clauses.append("date(updated_at)>=date(?)"); params.append(start)
    if end: clauses.append("date(updated_at)<=date(?)"); params.append(end)
    if status=="paid": clauses.append("status='paid'")
    elif status=="pending": clauses.append("status IN ('review','awaiting_receipt','processing','provisioning_unknown')")
    elif status=="rejected": clauses.append("status='rejected'")
    where=(" WHERE "+" AND ".join(clauses)) if clauses else ""
    return start,end,status,where,params


def _report_rows(c, where, params):
    return c.execute(
        "SELECT id,telegram_id,username,protocol,volume_gb,months,amount,status,"
        "date(updated_at) AS report_day,created_at,updated_at "
        "FROM orders"+where+" ORDER BY id DESC LIMIT 10000",params
    ).fetchall()


@bp.get("/reports")
@auth
def reports():
    start,end,status,where,params=_report_filters()
    with closing(db()) as c:
        rows=_report_rows(c,where,params)
    paid=[r for r in rows if r["status"]=="paid"]
    pending=sum(1 for r in rows if r["status"] in ("review","awaiting_receipt","processing","provisioning_unknown"))
    daily={}
    for row in paid:
        day=str(row["report_day"] or "نامشخص")
        item=daily.setdefault(day,[0,0])
        item[0]+=1; item[1]+=int(row["amount"] or 0)
    stats=[("سفارش‌های بازه",len(rows)),("پرداخت‌شده",len(paid)),
           ("در انتظار",pending),("درآمد پرداخت‌شده",f"{sum(int(r['amount'] or 0) for r in paid):,} تومان")]
    body='<section class="glass panel"><form method="get" action="/reports" class="form-grid">'
    body+='<div><label>از تاریخ</label><input class="field" type="date" name="from" value="'+escape(start,quote=True)+'"></div>'
    body+='<div><label>تا تاریخ</label><input class="field" type="date" name="to" value="'+escape(end,quote=True)+'"></div>'
    body+='<div><label>وضعیت سفارش</label><select class="field" name="status">'
    for value,label in (("all","همه وضعیت‌ها"),("paid","پرداخت‌شده"),("pending","در انتظار"),("rejected","ردشده")):
        body+=f'<option value="{value}" {"selected" if status==value else ""}>{label}</option>'
    body+='</select></div><div><button class="btn">اعمال فیلتر</button> '
    query=request.query_string.decode("ascii","ignore")
    body+='<a class="btn" href="/reports/export.xlsx'+("?"+escape(query,quote=True) if query else "")+'">دریافت فایل Excel</a></div></form></section>'
    body+='<section class="grid">'+''.join(f'<div class="glass stat"><small>{escape(str(k))}</small><strong>{escape(str(v))}</strong></div>' for k,v in stats)+'</section>'
    body+='<section class="glass panel"><h3>گزارش روزانه فروش موفق</h3><table><tr><th>روز</th><th>تعداد سفارش موفق</th><th>درآمد</th></tr>'
    body+=''.join(f'<tr><td>{escape(day)}</td><td>{count}</td><td>{amount:,} تومان</td></tr>' for day,(count,amount) in sorted(daily.items(),reverse=True)) or '<tr><td colspan="3">داده‌ای موجود نیست.</td></tr>'
    body+='</table></section><section class="glass panel"><h3>سفارش‌های بازه انتخاب‌شده</h3><table><tr><th>شماره</th><th>شناسه مشتری</th><th>نام کاربری</th><th>پروتکل</th><th>حجم</th><th>ماه</th><th>مبلغ</th><th>وضعیت</th><th>تاریخ</th></tr>'
    body+=''.join(f'<tr><td>{r["id"]}</td><td>{r["telegram_id"]}</td><td>{escape(str(r["username"] or ""))}</td><td>{escape(str(r["protocol"] or ""))}</td><td>{r["volume_gb"]}</td><td>{r["months"]}</td><td>{int(r["amount"] or 0):,}</td><td>{escape(str(r["status"]))}</td><td>{escape(str(r["report_day"] or ""))}</td></tr>' for r in rows[:300]) or '<tr><td colspan="9">سفارشی وجود ندارد.</td></tr>'
    body+='</table><p class="muted">حداکثر ۳۰۰ سفارش در صفحه نمایش داده می‌شود؛ خروجی Excel تا ۱۰٬۰۰۰ سفارش را شامل می‌شود.</p></section>'
    return page("گزارش تحلیلی فروش",body)


@bp.get("/reports/export.xlsx")
@auth
def reports_export_xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    start,end,status,where,params=_report_filters()
    with closing(db()) as c:
        rows=_report_rows(c,where,params)
    paid=[r for r in rows if r["status"]=="paid"]
    wb=Workbook()
    summary=wb.active; summary.title="خلاصه فروش"
    summary.append(["گزارش AMIN SALES"])
    summary.append(["از تاریخ",start or "ابتدای سوابق","تا تاریخ",end or "امروز","فیلتر",status])
    summary.append(["تعداد سفارش",len(rows)])
    summary.append(["سفارش پرداخت‌شده",len(paid)])
    summary.append(["درآمد پرداخت‌شده (تومان)",sum(int(r["amount"] or 0) for r in paid)])
    summary.append([])
    summary.append(["روز","تعداد فروش موفق","درآمد (تومان)"])
    daily={}
    for row in paid:
        day=str(row["report_day"] or "نامشخص")
        item=daily.setdefault(day,[0,0]); item[0]+=1; item[1]+=int(row["amount"] or 0)
    for day,(count,amount) in sorted(daily.items(),reverse=True):
        summary.append([day,count,amount])
    details=wb.create_sheet("سفارش‌ها")
    details.append(["شماره سفارش","شناسه تلگرام","نام کاربری","پروتکل","حجم GB","مدت ماه","مبلغ تومان","وضعیت","تاریخ ثبت","آخرین تغییر"])
    for row in rows:
        details.append([row["id"],row["telegram_id"],row["username"],row["protocol"],
                        row["volume_gb"],row["months"],row["amount"],row["status"],
                        row["created_at"],row["updated_at"]])
    for sheet in wb.worksheets:
        sheet.freeze_panes="A2"
        sheet.auto_filter.ref=sheet.dimensions
        for cell in sheet[1]:
            cell.font=Font(bold=True,color="FFFFFF")
            cell.fill=PatternFill("solid",fgColor="17324D")
            cell.alignment=Alignment(horizontal="center")
        for column in sheet.columns:
            letter=column[0].column_letter
            width=min(34,max(12,max((len(str(cell.value or "")) for cell in column),default=10)+2))
            sheet.column_dimensions[letter].width=width
    output=BytesIO(); wb.save(output); output.seek(0)
    _audit("reports.export",f"xlsx export rows={len(rows)} status={status}")
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    return send_file(output,mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True,download_name=f"amin-sales-report-{stamp}.xlsx")

@bp.get("/portal/<token_value>")
def customer_portal(token_value):
    import hashlib
    digest=hashlib.sha256(token_value.encode("utf-8")).hexdigest()
    with closing(db()) as c:
        _ensure_tables(c)
        grant=c.execute(
            "SELECT telegram_id FROM customer_portal_tokens WHERE token_hash=? "
            "AND revoked_at IS NULL AND datetime(expires_at)>datetime('now')",
            (digest,)
        ).fetchone()
        if not grant:
            abort(404)
        uid=int(grant["telegram_id"])
        user=c.execute("SELECT username,first_seen FROM users WHERE telegram_id=?",(uid,)).fetchone()
        accounts=c.execute(
            "SELECT id,username,protocol,inbound_id,panel_identity,volume_gb,expiry_ms,status,created_at,panel_id,representative_id "
            "FROM accounts WHERE telegram_id=? ORDER BY id DESC",(uid,)
        ).fetchall()
        orders=c.execute(
            "SELECT id,username,protocol,volume_gb,months,amount,status,created_at "
            "FROM orders WHERE telegram_id=? ORDER BY id DESC LIMIT 20",(uid,)
        ).fetchall()
    usage_by_account={}
    if accounts:
        async def read_usage():
            result={}
            for account in accounts[:100]:
                client=None
                try:
                    if account["representative_id"] is not None:
                        from .config import load_config
                        from .representative_panel import panel_for_representative
                        client=panel_for_representative(load_config(),int(account["representative_id"]))
                    elif account["panel_id"] is None:
                        # Keep the legacy client hook so existing installs/tests retain their behavior.
                        client=_panel_client()
                    else:
                        from .config import load_config
                        from .multi_vpnui import panel_client
                        client=panel_client(load_config(),panel_id=account["panel_id"])
                    traffic=await client.get_client_traffic(account["panel_identity"])
                    up=max(0,int(traffic.get("up") or 0))
                    down=max(0,int(traffic.get("down") or 0))
                    result[int(account["id"])]=up+down
                except Exception:
                    app.logger.warning("customer portal traffic unavailable for account %s",account["id"])
                finally:
                    if client:
                        await client.close()
            return result
        try:
            usage_by_account=asyncio.run(read_usage())
        except Exception:
            app.logger.exception("customer portal traffic query failed")
    body='<section class="grid">'
    body+='<article class="glass stat"><small>حساب مشتری</small><strong>فعال</strong></article>'
    body+=f'<article class="glass stat"><small>تعداد اشتراک‌ها</small><strong>{len(accounts)}</strong></article>'
    body+=f'<article class="glass stat"><small>سفارش‌های اخیر</small><strong>{len(orders)}</strong></article>'
    body+='</section><section class="glass panel"><h3>اشتراک‌های من</h3>'
    if not accounts:
        body+='<div class="empty">هنوز اشتراکی برای این حساب ثبت نشده است.</div>'
    else:
        body+='<table><tr><th>نام کاربری</th><th>پروتکل</th><th>Inbound</th><th>سهمیه</th><th>مصرف</th><th>باقی‌مانده</th><th>وضعیت</th><th>انقضا</th><th>تنظیمات اتصال</th></tr>'
        for a in accounts:
            expiry="بدون انقضا" if not a["expiry_ms"] else datetime.fromtimestamp(a["expiry_ms"]/1000).strftime("%Y-%m-%d %H:%M")
            used=usage_by_account.get(int(a["id"]))
            unlimited=int(a["volume_gb"] or 0)==0
            quota="نامحدود" if unlimited else f'{int(a["volume_gb"])} GB'
            if used is None:
                usage="نامشخص"; remaining="نامشخص"
            else:
                usage=f'{used/1024**3:.2f} GB'
                remaining="نامحدود" if unlimited else f'{max(0,int(a["volume_gb"])*1024**3-used)/1024**3:.2f} GB'
            config_link=f'/portal/{escape(token_value,quote=True)}/config/{int(a["id"])}'
            body+=(f'<tr><td>{escape(str(a["username"]))}</td><td>{escape(str(a["protocol"]).upper())}</td>'
                   f'<td>#{a["inbound_id"]}</td><td>{quota}</td><td>{usage}</td><td>{remaining}</td>'
                   f'<td>{escape(str(a["status"]))}</td><td>{escape(expiry)}</td>'
                   f'<td><a class="btn" href="{config_link}">دریافت تنظیمات</a></td></tr>')
        body+='</table>'
    body+='</section><section class="glass panel"><h3>تاریخچه سفارش‌ها</h3>'
    if not orders:
        body+='<div class="empty">سفارشی ثبت نشده است.</div>'
    else:
        body+='<table><tr><th>شماره</th><th>نام کاربری</th><th>پروتکل</th><th>حجم</th><th>مدت</th><th>مبلغ</th><th>وضعیت</th><th>تاریخ</th></tr>'
        for o in orders:
            body+=(f'<tr><td>#{o["id"]}</td><td>{escape(str(o["username"] or ""))}</td><td>{escape(str(o["protocol"]).upper())}</td>'
                   f'<td>{o["volume_gb"]} GB</td><td>{o["months"]} ماه</td>'
                   f'<td>{int(o["amount"]):,} تومان</td><td>{escape(str(o["status"]))}</td>'
                   f'<td>{escape(str(o["created_at"]))}</td></tr>')
        body+='</table>'
    body+='</section><section class="glass panel"><p class="muted">برای خرید یا تمدید سرویس، از ربات تلگرام فروشگاه اقدام کنید. لینک این صفحه محرمانه است و پس از ۷ روز منقضی می‌شود.</p></section>'
    response=app.make_response(page("پنل اختصاصی مشتری",body,nav=False))
    response.headers["Cache-Control"]="no-store, private"
    response.headers["Pragma"]="no-cache"
    response.headers["Referrer-Policy"]="no-referrer"
    response.headers["X-Robots-Tag"]="noindex, nofollow"
    return response


@bp.get("/portal/<token_value>/config/<int:account_id>")
def customer_portal_config(token_value,account_id):
    import hashlib
    digest=hashlib.sha256(token_value.encode("utf-8")).hexdigest()
    with closing(db()) as c:
        _ensure_tables(c)
        grant=c.execute("SELECT telegram_id FROM customer_portal_tokens WHERE token_hash=? AND revoked_at IS NULL AND datetime(expires_at)>datetime('now')",(digest,)).fetchone()
        if not grant: abort(404)
        account=c.execute("SELECT * FROM accounts WHERE id=? AND telegram_id=? AND status='active'",(int(account_id),int(grant["telegram_id"]))).fetchone()
    if not account: abort(404)
    try:
        from .config import load_config
        from .multi_vpnui import panel_client
        from .representative_panel import panel_for_representative
        from .security import SecretBox
        from .service import get_connection_details
        cfg=load_config()
        async def fetch():
            client=(panel_for_representative(cfg,int(account["representative_id"]))
                    if account["representative_id"] is not None
                    else panel_client(cfg,panel_id=account["panel_id"]))
            try:
                inbound=await client.get_inbound(account["inbound_id"])
                return await get_connection_details(client,cfg,account["protocol"],inbound,
                    account["username"],SecretBox(cfg.encryption_key).dec(account["credential_enc"]),
                    account["panel_identity"],account["transport"])
            finally:
                await client.close()
        connection,filename,content=asyncio.run(fetch())
        response=(send_file(BytesIO(content),mimetype="application/octet-stream",
                  download_name=filename or f'{account["username"]}-config.txt',as_attachment=True)
                  if content is not None else
                  app.make_response(page("تنظیمات اتصال",'<section class="glass panel"><h3>تنظیمات اتصال سرویس</h3><pre style="white-space:pre-wrap;direction:ltr;text-align:left;overflow-wrap:anywhere">'+escape(str(connection))+'</pre><p class="muted">این اطلاعات محرمانه است؛ آن را فقط در برنامه اتصال خود وارد کنید.</p></section>',nav=False)))
        response.headers["Cache-Control"]="no-store, private"
        response.headers["Pragma"]="no-cache"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Robots-Tag"]="noindex, nofollow"
        return response
    except Exception:
        app.logger.exception("customer portal config retrieval failed for account %s",account_id)
        abort(503)


@bp.get("/support")
@auth
def support_inbox():
    status=request.args.get("status","all")
    if status not in ("all","open","in_progress","answered","closed"): abort(400)
    with closing(db()) as c:
        _ensure_tables(c)
        macros=c.execute("SELECT id,name FROM support_macros ORDER BY name").fetchall()
        if status=="all":
            rows=c.execute("""SELECT *,CASE WHEN sla_due_at IS NOT NULL AND sla_due_at<datetime('now')
                AND first_response_at IS NULL AND status!='closed' THEN 1 ELSE 0 END sla_overdue
                FROM support_messages ORDER BY CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                WHEN 'normal' THEN 2 ELSE 3 END,id DESC LIMIT 300""").fetchall()
        else:
            rows=c.execute("""SELECT *,CASE WHEN sla_due_at IS NOT NULL AND sla_due_at<datetime('now')
                AND first_response_at IS NULL AND status!='closed' THEN 1 ELSE 0 END sla_overdue
                FROM support_messages WHERE status=? ORDER BY CASE priority WHEN 'urgent' THEN 0
                WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END,id DESC LIMIT 300""",(status,)).fetchall()
        ids=[int(row["id"]) for row in rows]
        replies_by_ticket={}
        if ids:
            placeholders=",".join("?" for _ in ids)
            reply_rows=c.execute(
                f"SELECT * FROM support_replies WHERE ticket_id IN ({placeholders}) ORDER BY id",
                ids,
            ).fetchall()
            for reply in reply_rows:
                replies_by_ticket.setdefault(int(reply["ticket_id"]),[]).append(reply)
    labels={"open":"باز","in_progress":"در حال پیگیری","answered":"پاسخ داده‌شده","closed":"بسته"}
    body=('<section class="glass panel"><h3>تیکت‌ها و پیام‌های پشتیبانی</h3>'
          '<div style="display:flex;gap:8px;flex-wrap:wrap">'
          '<a class="pill" href="/support/macros">پاسخ‌های آماده</a> '
          '<a class="pill" href="/support/settings">تنظیم SLA</a></div><div style="display:flex;gap:8px;flex-wrap:wrap">')
    for value,label in (("all","همه"),("open","باز"),("in_progress","در حال پیگیری"),("answered","پاسخ داده‌شده"),("closed","بسته")):
        body+=f'<a class="btn" href="/support?status={value}">{label}</a>'
    body+='</div>'
    if not rows: body+='<div class="empty">تیکتی در این وضعیت ثبت نشده است.</div>'
    for r in rows:
        ticket_id=int(r["id"])
        thread=replies_by_ticket.get(ticket_id,[])
        body+=(f'<article class="glass panel"><p><b>تیکت #{ticket_id}</b> · کاربر {r["telegram_id"]} · {escape(str(r["created_at"]))}</p>'
               f'<p class="muted">وضعیت: {labels.get(r["status"],"باز")} · اولویت: {escape(str(r["priority"]))} · دسته: {escape(str(r["category"]))} · مسئول: {escape(str(r["assigned_to"] or "تعیین‌نشده"))}</p>')
        if r["sla_due_at"]:
            sla_label="تاخیر در SLA" if r["sla_overdue"] else "مهلت پاسخ"
            body+=f'<p class="muted">{sla_label}: {escape(str(r["sla_due_at"]))}</p>'
        if thread:
            body+='<div class="glass panel"><b>تاریخچه گفتگو</b>'
            for item in thread:
                who={"customer":"مشتری","admin":"پشتیبان","system":"سامانه"}.get(item["actor_type"],"")
                body+=(f'<p><b>{who}</b> · {escape(str(item["created_at"]))}<br>{escape(str(item["message"]))}</p>')
            body+='</div>'
        else:
            body+=f'<p>{escape(str(r["message"]))}</p>'
            if r["admin_reply"]:
                body+='<p class="pill">آخرین پاسخ ارسال‌شده</p><p>'+escape(str(r["admin_reply"]))+'</p>'
        if r["satisfaction_score"] is not None:
            body+=f'<p class="pill">امتیاز رضایت مشتری: {int(r["satisfaction_score"])} از ۵</p>'
            if r["satisfaction_comment"]:
                body+=f'<p>{escape(str(r["satisfaction_comment"]))}</p>'
        body+=(f'<form method="post" action="/support/{ticket_id}/reply"><input type="hidden" name="_csrf" value="{token()}">'
               '<label>پاسخ آماده</label><select class="field" name="macro_id"><option value="">بدون پاسخ آماده</option>'
               +''.join(f'<option value="{int(m["id"])}">{escape(m["name"])}</option>' for m in macros)+
               '</select><textarea class="field" name="reply" rows="3" maxlength="3000" style="width:100%;max-width:none" placeholder="متن تکمیلی پاسخ (اختیاری)"></textarea>'
               '<button class="btn">ارسال پاسخ در تلگرام</button></form>')
        body+=(f'<form method="post" action="/support/{ticket_id}/update" class="form-grid"><input type="hidden" name="_csrf" value="{token()}">'
               '<div><label>وضعیت</label><select class="field" name="status">'
               +''.join(f'<option value="{v}" {"selected" if r["status"]==v else ""}>{label}</option>' for v,label in labels.items())+
               '</select></div><div><label>اولویت</label><select class="field" name="priority">'
               +''.join(f'<option value="{v}" {"selected" if r["priority"]==v else ""}>{label}</option>' for v,label in (("low","کم"),("normal","عادی"),("high","زیاد"),("urgent","فوری")))+
               '</select></div><div><label>دسته‌بندی</label><select class="field" name="category">'
               +''.join(f'<option value="{v}" {"selected" if r["category"]==v else ""}>{label}</option>' for v,label in (("general","عمومی"),("payment","پرداخت"),("technical","فنی"),("account","حساب کاربری")))+
               '</select></div><div><label>مسئول پیگیری</label><input class="field" name="assigned_to" maxlength="80" value="{escape(str(r["assigned_to"] or ""),quote=True)}"></div>'
               '<div><button class="btn">ذخیره وضعیت تیکت</button></div></form></article>')
    return page("مرکز تیکت و پشتیبانی",body+'</section>')


def _send_support_satisfaction_request(telegram_id,ticket_id):
    from .config import load_config
    from aiogram import Bot
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    cfg=load_config()
    async def send():
        bot=Bot(cfg.bot_token)
        try:
            keyboard=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=str(score),callback_data=f"supportrate:{ticket_id}:{score}")
                for score in range(1,6)
            ]])
            await bot.send_message(
                int(telegram_id),
                f"تیکت پشتیبانی #{ticket_id} بسته شد. لطفاً کیفیت پاسخ‌گویی را از ۱ تا ۵ ارزیابی کنید:",
                reply_markup=keyboard,
            )
        finally:
            await bot.session.close()
    asyncio.run(send())


def _send_support_reply(telegram_id,message):
    from .config import load_config
    from aiogram import Bot
    cfg=load_config()
    async def send():
        bot=Bot(cfg.bot_token)
        try:
            await bot.send_message(int(telegram_id),"پاسخ پشتیبانی:\n"+escape(message))
        finally:
            await bot.session.close()
    asyncio.run(send())


@bp.post("/support/<int:message_id>/update")
@auth
def support_ticket_update(message_id):
    check()
    status=request.form.get("status","")
    priority=request.form.get("priority","")
    category=request.form.get("category","")
    assigned=request.form.get("assigned_to","").strip()[:80]
    if status not in ("open","in_progress","answered","closed") or priority not in ("low","normal","high","urgent") or category not in ("general","payment","technical","account"):
        flash("وضعیت، اولویت یا دسته‌بندی تیکت معتبر نیست.")
        return redirect("/support")
    should_request=False
    telegram_id=None
    with closing(db()) as c:
        _ensure_tables(c)
        before=c.execute(
            "SELECT telegram_id,status,priority,satisfaction_requested_at FROM support_messages WHERE id=?",
            (message_id,),
        ).fetchone()
        if not before: abort(404)
        try:
            sla=json.loads(_setting(c,"support_sla_hours",'{"urgent":4,"high":8,"normal":24,"low":48}'))
            sla_hours=int(sla.get(priority,24))
            if not 1<=sla_hours<=720: sla_hours=24
        except (ValueError,TypeError,AttributeError,json.JSONDecodeError):
            sla_hours=24
        due_modifier=f"+{sla_hours} hours"
        if status=="closed" and not before["satisfaction_requested_at"]:
            should_request=True
            telegram_id=int(before["telegram_id"])
        c.execute("""
            UPDATE support_messages SET status=?,priority=?,category=?,assigned_to=?,
                sla_due_at=CASE WHEN priority<>? OR sla_due_at IS NULL OR (status='closed' AND ?<>'closed')
                    THEN datetime('now',?) ELSE sla_due_at END,
                closed_at=CASE WHEN ?='closed' THEN COALESCE(closed_at,CURRENT_TIMESTAMP) ELSE NULL END,
                satisfaction_requested_at=CASE
                    WHEN status='closed' AND ?<>'closed' AND satisfaction_score IS NULL THEN NULL
                    WHEN ?='closed' AND satisfaction_requested_at IS NULL THEN CURRENT_TIMESTAMP
                    ELSE satisfaction_requested_at END,
                updated_at=CURRENT_TIMESTAMP
            WHERE id=?
        """,(status,priority,category,assigned,priority,status,due_modifier,status,status,status,message_id))
        c.commit()
    _audit("support.ticket.update",f"ticket {message_id} status={status} priority={priority}")
    if should_request and telegram_id:
        try:
            _send_support_satisfaction_request(telegram_id,message_id)
        except Exception:
            app.logger.exception("support satisfaction request failed for ticket %s",message_id)
            with closing(db()) as c:
                c.execute("UPDATE support_messages SET satisfaction_requested_at=NULL WHERE id=?",(message_id,))
                c.commit()
    flash("اطلاعات تیکت ذخیره شد.")
    return redirect("/support")


@bp.post("/support/<int:message_id>/reply")
@auth
def support_reply(message_id):
    check()
    reply=request.form.get("reply","").strip()
    macro_id=request.form.get("macro_id","").strip()
    with closing(db()) as c:
        _ensure_tables(c)
        row=c.execute("SELECT telegram_id FROM support_messages WHERE id=?",(message_id,)).fetchone()
        macro=None
        if macro_id:
            try: macro=c.execute("SELECT body FROM support_macros WHERE id=?",(int(macro_id),)).fetchone()
            except ValueError: macro=None
    if not row: abort(404)
    if macro:
        macro_body=str(macro["body"]).strip()
        reply=(macro_body+"\n\n"+reply).strip() if reply else macro_body
    if not reply or len(reply)>3000:
        flash("متن پاسخ نامعتبر است."); return redirect("/support")
    try:
        _send_support_reply(int(row["telegram_id"]),reply)
    except Exception:
        app.logger.exception("support reply delivery failed for ticket %s",message_id)
        flash("ارسال پاسخ در تلگرام ناموفق بود؛ پاسخ ذخیره نشد.")
        return redirect("/support")
    with closing(db()) as c:
        c.execute("""
            INSERT INTO support_replies(ticket_id,actor_type,actor_id,message)
            VALUES(?,'admin',?,?)
        """,(message_id,str(session.get("user","admin")),reply))
        c.execute("""
            UPDATE support_messages SET admin_reply=?,replied_at=COALESCE(replied_at,CURRENT_TIMESTAMP),
                first_response_at=COALESCE(first_response_at,CURRENT_TIMESTAMP),
                status=CASE WHEN status='closed' THEN status ELSE 'answered' END,
                updated_at=CURRENT_TIMESTAMP WHERE id=?
        """,(reply,message_id))
        c.commit()
    _audit("support.reply",f"support ticket {message_id} replied")
    flash("پاسخ برای مشتری در تلگرام ارسال شد.")
    return redirect("/support")


def _panel_client():
    from .config import load_config
    from .vpnui import VPNUIClient
    cfg=load_config()
    return VPNUIClient(cfg.panel_base_url,cfg.panel_username,cfg.panel_password,cfg.verify_tls,False)


def _rollback_imported_inbounds(inbound_ids):
    if not inbound_ids:
        return
    client=_panel_client()
    async def rollback():
        try:
            for iid in reversed(inbound_ids):
                try: await client.delete_inbound(iid)
                except Exception: app.logger.exception("VPN-UI rollback failed for inbound %s",iid)
        finally:
            await client.close()
    asyncio.run(rollback())


def _schedule_restore_restart():
    import subprocess
    import threading
    def restart():
        try:
            subprocess.Popen(
                ["systemctl","restart","aminui-sales-bot.service","aminui-sales-web.service"],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            app.logger.exception("could not schedule AMIN SALES services restart after restore")
    if Path("/run/systemd/system").exists():
        threading.Timer(5.0,restart).start()


@bp.get("/backup")
@auth
def database_backup():
    from .backup_restore import build_archive
    _audit("backup.create","full migration backup requested")
    client=_panel_client()
    async def fetch():
        try:
            return await client.list_inbounds()
        finally:
            await client.close()
    try:
        inbounds=asyncio.run(fetch())
        data=build_archive(dbpath(),Path(__file__).resolve().parent.parent/".env",inbounds)
    except Exception as exc:
        app.logger.exception("full AMIN SALES backup failed")
        flash("ساخت بکاپ کامل ناموفق بود: "+str(exc)[:300])
        return redirect("/")
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    return send_file(BytesIO(data),mimetype="application/zip",as_attachment=True,
                     download_name=f"amin-sales-full-backup-{stamp}.zip")


@bp.get("/restore")
@auth
def restore_page():
    body=(
        '<section class="glass panel"><h3>بازیابی کامل روی سرور جدید</h3>'
        '<p>فایل ZIP ساخته‌شده از بخش بکاپ را انتخاب کن. دیتابیس فروش، تنظیمات محرمانه و Inboundها و کاربران VPN-UI بازیابی می‌شوند.</p>'
        '<form method="post" action="/restore" enctype="multipart/form-data">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>فایل بکاپ کامل AMIN SALES</label>'
        '<input class="field" type="file" name="backup_file" accept=".zip,application/zip" required></div>'
        '<p class="muted">برای جلوگیری از ساخت Inbound تکراری، پنل VPN-UI مقصد باید تازه نصب شده و فاقد Inbound باشد. آدرس و نام کاربری/رمز پنل VPN-UI سرور جدید حفظ می‌شود.</p>'
        '<p class="muted">این عملیات اطلاعات فعلی دیتابیس و تنظیمات را جایگزین می‌کند. پیش از اجرا از اطلاعات فعلی بکاپ ایمنی گرفته می‌شود؛ سرویس ربات و وب‌پنل پس از بازیابی خودکار راه‌اندازی مجدد می‌شوند.</p>'
        '<p class="muted">فایل بکاپ شامل توکن ربات، کلید رمزنگاری، رمز پنل و اطلاعات اتصال مشتریان است؛ آن را مانند رمز root محرمانه نگه دار.</p>'
        '<button class="btn" type="submit" onclick="return confirm(&quot;تمام اطلاعات فعلی با نسخه داخل بکاپ جایگزین شود؟&quot;)">بازیابی کامل اطلاعات</button>'
        '</form></section>'
    )
    return page("بازیابی اطلاعات",body)


@bp.post("/restore")
@auth
def restore_upload():
    check()
    from .backup_restore import (
        read_archive,prepare_environment,remap_inbound_ids,atomic_install,BackupError
    )
    import tempfile
    import subprocess
    uploaded=request.files.get("backup_file")
    if not uploaded or not uploaded.filename:
        flash("فایل بکاپ انتخاب نشده است."); return redirect("/restore")
    data=uploaded.read()
    imported_ids=[]
    restore_installed=False
    bot_stopped=False
    try:
        bundle=read_archive(data)
        root=Path(__file__).resolve().parent.parent
        env_path=root/".env"
        # Keep the new server's VPN-UI endpoint/credentials and database location.
        current_env={k:os.environ.get(k,"") for k in (
            "VPNUI_BASE_URL","VPNUI_USERNAME","VPNUI_PASSWORD","VPNUI_VERIFY_TLS",
            "VPN_PUBLIC_HOST","DATABASE_PATH"
        )}
        if not all(current_env.get(k) for k in ("VPNUI_BASE_URL","VPNUI_USERNAME","VPNUI_PASSWORD")):
            raise BackupError("اطلاعات اتصال پنل VPN-UI سرور جدید در .env کامل نیست؛ ابتدا VPNUI_BASE_URL و نام کاربری و رمز پنل مقصد را تنظیم کن.")
        # Pause Telegram sales before importing clients or replacing the SQLite file.
        if Path("/run/systemd/system").exists():
            active=subprocess.run(
                ["systemctl","is-active","--quiet","aminui-sales-bot.service"],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL
            ).returncode==0
            if active:
                subprocess.run(["systemctl","stop","aminui-sales-bot.service"],
                               check=True,timeout=30)
                bot_stopped=True
        with tempfile.TemporaryDirectory(prefix="amin-sales-restore-",dir=root) as work:
            workdir=Path(work)
            staged_env=workdir/"restored.env"
            env_data=prepare_environment(bundle["env"],current_env,staged_env)
            staged_db=workdir/"restored.sqlite3"
            staged_db.write_bytes(bundle["database"])

            client=_panel_client()
            mapping={}
            async def import_panel():
                try:
                    current=await client.list_inbounds()
                    if current:
                        raise BackupError(
                            "پنل VPN-UI مقصد خالی نیست. برای بازیابی کامل، Inboundهای مقصد را حذف کن یا یک پنل تازه و خالی نصب کن."
                        )
                    for source in bundle["inbounds"]:
                        old_id=int(source["id"])
                        result=await client.import_inbound(source)
                        obj=result.get("obj") if isinstance(result,dict) else None
                        new_id=None
                        if isinstance(obj,dict):
                            new_id=obj.get("id")
                            if new_id is None and isinstance(obj.get("inbound"),dict):
                                new_id=obj["inbound"].get("id")
                        rows=await client.list_inbounds()
                        if new_id is None:
                            protocol=str(source.get("protocol") or "").lower()
                            port=int(source.get("port") or 0)
                            remark=str(source.get("remark") or "")
                            matches=[x for x in rows if isinstance(x,dict)
                                     and str(x.get("protocol") or "").lower()==protocol
                                     and int(x.get("port") or 0)==port
                                     and str(x.get("remark") or "")==remark]
                            if len(matches)==1:
                                new_id=matches[0].get("id")
                        if new_id is None:
                            raise BackupError(
                                f"پنل Inbound شماره {old_id} را وارد کرد اما شناسه جدید آن قابل تشخیص نیست؛ بازیابی متوقف شد."
                            )
                        new_id=int(new_id)
                        imported_ids.append(new_id)
                        mapping[old_id]=new_id
                    return True
                except Exception:
                    for iid in reversed(imported_ids):
                        try: await client.delete_inbound(iid)
                        except Exception: app.logger.exception("VPN-UI rollback failed for inbound %s",iid)
                    imported_ids.clear()
                    raise
                finally:
                    await client.close()

            if bundle["inbounds"]:
                asyncio.run(import_panel())
            remap_inbound_ids(staged_db,mapping)

            safety=atomic_install(
                dbpath(),staged_db.read_bytes(),env_path,env_data,root/"data"/"restore-safety"
            )
            restore_installed=True
        _audit("backup.restore",f"full restore completed; inbounds={len(bundle['inbounds'])}")
        _schedule_restore_restart()
        flash(
            f"بازیابی انجام شد؛ {len(bundle['inbounds'])} Inbound و اطلاعات فروش برگردانده شد. "
            "سرویس‌ها در حال راه‌اندازی مجدد هستند؛ پس از چند لحظه با نام کاربری و رمز بکاپ وارد شو."
        )
        return redirect("/login")
    except BackupError as exc:
        if imported_ids and not restore_installed:
            try: _rollback_imported_inbounds(imported_ids)
            except Exception: app.logger.exception("could not roll back imported VPN-UI Inbounds")
        if bot_stopped and not restore_installed: _schedule_restore_restart()
        flash("بازیابی انجام نشد: "+str(exc)[:400])
    except Exception as exc:
        if imported_ids and not restore_installed:
            try: _rollback_imported_inbounds(imported_ids)
            except Exception: app.logger.exception("could not roll back imported VPN-UI Inbounds")
        if bot_stopped and not restore_installed: _schedule_restore_restart()
        app.logger.exception("full AMIN SALES restore failed")
        flash("بازیابی کامل ناموفق بود: "+str(exc)[:350])
    return redirect("/restore")


@bp.get("/activity")
@auth
def activity_log():
    with closing(db()) as c:
        _ensure_tables(c)
        rows=c.execute("SELECT * FROM web_audit ORDER BY id DESC LIMIT 200").fetchall()
        c.commit()
    body='<section class="glass panel"><h3>آخرین عملیات مدیریتی</h3><table><tr><th>#</th><th>عملیات</th><th>جزئیات</th><th>زمان</th></tr>'
    body+=''.join(f'<tr><td>{r["id"]}</td><td>{escape(r["action"])}</td><td>{escape(r["detail"])}</td><td>{escape(r["created_at"])}</td></tr>' for r in rows)
    return page("گزارش رخدادها",body+'</table></section>')

@bp.get("/system")
@auth
def system_status():
    panel_ok = None
    inbound_count = None
    try:
        live = fetch_live_inbounds()
        panel_ok = live is not None
        inbound_count = len(live or [])
    except Exception:
        panel_ok = False
    report = collect_system_health(dbpath(), panel_ok=panel_ok, inbound_count=inbound_count)
    metrics = report["metrics"]
    ram = metrics["ram"]
    disk = metrics["disk"]
    cpu = "نامشخص" if metrics["cpu_percent"] is None else f"{metrics['cpu_percent']}٪"
    backup = report["latest_backup"]
    backup_age = "ثبت نشده" if backup["age_hours"] is None else f"{backup['age_hours']} ساعت قبل"
    panel_label = "متصل" if report["panel_ok"] else ("نامشخص" if report["panel_ok"] is None else "خطا")
    body = '<section class="grid">'
    cards = [
        ("CPU", cpu), ("RAM", f"{ram['percent']}٪"),
        ("دیسک", f"{disk['percent']}٪"), ("فضای آزاد", f"{disk['free']//(1024**3):,} GB"),
        ("سلامت دیتابیس", report["database_integrity"]),
        ("آخرین بکاپ", backup_age), ("VPN-UI", panel_label),
        ("Inboundهای قابل خواندن", report["inbound_count"] if report["inbound_count"] is not None else "نامشخص"),
    ]
    body += ''.join(f'<article class="glass stat"><small>{escape(k)}</small><strong>{escape(str(v))}</strong></article>' for k, v in cards)
    body += '</section><section class="glass panel"><h3>وضعیت سرویس‌ها</h3><table><tr><th>سرویس</th><th>وضعیت</th></tr>'
    for name, state in report["services"].items():
        body += f'<tr><td>{escape(name)}</td><td>{escape(state)}</td></tr>'
    body += '</table><h3 style="margin-top:22px">سلامت و هشدارها</h3>'
    if report["ok"]:
        body += '<div class="flash">همه بررسی‌های اصلی سالم هستند.</div>'
    else:
        body += '<ul>' + ''.join(f'<li>{escape(issue)}</li>' for issue in report["issues"]) + '</ul>'
    body += f'<p class="muted">آخرین بررسی: {escape(report["checked_at"])}'
    if backup["timestamp"]:
        body += f'<br>زمان بکاپ: {escape(backup["timestamp"])} | حجم: {backup["size_bytes"]//1024:,} KB'
    body += '</p><a class="btn" href="/system">بررسی دوباره</a></section>'
    body += '<section class="glass panel"><p class="muted">پایش فقط‌خواندنی است. هیچ سرویس یا Inbound به‌صورت خودکار restart نمی‌شود. بکاپ روزانه دیتابیس در پوشه data/backups نگهداری و پس از ۷ روز پاک‌سازی می‌شود.</p></section>'
    return page("مرکز سلامت سامانه", body)


@bp.get("/api/system-health")
@auth
def system_health_api():
    panel_ok = None
    inbound_count = None
    try:
        live = fetch_live_inbounds()
        panel_ok = live is not None
        inbound_count = len(live or [])
    except Exception:
        panel_ok = False
    return jsonify(collect_system_health(dbpath(), panel_ok=panel_ok, inbound_count=inbound_count))


@bp.get("/renewals")
@auth
def renewal_settings():
    with closing(db()) as c:
        _ensure_tables(c)
        enabled = _setting(c, "renewal_reminders_enabled", "1")
        days = _setting(c, "renewal_reminder_days", "3,1")
    body = (
        '<section class="glass panel"><h3>یادآوری خودکار تمدید</h3>'
        '<p class="muted">ربات به‌صورت دوره‌ای اشتراک‌های نزدیک به انقضا را بررسی می‌کند. '
        'یادآوری فقط برای اشتراک‌های فروخته‌شده و فعال ارسال می‌شود؛ اکانت تست، حساب بدون انقضا '
        'و حساب دارای سفارش تمدید در حال بررسی از ارسال پیام کنار گذاشته می‌شوند.</p>'
        '<form method="post" action="/renewals" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label><input type="checkbox" name="enabled" value="1" {"checked" if enabled == "1" else ""}> فعال‌سازی یادآوری خودکار</label></div>'
        f'<div><label>روزهای باقی‌مانده (با کاما جدا کن؛ ۱ تا ۳۰)</label><input class="field" name="days" value="{escape(days, quote=True)}" placeholder="7,3,1" required></div>'
        '<div><button class="btn">ذخیره تنظیمات تمدید</button></div></form>'
        '<p class="muted">اگر اشتراک در بازه ۷ روز پس از انقضا باشد، یک پیام انقضا نیز فقط یک‌بار ارسال می‌شود. '
        'هر پیام دکمه تمدید همان اشتراک را دارد.</p></section>'
    )
    return page("تمدید هوشمند اشتراک‌ها", body)


@bp.post("/renewals")
@auth
def renewal_settings_save():
    check()
    enabled = "1" if request.form.get("enabled") == "1" else "0"
    raw = request.form.get("days", "")
    try:
        values = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            if not part.isdigit() or not 1 <= int(part) <= 30:
                raise ValueError("روزهای یادآوری باید عددی بین ۱ تا ۳۰ باشند.")
            if int(part) not in values:
                values.append(int(part))
        if not values or len(values) > 5:
            raise ValueError("حداقل یک و حداکثر پنج بازه یادآوری وارد کنید.")
        days = ",".join(str(x) for x in sorted(values, reverse=True))
        with closing(db()) as c:
            _ensure_tables(c)
            for key, value in (
                ("renewal_reminders_enabled", enabled),
                ("renewal_reminder_days", days),
            ):
                c.execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
            c.commit()
        _audit("renewals.settings.update", f"enabled={enabled}; days={days}")
        flash("تنظیمات یادآوری تمدید ذخیره شد.")
    except ValueError as exc:
        flash(str(exc))
    return redirect("/renewals")




@bp.get("/automation")
@auth
def sales_automation_settings():
    from .sales_automation import DEFAULT_TEMPLATE
    with closing(db()) as c:
        _ensure_tables(c)
        enabled = _setting(c, "sales_reminders_enabled", "1")
        hours = _setting(c, "sales_reminder_hours", "2,24")
        template = _setting(c, "sales_reminder_template", DEFAULT_TEMPLATE)
        quota_enabled = _setting(c, "quota_alerts_enabled", "1")
        quota_thresholds = _setting(c, "quota_alert_thresholds", "80,95,100")
    body = (
        '<section class="glass panel"><h3>پیگیری خودکار سفارش‌های بدون رسید</h3>'
        '<p class="muted">برای سفارش‌هایی که هنوز تصویر رسید ندارند، پیام پیگیری زمان‌بندی‌شده ارسال می‌شود. '
        'با ثبت رسید یا تغییر وضعیت سفارش، یادآوری‌های باقی‌مانده لغو می‌شوند.</p>'
        '<form method="post" action="/automation" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label><input type="checkbox" name="enabled" value="1" {"checked" if enabled == "1" else ""}> فعال‌سازی پیگیری خودکار</label></div>'
        f'<div><label>ساعت پس از ثبت سفارش (۱ تا ۱۶۸؛ با کاما جدا کن)</label><input class="field" name="hours" value="{escape(hours, quote=True)}" required></div>'
        '<div class="wide"><label>متن پیام یادآوری</label>'
        f'<textarea class="field" name="template" rows="5" maxlength="1000" required>{escape(template)}</textarea>'
        '<p class="muted">متغیرهای مجاز: {order_id} ، {username} ، {amount}</p></div>'
        f'<div class="wide"><hr><h3>اعلان هوشمند مصرف حجم</h3><label><input type="checkbox" name="quota_enabled" value="1" {"checked" if quota_enabled == "1" else ""}> اعلان مصرف حجم برای مشتریان فعال باشد</label>'
        f'<label>آستانه‌های اعلان درصدی (مثلاً 80,95,100)</label><input class="field" name="quota_thresholds" value="{escape(quota_thresholds, quote=True)}" required>'
        '<p class="muted">مصرف از ترافیک زنده پنل VPN-UI خوانده می‌شود؛ هر آستانه برای هر دوره سهمیه فقط یک‌بار ارسال می‌شود. حساب‌های نامحدود از این اعلان مستثنا هستند.</p></div>'
        '<div><button class="btn">ذخیره تنظیمات اتوماسیون</button></div></form>'
        '<p class="muted">ارسال‌ها در صف پایدار ذخیره می‌شوند؛ خطاها تا پنج بار با فاصله ۱۵ دقیقه تلاش مجدد می‌شوند. '
        'برای ارسال رسید، مشتری دکمه پیام را می‌زند و حالت ارسال رسید همان سفارش فعال می‌شود.</p></section>'
    )
    return page("اتوماسیون فروش", body)


@bp.post("/automation")
@auth
def sales_automation_settings_save():
    check()
    enabled = "1" if request.form.get("enabled") == "1" else "0"
    raw_hours = request.form.get("hours", "")
    template = request.form.get("template", "").strip()
    quota_enabled = "1" if request.form.get("quota_enabled") == "1" else "0"
    raw_thresholds = request.form.get("quota_thresholds", "80,95,100")
    try:
        hours = []
        for part in raw_hours.split(","):
            part = part.strip()
            if not part:
                continue
            if not part.isdigit() or not 1 <= int(part) <= 168:
                raise ValueError("زمان پیگیری باید عددی بین ۱ تا ۱۶۸ ساعت باشد.")
            if int(part) not in hours:
                hours.append(int(part))
        if not hours or len(hours) > 5:
            raise ValueError("حداقل یک و حداکثر پنج زمان پیگیری وارد کنید.")
        if not template or len(template) > 1000:
            raise ValueError("متن یادآوری باید بین ۱ تا ۱۰۰۰ نویسه باشد.")
        try:
            template.format(order_id=123, username="sample_user", amount="10000")
        except (KeyError, ValueError, IndexError):
            raise ValueError("متن پیام فقط می‌تواند از متغیرهای order_id، username و amount استفاده کند.")
        hours_value = ",".join(str(x) for x in sorted(hours))
        thresholds=[]
        for part in raw_thresholds.split(","):
            part=part.strip()
            if not part: continue
            if not part.isdigit() or not 1<=int(part)<=100:
                raise ValueError("آستانه مصرف باید عددی بین ۱ تا ۱۰۰ درصد باشد.")
            if int(part) not in thresholds: thresholds.append(int(part))
        if not thresholds or len(thresholds)>5:
            raise ValueError("حداقل یک و حداکثر پنج آستانه مصرف وارد کنید.")
        threshold_value=",".join(str(x) for x in sorted(thresholds))
        with closing(db()) as c:
            _ensure_tables(c)
            for key, value in (
                ("sales_reminders_enabled", enabled),
                ("sales_reminder_hours", hours_value),
                ("sales_reminder_template", template),
                ("quota_alerts_enabled", quota_enabled),
                ("quota_alert_thresholds", threshold_value),
            ):
                c.execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
            c.commit()
        _audit("sales_automation.settings.update", f"enabled={enabled}; hours={hours_value}; quota={quota_enabled}; thresholds={threshold_value}")
        flash("تنظیمات اتوماسیون فروش ذخیره شد.")
    except ValueError as exc:
        flash(str(exc))
    return redirect("/automation")


app.register_blueprint(bp)
