"""Admin configuration, hosted crypto checkout, custom REST gateways and wallet deposits."""
import hashlib
import json
import re
import sqlite3
from werkzeug.exceptions import HTTPException
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html import escape

from flask import Blueprint, request, redirect, flash, abort
from .web import app, auth, check, token, db, page, _record_security_event
from .order_labels import order_display_label
from .payment_hub import (
    ensure_hub_tables,save_hosted_method,get_hosted_method,list_hosted_methods,
    save_wallet_method,list_wallet_methods,wallet_quote,create_coino_payment,
    fetch_coino_payment,verify_coino_signature,create_custom_rest_payment,
    verify_custom_rest_payment,new_hub_token
)

bp=Blueprint("payment_hub",__name__)

def _base():
    value=__import__("os").getenv("WEB_PUBLIC_URL","").strip().rstrip("/")
    if not value.startswith("https://"): raise RuntimeError("WEB_PUBLIC_URL باید HTTPS عمومی باشد.")
    return value

def _amount_for_currency(amount_toman,rate):
    rate=Decimal(str(rate))
    if rate<=0: raise ValueError("نرخ تبدیل باید مثبت باشد.")
    value=Decimal(int(amount_toman))/rate
    if value<=0: raise ValueError("مبلغ تبدیل‌شده نامعتبر است.")
    return format(value.quantize(Decimal("0.01")),".2f")

def _mark_paid(conn,order_id,amount_toman,method,reference):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    order=conn.execute("SELECT telegram_id,amount,status FROM orders WHERE id=?",(int(order_id),)).fetchone()
    if not order or int(order["amount"])!=int(amount_toman) or order["status"]!="awaiting_receipt":
        raise ValueError("سفارش دیگر در انتظار پرداخت نیست یا مبلغ آن تغییر کرده است.")
    cur=conn.execute("UPDATE orders SET status='review',paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP,error=NULL WHERE id=? AND status='awaiting_receipt'",(int(order_id),))
    if cur.rowcount!=1:
        raise ValueError("وضعیت سفارش هم‌زمان تغییر کرده است.")
    conn.execute("""INSERT INTO payment_reconciliations
      (order_id,telegram_id,amount,method,reference,receipt_file_id,status,reconciled_by,reconciled_at,updated_at)
      VALUES(?,?,?,?,?,NULL,'matched','gateway',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
      ON CONFLICT(order_id) DO UPDATE SET telegram_id=excluded.telegram_id,
      amount=excluded.amount,method=excluded.method,reference=excluded.reference,
      receipt_file_id=NULL,status='matched',reconciled_by='gateway',
      reconciled_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP""",
      (int(order_id),int(order["telegram_id"]),int(order["amount"]),method,str(reference)[:200]))
    return True

def _verify_hosted_and_mark(conn,row,method):
    config=method["config"]
    if method["kind"]=="coino_live":
        data=fetch_coino_payment(config["api_key"],row["provider_payment_id"])
        valid=(str(data.get("status","")).lower()=="paid"
          and str(data.get("order_id"))==str(row["order_id"])
          and str(data.get("requested_amount"))==str(row["requested_amount"])
          and str(data.get("requested_currency","")).upper()==str(row["requested_currency"]).upper())
        reference=(data.get("deposits") or [{}])[0].get("tx_hash") or data.get("id","")
    elif method["kind"]=="custom_rest":
        valid,data=verify_custom_rest_payment(config,config["verify_url"],row["provider_payment_id"],
          row["order_id"],row["requested_amount"],row["requested_currency"])
        reference=data.get("reference") or data.get("transaction_id") or row["provider_payment_id"]
    else:
        raise ValueError("نوع درگاه پشتیبانی نمی‌شود.")
    if not valid: return False
    cur=conn.execute("UPDATE payment_hub_transactions SET status='paid',reference=?,provider_payload=?,paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status IN ('open','confirming','partially_paid')",
      (str(reference)[:200],json.dumps(data,ensure_ascii=False)[:12000],int(row["id"])))
    if cur.rowcount==1:
        _mark_paid(conn,row["order_id"],row["amount_toman"],row["method_key"],reference)
    return True

