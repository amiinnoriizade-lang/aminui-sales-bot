"""Web checkout and verified callbacks for bank payment providers."""
import hashlib
import os
import re
import sqlite3
from contextlib import closing
from html import escape

from flask import Blueprint, request, redirect, flash, abort
from .web import app, auth, check, token, db, page, _record_security_event
from .payment_gateways import (ensure_payment_tables, save_provider_config,
    get_provider_config, create_gateway_payment, verify_gateway_payment, new_checkout_token)

bp=Blueprint("web_payments",__name__)

def _public_base():
    value=os.getenv("WEB_PUBLIC_URL","").strip().rstrip("/")
    if not value.startswith("https://"):
        raise RuntimeError("برای پرداخت بانکی، WEB_PUBLIC_URL باید دامنه عمومی HTTPS باشد.")
    return value

@bp.get("/payments")
@auth
def payment_settings():
    with closing(db()) as c:
        c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        ensure_payment_tables(c)
        configs={p:get_provider_config(c,p) for p in ("zarinpal","zibal")}
        stars=c.execute("SELECT value FROM settings WHERE key='stars_per_1000_toman'").fetchone()
        manual={k:(c.execute("SELECT value FROM settings WHERE key=?",(k,)).fetchone() or [""])[0] for k in ("card_number","cardholder_name","payment_instructions","manual_payment_enabled")}
    body='<section class="glass panel"><h3>مدیریت کامل درگاه‌ها و رمزارز</h3><p>برای اتصال درگاه رمزارزی میزبانی‌شده، کیف پول‌های BTC / USDT / TRX / BNB و شبکه‌های مختلف، یا API سفارشی وارد شوید.</p><a class="btn" href="/payments/hub">باز کردن مدیریت پیشرفته درگاه‌ها</a></section><section class="grid">'
    body+=('<article class="glass panel"><h3>⭐ پرداخت داخل ربات — Telegram Stars</h3>'
      '<p><strong>فعال برای خرید داخل تلگرام</strong></p><p>برای خدمات دیجیتال داخل ربات، پرداخت با XTR انجام می‌شود.</p>'
      '<form method="post" action="/payments/stars" class="form-grid"><input type="hidden" name="_csrf" value="'+token()+'">'
      '<div><label>نرخ Stars به‌ازای هر ۱٬۰۰۰ تومان</label><input class="field" type="number" min="1" max="1000" name="stars_per_1000_toman" value="'+escape(str(stars[0] if stars else "1"))+'" required></div>'
      '<div><button class="btn">ذخیره نرخ Stars</button></div></form></article>')
    body+=('<article class="glass panel"><h3>💳 کارت‌به‌کارت</h3>'
      '<p>پرداخت دستی با ارسال رسید و بررسی مدیر. این روش پرداخت خودکار بانکی نیست و تا تأیید رسید، سفارش تحویل نمی‌شود.</p>'
      '<form method="post" action="/payments/manual" class="form-grid"><input type="hidden" name="_csrf" value="'+token()+'">'
      '<div><label>شماره کارت مقصد</label><input class="field" name="card_number" inputmode="numeric" maxlength="64" value="'+escape(str(manual["card_number"]))+'" required></div>'
      '<div><label>نام صاحب کارت</label><input class="field" name="cardholder_name" maxlength="120" value="'+escape(str(manual["cardholder_name"]))+'" required></div>'
      '<div class="wide"><label>راهنمای پرداخت و ارسال رسید</label><textarea class="field" name="payment_instructions" maxlength="2000">'+escape(str(manual["payment_instructions"]))+'</textarea></div>'
      '<div><label><input type="checkbox" name="enabled" value="1" '+("checked" if manual["manual_payment_enabled"]=="1" else "")+'> فعال‌سازی کارت‌به‌کارت</label></div>'
      '<div><button class="btn">ذخیره تنظیمات کارت‌به‌کارت</button></div></form></article>')
    for provider,title,field in (("zarinpal","زرین‌پال","Merchant ID"),("zibal","زیبال","کلید پذیرنده")):
        cfg=configs[provider]
        state=("فعال در تنظیمات — حالت آزمایشی" if cfg and cfg["enabled"] and cfg["sandbox"] else "فعال در تنظیمات — حالت واقعی" if cfg and cfg["enabled"] else "متصل نشده / غیرفعال")
        body+=(f'<article class="glass panel"><h3>🏦 {title}</h3><p><strong>وضعیت: {state}</strong></p>'
          f'<form method="post" action="/payments/gateway/{provider}" class="form-grid">'
          f'<input type="hidden" name="_csrf" value="{token()}">'
          f'<div class="wide"><label>{field}</label><input class="field" type="password" name="merchant_secret" minlength="3" maxlength="500" autocomplete="new-password" placeholder="کلید را وارد کنید؛ مقدار قبلی نمایش داده نمی‌شود" {"required" if not cfg else ""}></div>'
          f'<div><label><input type="checkbox" name="sandbox" value="1" {"checked" if not cfg or cfg["sandbox"] else ""}> حالت آزمایشی</label></div>'
          f'<div><label><input type="checkbox" name="enabled" value="1" {"checked" if cfg and cfg["enabled"] else ""}> فعال‌سازی پس از ذخیره</label></div>'
          '<div class="wide"><button class="btn">ذخیره و اتصال درگاه</button></div></form>'
          '<p class="muted">کلید به‌صورت رمز‌شده در SQLite ذخیره می‌شود و در HTML یا گزارش‌ها نمایش داده نمی‌شود. فعال‌سازی فقط پس از واردکردن کلید معتبر انجام شود.</p></article>')
    body+=('</section><section class="glass panel"><h3>🔗 ساخت لینک پرداخت برای سفارش</h3>'
      '<p>این لینک را برای مشتری خارج از تلگرام ارسال کنید. سفارش باید در وضعیت «در انتظار پرداخت» باشد.</p>'
      '<form method="post" action="/payments/order/link" class="form-grid"><input type="hidden" name="_csrf" value="'+token()+'">'
      '<div><label>شماره سفارش</label><input class="field" type="number" name="order_id" min="1" required></div>'
      '<div><label>درگاه</label><select class="field" name="provider"><option value="zarinpal">زرین‌پال</option><option value="zibal">زیبال</option></select></div>'
      '<div><button class="btn">ساخت لینک امن پرداخت</button></div></form></section>')
    return page("روش‌های پرداخت",body)