@bp.get("/payments/hub")
@auth
def hub_settings():
    with closing(db()) as c:
        ensure_hub_tables(c)
        methods=list_hosted_methods(c); wallets=list_wallet_methods(c)
        from .payment_gateways import get_provider_config
        banks=[(key,label) for key,label in (("zarinpal","زرین‌پال"),("zibal","زیبال"))
               if (get_provider_config(c,key) or {}).get("enabled")]
        submitted=c.execute("""SELECT w.*,o.username,o.plan_code,o.protocol,o.volume_gb,o.months FROM crypto_wallet_payments w
          JOIN orders o ON o.id=w.order_id WHERE w.status='submitted' ORDER BY w.created_at DESC LIMIT 100""").fetchall()
        c.execute("CREATE TABLE IF NOT EXISTS manual_card_payments(id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER NOT NULL UNIQUE,token_hash TEXT NOT NULL UNIQUE,amount_toman INTEGER NOT NULL,card_number TEXT NOT NULL,cardholder_name TEXT NOT NULL,instructions TEXT NOT NULL DEFAULT '',reference TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','submitted','paid','rejected','expired')),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        manual_submitted=c.execute("""SELECT p.*,o.username,o.plan_code,o.protocol,o.volume_gb,o.months FROM manual_card_payments p JOIN orders o ON o.id=p.order_id WHERE p.status='submitted' ORDER BY p.created_at DESC LIMIT 100""").fetchall()
    body=('<section class="glass panel"><h2>مدیریت یکپارچه درگاه‌ها</h2>'
      '<p>هر روش پرداخت مستقل است. اطلاعات محرمانه رمز می‌شود؛ ابتدا تست کنید و سپس روش را فعال کنید.</p>'
      '<p><a class="btn" href="/payments">بازگشت به روش‌های پرداخت</a></p></section>'
      '<section class="glass panel"><h3>🪙 اتصال Coino Live — درگاه رمزارزی میزبانی‌شده</h3>'
      '<p>مشتری در صفحه پرداخت، از بین کوین‌ها و شبکه‌های پشتیبانی‌شده درگاه انتخاب می‌کند. پرداخت فقط پس از وب‌هوک معتبر و استعلام API نهایی می‌شود.</p>'
      '<form method="post" action="/payments/hub/coino" class="form-grid">'
      f'<input type="hidden" name="_csrf" value="{token()}">'
      '<div><label>نام نمایشی</label><input class="field" name="name" value="پرداخت رمزارزی Coino Live" maxlength="80" required></div>'
      '<div><label>واحد قیمت‌گذاری</label><select class="field" name="currency"><option>USD</option><option>EUR</option><option>GBP</option><option>TRY</option></select></div>'
      '<div><label>هر یک واحد ارز چند تومان است؟</label><input class="field" name="toman_per_unit" type="number" min="1" step="0.01" required></div>'
      '<div><label>کد دارایی ثابت (اختیاری)</label><input class="field" name="asset" placeholder="مثلاً usdt-tron"></div>'
      '<div class="wide"><label>API Key</label><input class="field" type="password" name="api_key" autocomplete="new-password" placeholder="کلید API پذیرنده" required></div>'
      '<div class="wide"><label>Webhook Signing Secret</label><input class="field" type="password" name="webhook_secret" autocomplete="new-password" placeholder="کلید امضای وب‌هوک"></div>'
      '<div><label><input type="checkbox" name="enabled" value="1"> فعال‌سازی</label></div>'
      '<div><button class="btn">ذخیره تنظیمات Coino Live</button></div></form>'
      '<p class="muted">نشانی وب‌هوک: /payments/hub/webhook/coino_live — همین نشانی را در داشبورد درگاه ثبت کن.</p></section>'
      '<section class="glass panel"><h3>🔌 اتصال سایر درگاه‌ها با API استاندارد REST</h3>'
      '<p>برای سرویس‌هایی که API ساخت پرداخت و استعلام دارند. API باید HTTPS باشد و پاسخ ساخت پرداخت شامل id و checkout_url و پاسخ استعلام شامل status=paid، order_id، amount و currency باشد. سرویس‌های دیگر به آداپتور اختصاصی نیاز دارند.</p>'
      '<form method="post" action="/payments/hub/custom" class="form-grid">'
      f'<input type="hidden" name="_csrf" value="{token()}">'
      '<div><label>شناسه یکتا</label><input class="field" name="method_key" pattern="[a-zA-Z0-9_-]{2,48}" required></div>'
      '<div><label>نام درگاه</label><input class="field" name="name" maxlength="80" required></div>'
      '<div><label>واحد مبلغ</label><input class="field" name="currency" value="USD" maxlength="8" required></div>'
      '<div><label>هر واحد چند تومان است؟</label><input class="field" name="toman_per_unit" type="number" min="1" step="0.01" required></div>'
      '<div class="wide"><label>آدرس API ساخت پرداخت (HTTPS)</label><input class="field" name="create_url" type="url" required></div>'
      '<div class="wide"><label>آدرس API استعلام (HTTPS، با {payment_id})</label><input class="field" name="verify_url" type="url" required></div>'
      '<div class="wide"><label>API Key</label><input class="field" type="password" name="api_key" autocomplete="new-password" required></div>'
      '<div><label><input type="checkbox" name="enabled" value="1"> فعال‌سازی</label></div>'
      '<div><button class="btn">ذخیره درگاه سفارشی</button></div></form></section>'
      '<section class="glass panel"><h3>👛 کیف پول مستقیم مدیر</h3>'
      '<p>برای هر ارز و شبکه یک روش مستقل بساز. مبلغ دقیق رمزارز بر اساس نرخ تومان هر واحد محاسبه و برای سفارش اختصاصی می‌شود. مشتری TXID را ارسال می‌کند و مدیر پس از بررسی شبکه آن را تأیید می‌کند؛ این روش تا اتصال indexer بلاک‌چین، خودکار تأیید نمی‌شود.</p>'
      '<form method="post" action="/payments/hub/wallet" class="form-grid">'
      f'<input type="hidden" name="_csrf" value="{token()}">'
      '<div><label>شناسه روش</label><input class="field" name="method_key" placeholder="usdt_trc20" pattern="[a-zA-Z0-9_-]{2,48}" required></div>'
      '<div><label>نماد ارز</label><input class="field" name="asset" placeholder="USDT / BTC / TRX / BNB" required></div>'
      '<div><label>شبکه</label><input class="field" name="network" placeholder="TRC20 / Bitcoin / BEP20" required></div>'
      '<div class="wide"><label>آدرس کیف پول دریافت</label><input class="field" name="wallet_address" maxlength="200" required></div>'
      '<div><label>نرخ هر واحد رمزارز (تومان)</label><input class="field" type="number" name="toman_per_coin" min="0.00000001" step="0.00000001" required></div>'
      '<div><label>تعداد اعشار</label><input class="field" type="number" name="decimals" min="0" max="18" value="6" required></div>'
      '<div><label>تأییدهای لازم شبکه</label><input class="field" type="number" name="confirmations" min="1" max="10000" value="12" required></div>'
      '<div><label>قرارداد توکن (اختیاری)</label><input class="field" name="token_contract" maxlength="200"></div>'
      '<div class="wide"><label>توضیحات پرداخت</label><textarea class="field" name="instructions" maxlength="1000"></textarea></div>'
      '<div><label><input type="checkbox" name="enabled" value="1"> فعال‌سازی</label></div>'
      '<div><button class="btn">ذخیره کیف پول</button></div></form></section>'
      '<section class="glass panel"><h3>روش‌های میزبانی‌شده</h3><table><tr><th>شناسه</th><th>نام</th><th>نوع</th><th>وضعیت</th><th>عملیات</th></tr>')
    for m in methods:
        body+=(f'<tr><td>{escape(m["method_key"])}</td><td>{escape(m["name"])}</td><td>{escape(m["kind"])}</td><td>{"فعال" if m["enabled"] else "غیرفعال"}</td><td>'
          f'<form method="post" action="/payments/hub/hosted/{escape(m["method_key"])}/toggle"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">تغییر وضعیت</button></form></td></tr>')
    body+='</table><h3>ساخت لینک پرداخت برای سفارش</h3><form method="post" action="/payments/hub/order/link" class="form-grid">'
    body+=f'<input type="hidden" name="_csrf" value="{token()}"><div><label>شماره سفارش</label><input class="field" type="number" name="order_id" min="1" required></div><div><label>روش پرداخت</label><select class="field" name="method_key">'
    for key,label in banks:
        body+=f'<option value="{key}">{label}</option>'
    for m in methods:
        if m["enabled"]: body+=f'<option value="{escape(m["method_key"])}">{escape(m["name"])}</option>'
    for w in wallets:
        if w["enabled"]: body+=f'<option value="{escape(w["method_key"])}">{escape(w["asset"])} — {escape(w["network"])}</option>'
    body+='</select></div><div><button class="btn">ساخت لینک پرداخت مشخص</button></div></form>'
    body+='<form method="post" action="/payments/hub/order/checkout-link" class="form-grid"><input type="hidden" name="_csrf" value="'+token()+'"><div><label>شماره سفارش برای انتخاب روش توسط مشتری</label><input class="field" type="number" name="order_id" min="1" required></div><div><button class="btn">ساخت لینک انتخاب روش پرداخت</button></div></form></section>'
    body+='<section class="glass panel"><h3>کیف پول‌های مستقیم</h3><table><tr><th>ارز</th><th>شبکه</th><th>آدرس</th><th>نرخ تومان</th><th>وضعیت</th><th>عملیات</th></tr>'
    for w in wallets:
        body+=(f'<tr><td>{escape(w["asset"])}</td><td>{escape(w["network"])}</td><td>{escape(w["wallet_address"])}</td><td>{escape(w["toman_per_coin"])}</td><td>{"فعال" if w["enabled"] else "غیرفعال"}</td><td>'
          f'<form method="post" action="/payments/hub/wallet/{escape(w["method_key"])}/toggle"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">تغییر وضعیت</button></form></td></tr>')
    body+='</table></section><section class="glass panel"><h3>تراکنش‌های کیف پول در انتظار بررسی مدیر</h3><table><tr><th>سفارش</th><th>ارز/شبکه</th><th>مقدار</th><th>تأیید لازم</th><th>TXID</th><th>عملیات</th></tr>'
    for w in submitted:
        body+=(f'<tr><td>#{int(w["order_id"])} — {escape(str(w["username"]))} — {escape(order_display_label(w))}</td><td>{escape(w["asset"])} / {escape(w["network"])}</td>'
          f'<td>{escape(w["expected_amount"])}</td><td>{int(w["confirmations"])} تأیید</td><td>{escape(w["txid"])}</td><td>'
          f'<form method="post" action="/payments/hub/wallet/{int(w["id"])}/review" style="display:inline">'
          f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn" name="decision" value="approve">تأیید پرداخت</button> '
          '<button class="btn" name="decision" value="reject">رد</button></form></td></tr>')
    body+='</table></section><section class="glass panel"><h3>رسیدهای کارت‌به‌کارت در انتظار بررسی</h3><table><tr><th>سفارش</th><th>مبلغ</th><th>شماره پیگیری</th><th>عملیات</th></tr>'
    for p in manual_submitted:
        body+=(f'<tr><td>#{int(p["order_id"])} — {escape(str(p["username"]))} — {escape(order_display_label(p))}</td><td>{int(p["amount_toman"]):,} تومان</td><td>{escape(p["reference"])}</td><td>'
          f'<form method="post" action="/payments/hub/manual/{int(p["id"])}/review" style="display:inline"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" name="decision" value="approve">تأیید پرداخت</button> <button class="btn" name="decision" value="reject">رد</button></form></td></tr>')
    body+='</table></section>'
    return page("درگاه‌های پیشرفته و رمزارز",body)

@bp.post("/payments/hub/coino")
@auth
def save_coino():
    check()
    try:
        config={"api_key":request.form.get("api_key","").strip(),
          "webhook_secret":request.form.get("webhook_secret","").strip(),
          "currency":request.form.get("currency","USD").upper(),
          "toman_per_unit":request.form.get("toman_per_unit","").strip(),
          "asset":request.form.get("asset","").strip()}
        if not config["api_key"] or not config["webhook_secret"]: raise ValueError("API Key و کلید امضای وب‌هوک الزامی هستند.")
        if config["currency"] not in {"USD","EUR","GBP","TRY"}: raise ValueError("واحد قیمت‌گذاری نامعتبر است.")
        if Decimal(config["toman_per_unit"])<=0: raise ValueError("نرخ تبدیل باید مثبت باشد.")
        with closing(db()) as c:
            ensure_hub_tables(c)
            save_hosted_method(c,"coino_live","coino_live",request.form.get("name","Coino Live"),config,request.form.get("enabled")=="1")
            c.commit()
        flash("تنظیمات Coino Live ذخیره شد.")
    except Exception as exc: flash(str(exc)[:250])
    return redirect("/payments/hub")

@bp.post("/payments/hub/custom")
@auth
def save_custom():
    check()
    try:
        config={"api_key":request.form.get("api_key","").strip(),
          "create_url":request.form.get("create_url","").strip(),
          "verify_url":request.form.get("verify_url","").strip(),
          "currency":request.form.get("currency","USD").upper(),
          "toman_per_unit":request.form.get("toman_per_unit","").strip()}
        if not config["api_key"]: raise ValueError("API Key الزامی است.")
        if not config["currency"].isalnum() or len(config["currency"])>8: raise ValueError("واحد مبلغ نامعتبر است.")
        if Decimal(config["toman_per_unit"])<=0: raise ValueError("نرخ تبدیل باید مثبت باشد.")
        from .payment_hub import _validate_public_https
        _validate_public_https(config["create_url"]); _validate_public_https(config["verify_url"].replace("{payment_id}","test"))
        with closing(db()) as c:
            ensure_hub_tables(c)
            save_hosted_method(c,request.form.get("method_key","").lower(),"custom_rest",request.form.get("name",""),config,request.form.get("enabled")=="1")
            c.commit()
        flash("درگاه سفارشی ذخیره شد. پیش از استفاده واقعی، سازگاری API را با سفارش آزمایشی بررسی کن.")
    except Exception as exc: flash(str(exc)[:250])
    return redirect("/payments/hub")

@bp.post("/payments/hub/hosted/<method_key>/toggle")
@auth
def toggle_hosted(method_key):
    check()
    with closing(db()) as c:
        ensure_hub_tables(c)
        row=c.execute("SELECT enabled FROM payment_methods WHERE method_key=?",(method_key,)).fetchone()
        if not row: abort(404)
        c.execute("UPDATE payment_methods SET enabled=?,updated_at=CURRENT_TIMESTAMP WHERE method_key=?",
                  (0 if row["enabled"] else 1,method_key))
        c.commit()
    flash("وضعیت درگاه تغییر کرد.")
    return redirect("/payments/hub")

@bp.post("/payments/hub/wallet/<method_key>/toggle")
@auth
def toggle_wallet(method_key):
    check()
    with closing(db()) as c:
        ensure_hub_tables(c)
        row=c.execute("SELECT enabled FROM crypto_wallet_methods WHERE method_key=?",(method_key,)).fetchone()
        if not row: abort(404)
        c.execute("UPDATE crypto_wallet_methods SET enabled=?,updated_at=CURRENT_TIMESTAMP WHERE method_key=?",
                  (0 if row["enabled"] else 1,method_key))
        c.commit()
    flash("وضعیت کیف پول تغییر کرد.")
    return redirect("/payments/hub")

@bp.post("/payments/hub/wallet")
@auth
def save_wallet():
    check()
    try:
        with closing(db()) as c:
            ensure_hub_tables(c)
            save_wallet_method(c,request.form.get("method_key","").lower(),
              request.form.get("asset",""),request.form.get("network",""),
              request.form.get("wallet_address",""),request.form.get("toman_per_coin",""),
              int(request.form.get("decimals","6")),int(request.form.get("confirmations","12")),
              request.form.get("instructions",""),request.form.get("enabled")=="1",
              request.form.get("token_contract",""))
            c.commit()
        flash("روش کیف پول ذخیره شد.")
    except Exception as exc: flash(str(exc)[:250])
    return redirect("/payments/hub")

@bp.post("/payments/hub/order/checkout-link")
@auth
def create_checkout_selection_link():
    check()
    try:
        order_id=int(request.form.get("order_id","0")); base=_base()
        raw,digest=new_hub_token()
        expires=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()
        with closing(db()) as c:
            ensure_hub_tables(c)
            order=c.execute("SELECT id,amount,status FROM orders WHERE id=?",(order_id,)).fetchone()
            if not order or order["status"]!="awaiting_receipt": raise ValueError("سفارش در انتظار پرداخت پیدا نشد.")
            active=c.execute("SELECT status FROM payment_checkout_sessions WHERE order_id=?",(order_id,)).fetchone()
            if active and active["status"]=="pending": raise ValueError("برای این سفارش لینک انتخاب روش فعال وجود دارد.")
            c.execute("""INSERT INTO payment_checkout_sessions(order_id,token_hash,amount_toman,status,expires_at)
              VALUES(?,?,?,'pending',?) ON CONFLICT(order_id) DO UPDATE SET token_hash=excluded.token_hash,
              amount_toman=excluded.amount_toman,status='pending',expires_at=excluded.expires_at,
              updated_at=CURRENT_TIMESTAMP""",(order_id,digest,int(order["amount"]),expires))
            c.commit()
        flash("لینک انتخاب روش پرداخت: "+base+"/pay/select/"+raw)
    except Exception as exc: flash(str(exc)[:250])
    return redirect("/payments/hub")

@bp.post("/payments/hub/manual/<int:payment_id>/review")
@auth
def review_manual_card(payment_id):
    check()
    decision=request.form.get("decision","")
    if decision not in ("approve","reject"): abort(400)
    try:
        with closing(db()) as c:
            ensure_hub_tables(c)
            row=c.execute("SELECT * FROM manual_card_payments WHERE id=?",(payment_id,)).fetchone()
            if not row or row["status"]!="submitted": raise ValueError("رسید در انتظار بررسی پیدا نشد.")
            if decision=="approve":
                _mark_paid(c,row["order_id"],row["amount_toman"],"manual_card",row["reference"])
                status="paid"
            else:
                status="rejected"
            c.execute("UPDATE manual_card_payments SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='submitted'",(status,payment_id))
            c.commit()
        flash("پرداخت کارت‌به‌کارت تأیید شد و سفارش برای تحویل به صف بررسی رفت." if decision=="approve" else "رسید کارت‌به‌کارت رد شد.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/payments/hub")


@bp.get("/pay/select/<raw_token>")
def payment_method_select(raw_token):
    digest=hashlib.sha256(raw_token.encode()).hexdigest()
    with closing(db()) as c:
        ensure_hub_tables(c)
        row=c.execute("""SELECT s.*,o.username,o.plan_code,o.protocol,o.volume_gb,o.months,o.status AS order_status,o.amount AS current_amount
          FROM payment_checkout_sessions s JOIN orders o ON o.id=s.order_id
          WHERE s.token_hash=?""",(digest,)).fetchone()
        methods=list_hosted_methods(c); wallets=list_wallet_methods(c,enabled_only=True)
        c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        manual_cfg={k:(c.execute("SELECT value FROM settings WHERE key=?",(k,)).fetchone() or [""])[0] for k in ("manual_payment_enabled","card_number","cardholder_name","payment_instructions")}
        from .payment_gateways import get_provider_config
        banks=[(key,label) for key,label in (("zarinpal","زرین‌پال"),("zibal","زیبال"))
               if (get_provider_config(c,key) or {}).get("enabled")]
    if not row or row["status"]!="pending" or row["order_status"]!="awaiting_receipt" or int(row["current_amount"])!=int(row["amount_toman"]) or row["expires_at"]<=datetime.now(timezone.utc).isoformat(): abort(404)
    choices=[]
    for key,label in banks: choices.append((key,label,"پرداخت بانکی"))
    if manual_cfg["manual_payment_enabled"]=="1" and manual_cfg["card_number"] and manual_cfg["cardholder_name"]:
        choices.append(("manual_card","کارت‌به‌کارت","پرداخت با کارت بانکی و ثبت شماره پیگیری؛ بررسی توسط مدیر"))
    for m in methods:
        if m["enabled"]: choices.append((m["method_key"],m["name"],"درگاه میزبانی‌شده"))
    for w in wallets:
        choices.append((w["method_key"],w["asset"]+" — "+w["network"],"واریز مستقیم کیف پول"))
    body=('<section class="glass panel"><h2>انتخاب روش پرداخت</h2>'
      f'<p>سفارش: {escape(order_display_label(row))}</p><p>مبلغ: <strong>{int(row["amount_toman"]):,} تومان</strong></p>'
      '<p>روش پرداخت موردنظر را انتخاب کن. فقط یک روش برای این فاکتور قابل ثبت است.</p>')
    for key,label,description in choices:
        body+=(f'<form method="post" action="/pay/select/{escape(raw_token)}" class="glass panel">'
          f'<input type="hidden" name="method_key" value="{escape(key)}"><h3>{escape(label)}</h3>'
          f'<p>{escape(description)}</p><button class="btn">انتخاب و ادامه</button></form>')
    if not choices: body+='<p>در حال حاضر روش پرداخت فعالی وجود ندارد. با پشتیبانی تماس بگیر.</p>'
    body+='</section>'
    return page("انتخاب روش پرداخت",body)

@bp.post("/pay/select/<raw_token>")
def payment_method_select_submit(raw_token):
    digest=hashlib.sha256(raw_token.encode()).hexdigest()
    method_key=request.form.get("method_key","")
    try:
        base=_base()
        with closing(db()) as c:
            ensure_hub_tables(c)
            session_row=c.execute("""SELECT s.*,o.status AS order_status,o.amount AS current_amount FROM payment_checkout_sessions s
              JOIN orders o ON o.id=s.order_id WHERE s.token_hash=?""",(digest,)).fetchone()
            if not session_row or session_row["status"]!="pending" or session_row["order_status"]!="awaiting_receipt" or int(session_row["current_amount"])!=int(session_row["amount_toman"]) or session_row["expires_at"]<=datetime.now(timezone.utc).isoformat():
                abort(404)
            order_id=int(session_row["order_id"]); order_amount=int(session_row["amount_toman"])
            prior=c.execute("SELECT status FROM payment_hub_transactions WHERE order_id=?",(order_id,)).fetchone()
            prior_wallet=c.execute("SELECT status FROM crypto_wallet_payments WHERE order_id=?",(order_id,)).fetchone()
            legacy=c.execute("SELECT status FROM gateway_payments WHERE order_id=?",(order_id,)).fetchone()
            manual_prior=c.execute("SELECT status FROM manual_card_payments WHERE order_id=?",(order_id,)).fetchone() if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_card_payments'").fetchone() else None
            if any(x and x["status"] in ("open","confirming","partially_paid","pending","submitted","paid") for x in (prior,prior_wallet,legacy,manual_prior)):
                raise ValueError("برای این سفارش قبلاً پرداخت یا فاکتور فعالی ثبت شده است.")
            hosted=get_hosted_method(c,method_key)
            wallet=c.execute("SELECT * FROM crypto_wallet_methods WHERE method_key=? AND enabled=1",(method_key,)).fetchone()
            if method_key=="manual_card":
                c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                cfg={k:(c.execute("SELECT value FROM settings WHERE key=?",(k,)).fetchone() or [""])[0] for k in ("manual_payment_enabled","card_number","cardholder_name","payment_instructions")}
                if cfg["manual_payment_enabled"]!="1" or not cfg["card_number"] or not cfg["cardholder_name"]:
                    raise ValueError("کارت‌به‌کارت توسط مدیر فعال نشده است.")
                child,child_hash=new_hub_token()
                c.execute("""CREATE TABLE IF NOT EXISTS manual_card_payments(id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER NOT NULL UNIQUE,token_hash TEXT NOT NULL UNIQUE,amount_toman INTEGER NOT NULL,card_number TEXT NOT NULL,cardholder_name TEXT NOT NULL,instructions TEXT NOT NULL DEFAULT '',reference TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','submitted','paid','rejected','expired')),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
                c.execute("""INSERT INTO manual_card_payments(order_id,token_hash,amount_toman,card_number,cardholder_name,instructions,status)
                  VALUES(?,?,?,?,?,?,'pending') ON CONFLICT(order_id) DO UPDATE SET token_hash=excluded.token_hash,amount_toman=excluded.amount_toman,card_number=excluded.card_number,cardholder_name=excluded.cardholder_name,instructions=excluded.instructions,reference='',status='pending',updated_at=CURRENT_TIMESTAMP""",
                  (order_id,child_hash,order_amount,cfg["card_number"],cfg["cardholder_name"],cfg["payment_instructions"]))
                link=base+"/pay/"+child
            elif method_key in ("zarinpal","zibal"):
                from .payment_gateways import get_provider_config,new_checkout_token
                cfg=get_provider_config(c,method_key)
                if not cfg or not cfg["enabled"]: raise ValueError("درگاه بانکی فعال نیست.")
                child,child_hash=new_checkout_token()
                c.execute("""INSERT INTO gateway_payments(order_id,provider,token_hash,amount_toman,amount_rial,status)
                  VALUES(?,?,?,?,?,'pending') ON CONFLICT(order_id) DO UPDATE SET provider=excluded.provider,token_hash=excluded.token_hash,amount_toman=excluded.amount_toman,amount_rial=excluded.amount_rial,gateway_token='',reference='',status='pending',updated_at=CURRENT_TIMESTAMP""",(order_id,method_key,child_hash,order_amount,order_amount*10))
                link=base+"/checkout/"+child
            elif hosted and hosted["enabled"]:
                child,child_hash=new_hub_token(); idem=secrets.token_urlsafe(24); cfg=hosted["config"]
                amount=_amount_for_currency(order_amount,cfg["toman_per_unit"])
                c.execute("""INSERT INTO payment_hub_transactions(order_id,method_key,token_hash,idempotency_key,
                  amount_toman,requested_amount,requested_currency,status)
                  VALUES(?,?,?,?,?,?,?,'open') ON CONFLICT(order_id) DO UPDATE SET method_key=excluded.method_key,token_hash=excluded.token_hash,idempotency_key=excluded.idempotency_key,provider_payment_id='',checkout_url='',amount_toman=excluded.amount_toman,requested_amount=excluded.requested_amount,requested_currency=excluded.requested_currency,status='open',reference='',provider_payload='',updated_at=CURRENT_TIMESTAMP""",(order_id,method_key,child_hash,idem,order_amount,amount,cfg["currency"]))
                link=base+"/pay/"+child
            elif wallet:
                child,child_hash=new_hub_token()
                expected=wallet_quote(order_amount,wallet["toman_per_coin"],wallet["decimals"])
                expires=(datetime.now(timezone.utc)+timedelta(minutes=60)).isoformat()
                c.execute("""INSERT INTO crypto_wallet_payments(order_id,method_key,token_hash,amount_toman,
                  expected_amount,asset,network,wallet_address,confirmations,instructions,status,expires_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?) ON CONFLICT(order_id) DO UPDATE SET method_key=excluded.method_key,token_hash=excluded.token_hash,amount_toman=excluded.amount_toman,expected_amount=excluded.expected_amount,asset=excluded.asset,network=excluded.network,wallet_address=excluded.wallet_address,confirmations=excluded.confirmations,instructions=excluded.instructions,txid='',status='pending',expires_at=excluded.expires_at,updated_at=CURRENT_TIMESTAMP""",
                  (order_id,method_key,child_hash,order_amount,expected,wallet["asset"],wallet["network"],
                   wallet["wallet_address"],int(wallet["confirmations"]),wallet["instructions"],expires))
                link=base+"/pay/"+child
            else:
                raise ValueError("روش پرداخت انتخاب‌شده فعال نیست یا وجود ندارد.")
            c.execute("UPDATE payment_checkout_sessions SET status='used',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",(int(session_row["id"]),))
            c.commit()
        return redirect(link,code=303)
    except Exception as exc:
        app.logger.exception("payment method selection failed")
        return page("انتخاب روش پرداخت",'<section class="glass panel">این روش قابل استفاده نیست یا فاکتور قبلاً مصرف شده است. به صفحه انتخاب روش بازگرد و وضعیت را بررسی کن.</section>'),400

@bp.post("/payments/hub/order/link")
@auth
def create_hub_link():
    check()
    try:
        order_id=int(request.form.get("order_id","0")); method_key=request.form.get("method_key","")
        base=_base()
        with closing(db()) as c:
            ensure_hub_tables(c)
            order=c.execute("SELECT id,amount,status FROM orders WHERE id=?",(order_id,)).fetchone()
            if not order or order["status"]!="awaiting_receipt": raise ValueError("سفارش در انتظار پرداخت پیدا نشد.")
            prior=c.execute("SELECT status FROM payment_hub_transactions WHERE order_id=?",(order_id,)).fetchone()
            prior_wallet=c.execute("SELECT status FROM crypto_wallet_payments WHERE order_id=?",(order_id,)).fetchone()
            if prior and prior["status"] in ("open","confirming","partially_paid","paid"):
                raise ValueError("برای این سفارش قبلاً لینک پرداخت فعال یا پرداخت‌شده وجود دارد.")
            if prior_wallet and prior_wallet["status"] in ("pending","submitted","paid"):
                raise ValueError("برای این سفارش قبلاً فاکتور کیف پول فعال یا در انتظار بررسی وجود دارد.")
            hosted=get_hosted_method(c,method_key)
            wallet=c.execute("SELECT * FROM crypto_wallet_methods WHERE method_key=? AND enabled=1",(method_key,)).fetchone()
            if method_key in ("zarinpal","zibal"):
                from .payment_gateways import get_provider_config,new_checkout_token
                cfg=get_provider_config(c,method_key)
                if not cfg or not cfg["enabled"]: raise ValueError("این درگاه بانکی فعال نشده است.")
                legacy=c.execute("SELECT status FROM gateway_payments WHERE order_id=?",(order_id,)).fetchone()
                if legacy and legacy["status"] in ("pending","paid"): raise ValueError("برای این سفارش لینک بانکی فعال یا پرداخت‌شده وجود دارد.")
                raw,digest=new_checkout_token()
                c.execute("""INSERT INTO gateway_payments(order_id,provider,token_hash,amount_toman,amount_rial,status)
                  VALUES(?,?,?,?,?,'pending') ON CONFLICT(order_id) DO UPDATE SET provider=excluded.provider,
                  token_hash=excluded.token_hash,amount_toman=excluded.amount_toman,amount_rial=excluded.amount_rial,
                  gateway_token='',reference='',status='pending',updated_at=CURRENT_TIMESTAMP""",
                  (order_id,method_key,digest,int(order["amount"]),int(order["amount"])*10))
                c.commit(); link=base+"/checkout/"+raw
            elif hosted and hosted["enabled"]:
                raw,digest=new_hub_token(); idem=secrets.token_urlsafe(24)
                cfg=hosted["config"]
                amount=_amount_for_currency(order["amount"],cfg["toman_per_unit"])
                c.execute("""INSERT INTO payment_hub_transactions(order_id,method_key,token_hash,idempotency_key,
                  amount_toman,requested_amount,requested_currency,status)
                  VALUES(?,?,?,?,?,?,?,'open') ON CONFLICT(order_id) DO UPDATE SET
                  method_key=excluded.method_key,token_hash=excluded.token_hash,idempotency_key=excluded.idempotency_key,
                  provider_payment_id='',checkout_url='',amount_toman=excluded.amount_toman,
                  requested_amount=excluded.requested_amount,requested_currency=excluded.requested_currency,
                  status='open',reference='',provider_payload='',updated_at=CURRENT_TIMESTAMP""",
                  (order_id,method_key,digest,idem,int(order["amount"]),amount,cfg["currency"]))
                c.commit(); link=base+"/pay/"+raw
            elif wallet:
                raw,digest=new_hub_token()
                expected=wallet_quote(order["amount"],wallet["toman_per_coin"],wallet["decimals"])
                expires=(datetime.now(timezone.utc)+timedelta(minutes=60)).isoformat()
                c.execute("""INSERT INTO crypto_wallet_payments(order_id,method_key,token_hash,amount_toman,
                  expected_amount,asset,network,wallet_address,confirmations,instructions,status,expires_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?) ON CONFLICT(order_id) DO UPDATE SET
                  method_key=excluded.method_key,token_hash=excluded.token_hash,amount_toman=excluded.amount_toman,
                  expected_amount=excluded.expected_amount,asset=excluded.asset,network=excluded.network,
                  wallet_address=excluded.wallet_address,txid='',status='pending',expires_at=excluded.expires_at,
                  updated_at=CURRENT_TIMESTAMP""",
                  (order_id,method_key,digest,int(order["amount"]),expected,wallet["asset"],wallet["network"],wallet["wallet_address"],int(wallet["confirmations"]),wallet["instructions"],expires))
                c.commit(); link=base+"/pay/"+raw
            else: raise ValueError("روش پرداخت انتخاب‌شده فعال نیست یا وجود ندارد.")
        flash("لینک پرداخت ساخته شد: "+link)
    except Exception as exc: flash(str(exc)[:250])
    return redirect("/payments/hub")

@bp.get("/pay/<raw_token>")
def pay_page(raw_token):
    digest=hashlib.sha256(raw_token.encode()).hexdigest()
    with closing(db()) as c:
        ensure_hub_tables(c)
        row=c.execute("""SELECT p.*,o.username,o.plan_code,o.protocol,o.volume_gb,o.months FROM payment_hub_transactions p
          JOIN orders o ON o.id=p.order_id WHERE p.token_hash=?""",(digest,)).fetchone()
        wallet=c.execute("""SELECT p.*,o.username,o.plan_code,o.protocol,o.volume_gb,o.months FROM crypto_wallet_payments p
          JOIN orders o ON o.id=p.order_id WHERE p.token_hash=?""",(digest,)).fetchone()
        manual=c.execute("""SELECT p.*,o.username,o.plan_code,o.protocol,o.volume_gb,o.months FROM manual_card_payments p JOIN orders o ON o.id=p.order_id WHERE p.token_hash=?""",(digest,)).fetchone() if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_card_payments'").fetchone() else None
        if wallet and wallet["status"]=="pending" and wallet["expires_at"]<=datetime.now(timezone.utc).isoformat():
            c.execute("UPDATE crypto_wallet_payments SET status='expired',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",(int(wallet["id"]),))
            c.commit()
            wallet=c.execute("""SELECT p.*,o.username,o.plan_code,o.protocol,o.volume_gb,o.months FROM crypto_wallet_payments p
              JOIN orders o ON o.id=p.order_id WHERE p.token_hash=?""",(digest,)).fetchone()
    if row:
        if row["status"]=="paid": return page("پرداخت تأیید شد",'<section class="glass panel">این سفارش قبلاً پرداخت شده است.</section>')
        body=('<section class="glass panel"><h2>پرداخت امن سفارش</h2>'
          f'<p>سفارش: {escape(order_display_label(row))}</p><p>مبلغ مرجع: {int(row["amount_toman"]):,} تومان</p>'
          f'<p>مبلغ درگاه: {escape(row["requested_amount"])} {escape(row["requested_currency"])}</p>'
          '<p>پس از انتقال به درگاه، تأیید نهایی فقط از سرور درگاه انجام می‌شود.</p>'
          '<form method="post"><button class="btn">ادامه به درگاه پرداخت</button></form></section>')
        return page("پرداخت سفارش",body)
    if manual:
        if manual["status"] in ("paid","rejected","expired"):
            return page("وضعیت کارت‌به‌کارت",f'<section class="glass panel">وضعیت پرداخت: {escape(manual["status"])}</section>')
        if manual["status"]=="submitted":
            return page("رسید ثبت شد",'<section class="glass panel">شماره پیگیری ثبت شد و در انتظار بررسی مدیر است. تا اعلام نتیجه، از پرداخت مجدد خودداری کنید.</section>')
        body=('<section class="glass panel"><h2>پرداخت کارت‌به‌کارت</h2>'
          f'<p>سفارش: {escape(order_display_label(manual))}</p><p>مبلغ دقیق: <strong>{int(manual["amount_toman"]):,} تومان</strong></p>'
          f'<p>شماره کارت مقصد: <strong>{escape(manual["card_number"])}</strong></p><p>به نام: <strong>{escape(manual["cardholder_name"])}</strong></p>'
          f'<p>{escape(manual["instructions"])}</p><form method="post"><label>شماره پیگیری / مرجع بانکی</label><input class="field" name="reference" minlength="6" maxlength="100" required><button class="btn">ثبت پرداخت برای بررسی مدیر</button></form></section>')
        return page("پرداخت کارت‌به‌کارت",body)
    if wallet:
        if wallet["status"] in ("paid","rejected","expired"): return page("وضعیت پرداخت",f'<section class="glass panel">وضعیت: {escape(wallet["status"])}</section>')
        if wallet["status"]=="submitted":
            return page("شناسه تراکنش ثبت شد",'<section class="glass panel">شناسه تراکنش شما ثبت شده و در انتظار بررسی مدیر است. لطفاً از ارسال مجدد وجه خودداری کنید.</section>')
        body=('<section class="glass panel"><h2>واریز مستقیم رمزارز</h2>'
          f'<p>سفارش: {escape(order_display_label(wallet))}</p><p>مبلغ سفارش: {int(wallet["amount_toman"]):,} تومان</p>'
          f'<p>مقدار دقیق قابل واریز: <strong>{escape(wallet["expected_amount"])} {escape(wallet["asset"])}</strong></p>'
          f'<p>شبکه: <strong>{escape(wallet["network"])}</strong></p>'
          f'<p>آدرس کیف پول: <code>{escape(wallet["wallet_address"])}</code></p>'
          '<p>فقط از شبکه مشخص‌شده استفاده کن. پس از انتقال، TXID را ثبت کن. تأیید نهایی پس از بررسی مدیر انجام می‌شود.</p>'
          f'<p>{escape(wallet["instructions"])}</p>'
          '<form method="post"><input class="field" name="txid" minlength="16" maxlength="180" required placeholder="شناسه تراکنش TXID">'
          '<button class="btn">ثبت شناسه تراکنش</button></form></section>')
        return page("پرداخت رمزارزی مستقیم",body)
    abort(404)

@bp.post("/pay/<raw_token>")
def pay_start(raw_token):
    digest=hashlib.sha256(raw_token.encode()).hexdigest()
    try:
        with closing(db()) as c:
            ensure_hub_tables(c)
            row=c.execute("SELECT * FROM payment_hub_transactions WHERE token_hash=?",(digest,)).fetchone()
            if not row:
                manual=c.execute("SELECT * FROM manual_card_payments WHERE token_hash=?",(digest,)).fetchone() if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_card_payments'").fetchone() else None
                if manual:
                    reference=request.form.get("reference","").strip()
                    if not re.fullmatch(r"[A-Za-z0-9۰-۹٠-٩-]{6,100}",reference): raise ValueError("شماره پیگیری باید حداقل ۶ نویسه معتبر داشته باشد.")
                    cur=c.execute("UPDATE manual_card_payments SET reference=?,status='submitted',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",(reference,int(manual["id"])))
                    if cur.rowcount!=1: raise ValueError("این پرداخت قبلاً ثبت شده یا وضعیت آن تغییر کرده است.")
                    c.commit()
                    return page("رسید ثبت شد",'<section class="glass panel">شماره پیگیری ثبت شد و پس از بررسی مدیر نتیجه اعلام می‌شود.</section>')
                wallet=c.execute("SELECT * FROM crypto_wallet_payments WHERE token_hash=?",(digest,)).fetchone()
                if not wallet or wallet["status"] not in ("pending","submitted"): abort(404)
                txid=request.form.get("txid","").strip()
                if not re.fullmatch(r"[A-Za-z0-9_-]{16,180}",txid): raise ValueError("فرمت TXID نامعتبر است.")
                if str(wallet["expires_at"])<=datetime.now(timezone.utc).isoformat():
                    c.execute("UPDATE crypto_wallet_payments SET status='expired',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",(int(wallet["id"]),))
                    c.commit()
                    raise ValueError("مهلت این فاکتور تمام شده است؛ از مدیر لینک جدید بگیر.")
                cur=c.execute("UPDATE crypto_wallet_payments SET txid=?,status='submitted',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",(txid,int(wallet["id"])))
                if cur.rowcount!=1: raise ValueError("این پرداخت قبلاً ثبت شده یا وضعیت آن تغییر کرده است.")
                c.commit()
                return page("شناسه تراکنش ثبت شد",'<section class="glass panel">TXID ثبت شد. پس از بررسی شبکه و تعداد تأییدهای لازم، مدیر نتیجه را اعلام می‌کند. این صفحه را نگه دار.</section>')
            if row["status"] not in ("open","confirming","partially_paid"): abort(404)
            method=get_hosted_method(c,row["method_key"])
            if not method or not method["enabled"]: raise ValueError("درگاه غیرفعال است.")
            base=_base()
            success=base+"/payments/hub/return/"+raw_token
            cancel=base+"/pay/"+raw_token
            if method["kind"]=="coino_live":
                if Decimal(row["requested_amount"])<Decimal("1"):
                    raise ValueError("حداقل مبلغ درگاه Coino Live برابر ۱ واحد از ارز قیمت‌گذاری است.")
                data=create_coino_payment(method["config"]["api_key"],row["requested_amount"],
                  row["requested_currency"],row["order_id"],row["idempotency_key"],success,cancel,
                  base+"/payments/hub/webhook/"+row["method_key"],method["config"].get("asset",""))
            else:
                data=create_custom_rest_payment(method["config"],row["requested_amount"],
                  row["requested_currency"],row["order_id"],row["idempotency_key"],
                  base+"/payments/hub/webhook/"+row["method_key"],success,cancel)
            c.execute("""UPDATE payment_hub_transactions SET provider_payment_id=?,checkout_url=?,
              provider_payload=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
              (str(data["id"]),str(data["checkout_url"]),json.dumps(data,ensure_ascii=False)[:12000],int(row["id"])))
            c.commit()
        return redirect(data["checkout_url"],code=303)
    except sqlite3.IntegrityError:
        return page("شناسه تراکنش تکراری",'<section class="glass panel">این TXID قبلاً برای سفارش دیگری ثبت شده است. شناسه تراکنش را بررسی کن.</section>'),409
    except HTTPException:
        raise
    except Exception as exc:
        app.logger.exception("hosted payment creation failed")
        return page("ساخت پرداخت ناموفق",'<section class="glass panel">درگاه نتوانست پرداخت را ایجاد کند. اطلاعات اتصال و وضعیت پذیرنده را بررسی کنید.</section>'),502

@bp.get("/payments/hub/return/<raw_token>")
def hosted_return(raw_token):
    digest=hashlib.sha256(raw_token.encode()).hexdigest()
    try:
        with closing(db()) as c:
            ensure_hub_tables(c)
            row=c.execute("SELECT * FROM payment_hub_transactions WHERE token_hash=?",(digest,)).fetchone()
            if not row: abort(404)
            method=get_hosted_method(c,row["method_key"])
            if not method or not row["provider_payment_id"]: raise ValueError("اطلاعات پرداخت پیدا نشد.")
            ok=_verify_hosted_and_mark(c,row,method)
            c.commit()
        if ok: return page("پرداخت تأیید شد",'<section class="glass panel"><h2>پرداخت با موفقیت تأیید شد</h2><p>سفارش برای بررسی و تحویل سرویس به مدیر ارسال شد.</p></section>')
        return page("در انتظار تأیید",'<section class="glass panel">پرداخت هنوز در وضعیت نهایی نیست. پس از تأیید شبکه، وضعیت سفارش به‌روزرسانی می‌شود.</section>')
    except HTTPException:
        raise
    except Exception:
        app.logger.exception("hosted payment return verification failed")
        return page("در انتظار تأیید",'<section class="glass panel">نتیجه پرداخت هنوز از API درگاه تأیید نشده است. سفارش تحویل داده نشده است.</section>'),503

@bp.route("/payments/hub/webhook/<method_key>",methods=["POST"])
def hosted_webhook(method_key):
    raw=request.get_data(cache=True)
    try:
        with closing(db()) as c:
            ensure_hub_tables(c)
            method=get_hosted_method(c,method_key)
            if not method or not method["enabled"]: abort(404)
            if method["kind"]=="coino_live":
                if not verify_coino_signature(raw,request.headers.get("X-Coino-Signature",""),method["config"]["webhook_secret"]):
                    abort(401)
                event=json.loads(raw.decode("utf-8")); payment_id=str((event.get("data") or {}).get("id") or event.get("id") or "")
            else:
                event=request.get_json(silent=True) or {}; payment_id=str(event.get("payment_id") or event.get("id") or "")
            if not payment_id: abort(400)
            row=c.execute("SELECT * FROM payment_hub_transactions WHERE method_key=? AND provider_payment_id=?",(method_key,payment_id)).fetchone()
            if not row: abort(404)
            if row["status"]!="paid":
                _verify_hosted_and_mark(c,row,method)
                c.commit()
        return ("ok",200)
    except HTTPException:
        raise
    except Exception:
        app.logger.exception("payment webhook failed")
        return ("verification failed",503)

@bp.post("/payments/hub/wallet/<int:payment_id>/review")
@auth
def wallet_review(payment_id):
    check(); decision=request.form.get("decision","")
    if decision not in ("approve","reject"): abort(400)
    try:
        with closing(db()) as c:
            ensure_hub_tables(c)
            row=c.execute("SELECT * FROM crypto_wallet_payments WHERE id=?",(payment_id,)).fetchone()
            if not row or row["status"]!="submitted": raise ValueError("تراکنش در انتظار بررسی پیدا نشد.")
            if decision=="approve":
                _mark_paid(c,row["order_id"],row["amount_toman"],"crypto_wallet_"+row["method_key"],row["txid"])
                c.execute("UPDATE crypto_wallet_payments SET status='paid',reviewed_by='admin',reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='submitted'",(payment_id,))
            else:
                c.execute("UPDATE crypto_wallet_payments SET status='rejected',reviewed_by='admin',reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='submitted'",(payment_id,))
            c.commit()
        flash("پرداخت کیف پول تأیید شد." if decision=="approve" else "تراکنش رد شد؛ سفارش پرداخت‌شده محسوب نمی‌شود.")
    except Exception as exc: flash(str(exc)[:250])
    return redirect("/payments/hub")

app.register_blueprint(bp)