@bp.post("/payments/stars")
@auth
def payment_stars_save():
    check()
    raw=request.form.get("stars_per_1000_toman","").strip()
    try:
        rate=int(raw)
        if str(rate)!=raw or not 1<=rate<=1000: raise ValueError()
    except (TypeError,ValueError):
        flash("نرخ Stars باید عدد صحیحی بین ۱ تا ۱٬۰۰۰ باشد.")
        return redirect("/payments")
    with closing(db()) as c:
        c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        c.execute("INSERT INTO settings(key,value) VALUES('stars_per_1000_toman',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(rate),))
        c.commit()
    flash("نرخ Telegram Stars ذخیره شد.")
    return redirect("/payments")

@bp.post("/payments/manual")
@auth
def payment_manual_save():
    check()
    vals={k:request.form.get(k,"").strip() for k in ("card_number","cardholder_name","payment_instructions")}
    enabled="1" if request.form.get("enabled")=="1" else "0"
    if len(vals["card_number"])>64 or len(vals["cardholder_name"])>120 or len(vals["payment_instructions"])>2000:
        flash("یکی از مقادیر بیش از حد مجاز طولانی است.")
        return redirect("/payments")
    if enabled and (len(re.sub(r"\\D","",vals["card_number"]))<16 or not vals["cardholder_name"]):
        flash("برای فعال‌سازی، شماره کارت معتبر و نام صاحب کارت را وارد کنید.")
        return redirect("/payments")
    with closing(db()) as c:
        c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        for key,value in vals.items():
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,value))
        c.execute("INSERT INTO settings(key,value) VALUES('manual_payment_enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(enabled,))
        c.commit()
    flash("تنظیمات کارت‌به‌کارت ذخیره و فعال شد. رسیدها باید پیش از تحویل سرویس توسط مدیر بررسی شوند." if enabled else "تنظیمات ذخیره شد و کارت‌به‌کارت غیرفعال است.")
    return redirect("/payments")

@bp.post("/payments/gateway/<provider>")
@auth
def payment_gateway_save(provider):
    check()
    secret=request.form.get("merchant_secret","").strip()
    enabled=request.form.get("enabled")=="1"
    sandbox=request.form.get("sandbox")=="1"
    if provider not in ("zarinpal","zibal"): abort(404)
    try:
        with closing(db()) as c:
            ensure_payment_tables(c)
            if not secret:
                old=get_provider_config(c,provider)
                if not old: raise ValueError("کلید پذیرنده را وارد کنید.")
                secret=old["secret"]
            save_provider_config(c,provider,secret,enabled,sandbox)
            c.commit()
        _record_security_event("payment_gateway_configured","admin","admin","admin",
            f"{provider}; enabled={int(enabled)}; sandbox={int(sandbox)}")
        flash("تنظیمات درگاه ذخیره شد. برای فعال‌سازی واقعی، ابتدا پرداخت آزمایشی و callback را بررسی کنید." if enabled else "اطلاعات درگاه ذخیره شد و درگاه غیرفعال است.")
    except Exception as exc:
        flash(str(exc)[:250])
    return redirect("/payments")


@bp.post("/payments/crypto")
@auth
def payment_crypto_save():
    check()
    with closing(db()) as c:
        c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        c.execute("INSERT INTO settings(key,value) VALUES('gateway_crypto_enabled','0') ON CONFLICT(key) DO UPDATE SET value='0'")
        c.commit()
    flash("پرداخت رمزارزی تا زمان پیاده‌سازی تأیید on-chain غیرفعال می‌ماند.")
    return redirect("/payments")

@bp.post("/payments/order/link")
@auth
def payment_link_create():
    check()
    try:
        order_id=int(request.form.get("order_id","0"))
        provider=request.form.get("provider","")
        public_base=_public_base()
        with closing(db()) as c:
            ensure_payment_tables(c)
            cfg=get_provider_config(c,provider)
            if not cfg or not cfg["enabled"]: raise ValueError("این درگاه تنظیم و فعال نشده است.")
            order=c.execute("SELECT id,amount,status FROM orders WHERE id=?",(order_id,)).fetchone()
            if not order or order["status"]!="awaiting_receipt": raise ValueError("سفارش پیدا نشد یا در انتظار پرداخت نیست.")
            existing=c.execute("SELECT status FROM gateway_payments WHERE order_id=?",(order_id,)).fetchone()
            if existing and existing["status"]=="paid": raise ValueError("این سفارش قبلاً پرداخت شده است.")
            raw,digest=new_checkout_token()
            c.execute("""INSERT INTO gateway_payments(order_id,provider,token_hash,amount_toman,amount_rial,status)
              VALUES(?,?,?,?,?,'pending') ON CONFLICT(order_id) DO UPDATE SET provider=excluded.provider,
              token_hash=excluded.token_hash,amount_toman=excluded.amount_toman,amount_rial=excluded.amount_rial,
              gateway_token='',reference='',status='pending',updated_at=CURRENT_TIMESTAMP""",
              (order_id,provider,digest,int(order["amount"]),int(order["amount"])*10))
            c.commit()
        link=public_base+"/checkout/"+raw
        flash("لینک پرداخت ساخته شد: "+link)
    except Exception as exc:
        flash(str(exc)[:300])
    return redirect("/payments")

@bp.get("/checkout/<raw_token>")
def checkout_page(raw_token):
    digest=hashlib.sha256(raw_token.encode()).hexdigest()
    with closing(db()) as c:
        ensure_payment_tables(c)
        row=c.execute("""SELECT p.provider,p.amount_toman,p.status,o.username,o.plan_code
          FROM gateway_payments p JOIN orders o ON o.id=p.order_id WHERE p.token_hash=?""",(digest,)).fetchone()
    if not row or row["status"]!="pending": abort(404)
    body=('<section class="glass panel"><h2>پرداخت سفارش AMIN SALES</h2>'
      f'<p>سفارش: {escape(str(row["plan_code"]))}</p><p>نام کاربری: {escape(str(row["username"]))}</p>'
      f'<p><strong>مبلغ: {int(row["amount_toman"]):,} تومان</strong></p>'
      '<p>پس از انتقال به درگاه، نتیجه پرداخت از سمت سرور تأیید می‌شود.</p>'
      '<form method="post"><button class="btn">انتقال به درگاه بانکی</button></form></section>')
    return page("پرداخت امن سفارش",body)

@bp.post("/checkout/<raw_token>")
def checkout_start(raw_token):
    digest=hashlib.sha256(raw_token.encode()).hexdigest()
    try:
        with closing(db()) as c:
            ensure_payment_tables(c)
            row=c.execute("""SELECT p.*,o.status AS order_status FROM gateway_payments p
              JOIN orders o ON o.id=p.order_id WHERE p.token_hash=?""",(digest,)).fetchone()
            if not row or row["status"]!="pending" or row["order_status"]!="awaiting_receipt": abort(404)
            cfg=get_provider_config(c,row["provider"])
            if not cfg or not cfg["enabled"]: raise ValueError("این درگاه در حال حاضر فعال نیست.")
            if row["gateway_token"]:
                if row["provider"]=="zarinpal":
                    pay_base="https://sandbox.zarinpal.com" if cfg["sandbox"] else "https://www.zarinpal.com"
                    pay_url=pay_base+"/pg/StartPay/"+row["gateway_token"]
                else:
                    pay_url="https://gateway.zibal.ir/start/"+row["gateway_token"]
            else:
                callback=_public_base()+"/payments/callback/"+row["provider"]
                gateway_token,pay_url=create_gateway_payment(row["provider"],cfg["secret"],cfg["sandbox"],
                  row["amount_toman"],callback,int(row["order_id"]),f"AMIN SALES order {row['order_id']}")
                c.execute("UPDATE gateway_payments SET gateway_token=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",
                  (gateway_token,int(row["id"])))
                c.commit()
        return redirect(pay_url,code=303)
    except Exception as exc:
        app.logger.exception("gateway payment request failed")
        return page("خطا در ساخت پرداخت",'<section class="glass panel">درخواست پرداخت ساخته نشد. لطفاً بعداً دوباره تلاش کنید.</section>'),502

@bp.get("/payments/callback/<provider>")
def payment_callback(provider):
    if provider not in ("zarinpal","zibal"): abort(404)
    gateway_token=(request.args.get("Authority","") if provider=="zarinpal" else request.args.get("trackId","")).strip()
    success_claim=(request.args.get("Status","").upper()=="OK" if provider=="zarinpal" else request.args.get("success","")=="1")
    if not gateway_token or not success_claim:
        return page("پرداخت انجام نشد",'<section class="glass panel">پرداخت لغو شد یا از سوی درگاه موفق اعلام نشد.</section>')
    try:
        with closing(db()) as c:
            ensure_payment_tables(c)
            row=c.execute("SELECT * FROM gateway_payments WHERE provider=? AND gateway_token=?",(provider,gateway_token)).fetchone()
            if not row: abort(404)
            if row["status"]=="paid":
                return page("پرداخت تأیید شد",'<section class="glass panel">این پرداخت قبلاً تأیید شده است.</section>')
            if row["status"]!="pending": abort(409)
            cfg=get_provider_config(c,provider)
            if not cfg or not cfg["enabled"]: abort(503)
            ok,reference=verify_gateway_payment(provider,cfg["secret"],cfg["sandbox"],int(row["amount_rial"]),gateway_token)
            if not ok:
                c.execute("UPDATE gateway_payments SET status='failed',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",(int(row["id"]),))
                c.commit()
                return page("تأیید پرداخت ناموفق",'<section class="glass panel">تأیید بانکی انجام نشد؛ سفارش تحویل داده نشده است.</section>'),400
            c.execute("BEGIN IMMEDIATE")
            cur=c.execute("""UPDATE gateway_payments SET status='paid',reference=?,paid_at=CURRENT_TIMESTAMP,
              updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'""",(str(reference)[:200],int(row["id"])))
            if cur.rowcount!=1: c.rollback(); abort(409)
            order=c.execute("SELECT telegram_id,amount,status FROM orders WHERE id=?",(int(row["order_id"]),)).fetchone()
            if not order or int(order["amount"])!=int(row["amount_toman"]) or order["status"]!="awaiting_receipt":
                c.rollback(); abort(409)
            c.execute("UPDATE orders SET status='review',paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP,error=NULL WHERE id=? AND status='awaiting_receipt'",(int(row["order_id"]),))
            c.execute("""INSERT INTO payment_reconciliations
              (order_id,telegram_id,amount,method,reference,receipt_file_id,status,reconciled_by,reconciled_at,updated_at)
              VALUES(?,?,?,?,?,NULL,'matched','gateway',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
              ON CONFLICT(order_id) DO UPDATE SET telegram_id=excluded.telegram_id,
              amount=excluded.amount,method=excluded.method,reference=excluded.reference,
              receipt_file_id=NULL,status='matched',reconciled_by='gateway',
              reconciled_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP""",
              (int(row["order_id"]),int(order["telegram_id"]),int(order["amount"]),provider,str(reference)[:200]))
            c.commit()
        return page("پرداخت موفق",'<section class="glass panel"><h2>پرداخت با موفقیت تأیید شد</h2><p>سفارش برای بررسی و تحویل سرویس به مدیر ارسال شد. از پرداخت دوباره خودداری کنید.</p></section>')
    except Exception:
        app.logger.exception("gateway callback verification failed for %s",provider)
        return page("خطا در تأیید پرداخت",'<section class="glass panel">نتیجه پرداخت هنوز قابل تأیید نیست. سفارش تحویل داده نشده؛ با پشتیبانی تماس بگیرید.</section>'),503

app.register_blueprint(bp)
