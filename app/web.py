import os, hmac, secrets, sqlite3
from pathlib import Path
from contextlib import closing
from html import escape
from io import BytesIO
from functools import wraps
from flask import Flask, request, session, redirect, url_for, render_template_string, flash, abort, send_file
ROOT=Path(__file__).resolve().parent.parent
def dbpath():
 p=Path(os.getenv("DATABASE_PATH","./data/bot.sqlite3"))
 return p if p.is_absolute() else ROOT/p
def db():
 c=sqlite3.connect(dbpath(),timeout=10); c.row_factory=sqlite3.Row; c.execute("PRAGMA busy_timeout=10000"); return c
app=Flask(__name__); app.secret_key=os.getenv("WEB_SESSION_SECRET") or secrets.token_urlsafe(48)
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Lax",SESSION_COOKIE_SECURE=os.getenv("WEB_COOKIE_SECURE","false")=="true",PERMANENT_SESSION_LIFETIME=__import__("datetime").timedelta(hours=8),MAX_CONTENT_LENGTH=1048576)
USER=os.getenv("WEB_ADMIN_USER","admin"); PASSWORD=os.getenv("WEB_ADMIN_PASSWORD","")
if not PASSWORD: raise RuntimeError("WEB_ADMIN_PASSWORD must be configured in .env")
def token():
 if "_csrf" not in session: session["_csrf"]=secrets.token_urlsafe(32)
 return session["_csrf"]
def check():
 if not hmac.compare_digest(str(request.form.get("_csrf","")),str(session.get("_csrf","!"))): abort(400)
def auth(fn):
 @wraps(fn)
 def inner(*a,**kw):
  if not session.get("ok"): return redirect(url_for("login"))
  return fn(*a,**kw)
 return inner
STYLE="""@import url('https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;500;600;700;800;900&display=swap');*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 12% 0%,#6b4b171c,transparent 36%),radial-gradient(ellipse at 90% 15%,#b58a3018,transparent 32%),#080808;color:#f7f1df;font-family:Vazirmatn,sans-serif;min-height:100vh}a{color:inherit;text-decoration:none}.layout{display:grid;grid-template-columns:235px 1fr;min-height:100vh}.side{padding:24px 16px;background:#090909ed;border-left:1px solid #c9a34b55;box-shadow:-12px 0 40px #0008}.logo{font-size:23px;font-weight:900;letter-spacing:1px;color:#f8e7b0;text-shadow:0 0 18px #c99d3d66;margin:8px 10px 28px}.logo b{color:#d9b45c}.logo-mark{display:inline-grid;place-items:center;width:42px;height:42px;margin-left:10px;border:1px solid #d5ad55;border-radius:13px;color:#f5d98c;box-shadow:0 0 20px #c89b3b33}.login-page{min-height:100vh;display:grid;place-items:center;padding:24px;background:radial-gradient(ellipse at 50% 20%,#9b74251e,transparent 48%),#070707}.login-wrap{width:min(100%,440px);text-align:center}.login-brand{margin-bottom:26px}.login-brand .logo{margin:0 0 10px;font-size:31px}.login-brand p{color:#b9a77d;margin:0;font-size:13px;letter-spacing:2px}.login{padding:34px;text-align:right;border:1px solid #c9a34b99;background:linear-gradient(145deg,#191710f5,#0b0b0bf5);border-radius:24px;box-shadow:0 24px 80px #000b,0 0 34px #c99d3d18,inset 0 1px #fff2}.login h2{color:#f1d58b;text-align:center;margin:0 0 8px;font-size:22px}.login .hint{text-align:center;color:#a99b78;font-size:12px;margin:0 0 25px}.login label{display:block;color:#dfc98e;font-size:13px;margin:13px 0 7px}.login input{display:block;width:100%;margin:0 0 8px;max-width:none;padding:13px 14px;background:#090909;color:#fff4d6;border:1px solid #8e7137;border-radius:12px;outline:none}.login input:focus{border-color:#f0cc70;box-shadow:0 0 0 3px #d5ad5522}.login .btn{width:100%;margin-top:16px;padding:13px;background:linear-gradient(110deg,#8c6724,#e3c16b,#9b742c);border:1px solid #f4d98e;color:#171108;font-weight:900;box-shadow:0 8px 24px #b58a3033}.layout main{padding:30px;max-width:1450px;width:100%;margin:auto}h1{font-size:25px;margin:0 0 6px;color:#f0d58f}.muted{color:#a99b78}.glass{background:linear-gradient(135deg,#1b1913e8,#10100fe8);border:1px solid #b18b414f;border-radius:19px;box-shadow:inset 0 1px #ffffff12,0 12px 36px #0008,0 0 22px #c99d3d0d;backdrop-filter:blur(18px)}.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:15px}.stat{padding:20px;position:relative;overflow:hidden}.stat small{color:#b9a77d}.stat strong{display:block;font-size:27px;margin-top:8px;color:#f2d88f}.panel{padding:20px;margin-top:20px;overflow:auto}table{width:100%;border-collapse:collapse;white-space:nowrap}td,th{text-align:right;padding:12px;border-bottom:1px solid #ffffff15;font-size:13px}th{color:#d8bd79}.pill{border-radius:30px;background:#c9a34b1b;color:#e8c86f;padding:4px 10px}.btn{background:linear-gradient(110deg,#806020,#d6b45e);border:1px solid #f0d58b;color:#171108;border-radius:10px;padding:9px 14px;font:inherit;font-weight:700;cursor:pointer}.field{background:#090909;color:#f8eac2;border:1px solid #806b3c;border-radius:9px;padding:9px;font:inherit;max-width:170px}.flash{padding:12px;border:1px solid #d7b65e66;background:#c9a34b16;border-radius:12px;margin:12px 0}.empty{text-align:center;padding:25px;color:#b9a77d}.form-grid{display:grid;grid-template-columns:repeat(4,minmax(130px,1fr));gap:12px;align-items:end}.form-grid label{display:block;color:#d8bd79;font-size:12px;margin-bottom:6px}.form-grid input,.form-grid select{width:100%;max-width:none}.form-grid .wide{grid-column:span 2}nav a{display:block;padding:12px 14px;margin:7px 0;border:1px solid transparent;border-radius:13px;color:#c1b58f}nav a:hover{border-color:#c9a34b66;background:#c9a34b12;color:#ffe7a4}@media(max-width:850px){.layout{grid-template-columns:1fr}.side{padding:12px}.logo{margin:4px 8px 10px}nav{display:flex;overflow:auto;gap:4px}nav a{white-space:nowrap;margin:0;padding:9px}.layout main{padding:15px}.grid{grid-template-columns:repeat(2,1fr)}.form-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:480px){.login{padding:25px 20px}.form-grid{grid-template-columns:1fr}.form-grid .wide{grid-column:auto}}"""
def page(title,body,nav=True):
 menu='<aside class="side"><div class="logo">AMIN <b>SALES</b> ◈</div><nav><a href="/">◈ داشبورد</a><a href="/orders">▤ سفارش‌ها</a><a href="/customers">♙ مشتریان</a><a href="/accounts">⌁ اشتراک‌ها</a><a href="/plans">▦ پلن‌ها</a><a href="/logout">↪ خروج</a></nav></aside>' if nav and session.get("ok") else ""
 flashes="".join('<div class="flash">'+escape(str(x))+'</div>' for x in __import__("flask").get_flashed_messages())
 return render_template_string('<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title><style>'+STYLE+'</style><body>'+('<div class="layout">'+menu+'<main>' if menu else '<main>')+'<h1>'+title+'</h1><p class="muted">مدیریت یکپارچه فروش ربات تلگرام و وب‌پنل</p>'+flashes+body+'</main>'+('</div>' if menu else '')+'</body></html>',csrf=token())
@app.get("/login")
def login():
 return render_template_string('<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ورود | AMIN SALES</title><style>'+STYLE+'</style><body><div class="login-page"><div class="login-wrap"><header class="login-brand"><div class="logo"><span class="logo-mark">A</span> AMIN <b>SALES</b></div><p>SALES & SUBSCRIPTION MANAGEMENT</p></header><section class="glass login"><h2>ورود به پنل مدیریت</h2><p class="hint">برای ادامه، اطلاعات مدیر را وارد کنید</p><form method="post"><input type="hidden" name="_csrf" value="'+token()+'"><label>نام کاربری</label><input name="username" autocomplete="username" placeholder="نام کاربری مدیر" required><label>رمز عبور</label><input type="password" name="password" autocomplete="current-password" placeholder="رمز عبور" required><button class="btn">ورود امن به پنل</button></form></section></div></div></body></html>')
@app.post("/login")
def login_post():
 check()
 if hmac.compare_digest(request.form.get("username",""),USER) and hmac.compare_digest(request.form.get("password",""),PASSWORD):
  session.clear();session["ok"]=True;session.permanent=True;token();return redirect("/")
 flash("نام کاربری یا رمز عبور اشتباه است.");return redirect("/login")
@app.get("/logout")
def logout(): session.clear();return redirect("/login")
@app.get("/")
@auth
def dashboard():
 with closing(db()) as c:
  users=c.execute("select count(*) from users").fetchone()[0]; accounts=c.execute("select count(*) from accounts where status='active'").fetchone()[0]; revenue=c.execute("select coalesce(sum(amount),0) from orders where status='paid'").fetchone()[0]; pending=c.execute("select count(*) from orders where status='review'").fetchone()[0]; rows=c.execute("select id,username,protocol,amount,status,created_at from orders order by id desc limit 10").fetchall()
 body='<section class="grid">'+''.join(f'<div class="glass stat"><small>{label}</small><strong>{value}</strong></div>' for label,value in [('کل مشتریان',users),('اشتراک فعال',accounts),('درآمد (تومان)',format(revenue,',')),('رسیدهای در انتظار',pending)])+'</section><section class="glass panel"><h3>آخرین سفارش‌ها</h3>'+table(rows,['id','username','protocol','amount','status','created_at'])+'</section>'
 return page("داشبورد فروش",body)
def table(rows,fields):
 if not rows:return '<div class="empty">موردی برای نمایش وجود ندارد.</div>'
 heads={'id':'#','telegram_id':'شناسه تلگرام','username':'نام کاربری','protocol':'پروتکل','amount':'مبلغ','status':'وضعیت','created_at':'تاریخ','volume_gb':'حجم','months':'ماه','inbound_id':'Inbound','expiry_ms':'انقضا','first_seen':'اولین حضور','account_count':'تعداد اشتراک'}
 out='<table><tr>'+''.join('<th>'+heads.get(f,f)+'</th>' for f in fields)+'</tr>'
 for r in rows: out+='<tr>'+''.join('<td>'+escape(str(r[f] if r[f] is not None else '—'))+'</td>' for f in fields)+'</tr>'
 return out+'</table>'
@app.get("/orders")
@auth
def orders():
 with db() as c: rows=c.execute("select * from orders order by id desc limit 300").fetchall()
 html='<section class="glass panel"><table><tr><th>#</th><th>مشتری</th><th>نام کاربری</th><th>پروتکل</th><th>حجم</th><th>مدت</th><th>مبلغ</th><th>وضعیت</th><th>رسید</th><th>عملیات</th></tr>'
 for r in rows:
  rid=int(r["id"]); status=escape(str(r["status"])); receipt=f'<a class="pill" href="/orders/{rid}/receipt">مشاهده رسید</a>' if r["receipt_file_id"] else '—'
  actions='—'
  if r["status"]=="review":
   actions=(f'<form method="post" action="/orders/{rid}/approve" style="display:inline"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">تأیید و ساخت/تمدید</button></form> '
            f'<form method="post" action="/orders/{rid}/reject" style="display:inline"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">رد رسید</button></form>')
  elif r["status"]=="provisioning_unknown":
   actions='<span class="pill" style="color:#ffb36b">نیازمند بررسی دستی پنل؛ تأیید مجدد ممنوع</span>'
  html+=f'<tr><td>{rid}</td><td>{r["telegram_id"]}</td><td>{escape(str(r["username"]))}</td><td>{escape(str(r["protocol"]))}</td><td>{r["volume_gb"]} GB</td><td>{r["months"]}</td><td>{r["amount"]:,}</td><td>{status}</td><td>{receipt}</td><td>{actions}</td></tr>'
 return page("سفارش‌ها و رسیدها",html+'</table></section>')
@app.get("/customers")
@auth
def customers():
 with db() as c: rows=c.execute("select u.telegram_id,u.username,u.first_seen,count(a.id) account_count from users u left join accounts a on a.telegram_id=u.telegram_id group by u.telegram_id order by u.first_seen desc limit 300").fetchall()
 return page("مشتریان",'<section class="glass panel">'+table(rows,['telegram_id','username','account_count','first_seen'])+'</section>')
@app.get("/accounts")
@auth
def accounts():
 with db() as c: rows=c.execute("select * from accounts order by id desc limit 300").fetchall()
 html='<section class="glass panel"><table><tr><th>#</th><th>مشتری</th><th>نام کاربری</th><th>پروتکل</th><th>Inbound</th><th>حجم</th><th>وضعیت</th><th>انقضا</th><th>عملیات</th></tr>'
 for r in rows:
  aid=int(r["id"]); status=escape(str(r["status"])); expiry='بدون انقضا' if not r["expiry_ms"] else __import__("datetime").datetime.fromtimestamp(r["expiry_ms"]/1000).strftime("%Y-%m-%d %H:%M")
  actions='—'
  if status!="deleted":
   toggle="disable" if status=="active" else "enable"
   label="غیرفعال‌سازی" if status=="active" else "فعال‌سازی"
   actions=(f'<form method="post" action="/accounts/{aid}/{toggle}" style="display:inline"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">{label}</button></form> '
            f'<form method="post" action="/accounts/{aid}/delete" style="display:inline" onsubmit="return confirm(\'حذف دائمی از پنل VPN؟\')"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">حذف از VPN</button></form>')
  html+=f'<tr><td>{aid}</td><td>{r["telegram_id"]}</td><td>{escape(str(r["username"]))}</td><td>{escape(str(r["protocol"]))}</td><td>{r["inbound_id"]}</td><td>{r["volume_gb"]} GB</td><td>{status}</td><td>{expiry}</td><td>{actions}</td></tr>'
 return page("اشتراک‌های VPN",html+'</table></section>')
@app.get("/plans")
@auth
def plans():
 with closing(db()) as c: rows=c.execute("select * from plans order by protocol,months,volume_gb").fetchall()
 html='<section class="glass panel"><h3>افزودن پلن جدید</h3><form method="post" action="/plans/add" class="form-grid"><input type="hidden" name="_csrf" value="'+token()+'"><div><label>کد یکتا</label><input class="field" name="code" pattern="[A-Za-z0-9_-]{2,40}" placeholder="vless-30g-1m" required></div><div><label>پروتکل</label><select class="field" name="protocol" required><option value="vless">VLESS</option><option value="l2tp">L2TP</option><option value="openvpn">OpenVPN</option></select></div><div><label>شناسه Inbound</label><input class="field" type="number" name="inbound_id" min="1" required></div><div><label>حجم (GB)</label><input class="field" type="number" name="volume_gb" min="0" max="10000" required></div><div><label>مدت (ماه)</label><input class="field" type="number" name="months" min="1" max="36" value="1" required></div><div><label>قیمت (تومان)</label><input class="field" type="number" name="price" min="0" max="1000000000000" required></div><div><label>انتقال OpenVPN</label><select class="field" name="transport"><option value="udp">UDP</option><option value="tcp">TCP</option></select></div><div><button class="btn">＋ افزودن پلن</button></div></form><p class="muted">شناسه Inbound را از پنل VPN-UI وارد کن. کد پلن باید یکتا باشد.</p></section>'
 html+='<section class="glass panel"><h3>پلن‌های موجود</h3><table><tr><th>کد</th><th>پروتکل</th><th>Inbound</th><th>حجم</th><th>ماه</th><th>قیمت</th><th>وضعیت</th><th>ذخیره</th></tr>'
 for r in rows:
  html+=f'<tr><form method="post" action="/plans/{escape(str(r["code"]), quote=True)}"><input type="hidden" name="_csrf" value="{token()}"><td>{escape(str(r["code"]))}</td><td>{escape(str(r["protocol"]))}</td><td>{r["inbound_id"]}</td><td>{r["volume_gb"]}</td><td>{r["months"]}</td><td><input class="field" type="number" min="0" max="1000000000000" name="price" value="{r["price"]}" required></td><td><select class="field" name="enabled"><option value="1" {"selected" if r["enabled"] else ""}>فعال</option><option value="0" {"selected" if not r["enabled"] else ""}>غیرفعال</option></select></td><td><button class="btn">ذخیره</button></td></form></tr>'
 return page("مدیریت پلن‌های فروش",html+'</table></section>')
@app.post("/plans/add")
@auth
def plan_add():
 check()
 import re
 try:
  code=request.form.get("code","").strip()
  protocol=request.form.get("protocol","")
  inbound_id=int(request.form.get("inbound_id",""))
  volume=int(request.form.get("volume_gb",""))
  months=int(request.form.get("months",""))
  price=int(request.form.get("price",""))
  transport=request.form.get("transport","udp")
  if not re.fullmatch(r"[A-Za-z0-9_-]{2,40}",code): raise ValueError("کد پلن باید ۲ تا ۴۰ نویسه انگلیسی، عدد، خط تیره یا زیرخط باشد.")
  if protocol not in ("vless","l2tp","openvpn"): raise ValueError("پروتکل پشتیبانی نمی‌شود.")
  if inbound_id<1 or not 0<=volume<=10000 or not 1<=months<=36 or not 0<=price<=10**12: raise ValueError("مقادیر پلن خارج از محدوده مجاز است.")
  if transport not in ("tcp","udp"): raise ValueError("نوع انتقال نامعتبر است.")
  if protocol!="openvpn": transport="udp"
  with closing(db()) as c:
   c.execute("INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport) VALUES(?,?,?,?,?,?,1,?)",(code,protocol,inbound_id,volume,months,price,transport))
   c.commit()
  flash("پلن جدید با موفقیت اضافه شد.")
 except sqlite3.IntegrityError:
  flash("این کد پلن قبلاً ثبت شده است.")
 except (ValueError,TypeError):
  flash("اطلاعات پلن نامعتبر است؛ همه فیلدها را بررسی کن.")
 return redirect("/plans")
@app.post("/plans/<code>")
@auth
def plan_update(code):
 check()
 try:
  price=int(request.form["price"]);enabled=int(request.form["enabled"])
  if not 0<=price<=10**12 or enabled not in (0,1):raise ValueError()
  with db() as c:
   cur=c.execute("update plans set price=?,enabled=? where code=?",(price,enabled,code))
   if cur.rowcount!=1:abort(404)
   c.commit()
  flash("پلن ذخیره شد.")
 except (ValueError,KeyError):flash("مقادیر نامعتبر است.")
 return redirect("/plans")
@app.errorhandler(400)
def bad(e):return page("درخواست نامعتبر",'<section class="glass panel">توکن امنیتی نامعتبر است؛ صفحه را تازه‌سازی کنید.</section>'),400

def run_receipt_download(file_id):
 import asyncio
 from aiogram import Bot
 from .config import load_config
 async def fetch():
  cfg=load_config(); bot=Bot(cfg.bot_token)
  try:
   info=await bot.get_file(file_id)
   stream=await bot.download_file(info.file_path)
   stream.seek(0)
   return stream.read()
  finally:
   await bot.session.close()
 return asyncio.run(fetch())

@app.get("/orders/<int:order_id>/receipt")
@auth
def order_receipt(order_id):
 with closing(db()) as c:
  row=c.execute("select receipt_file_id from orders where id=?",(order_id,)).fetchone()
 if not row or not row["receipt_file_id"]: abort(404)
 try:
  data=run_receipt_download(row["receipt_file_id"])
  return send_file(BytesIO(data),mimetype="application/octet-stream",download_name=f"receipt-{order_id}",as_attachment=False)
 except Exception:
  app.logger.exception("receipt download failed for order %s",order_id)
  flash("دریافت رسید از تلگرام ناموفق بود.")
  return redirect("/orders")

@app.post("/orders/<int:order_id>/approve")
@auth
def order_approve(order_id):
 check()
 try:
  from .web_ops import run_approve_order
  flash(run_approve_order(order_id))
 except Exception as exc:
  app.logger.exception("web order approval failed")
  flash(str(exc)[:400])
 return redirect("/orders")

@app.post("/orders/<int:order_id>/reject")
@auth
def order_reject(order_id):
 check()
 try:
  from .web_ops import run_reject_order
  flash(run_reject_order(order_id))
 except Exception as exc:
  app.logger.exception("web order rejection failed")
  flash(str(exc)[:400])
 return redirect("/orders")

@app.post("/accounts/<int:account_id>/<action>")
@auth
def account_action(account_id,action):
 check()
 if action not in ("enable","disable","delete"): abort(404)
 try:
  from .web_ops import run_account_action
  flash(run_account_action(account_id,action))
 except Exception as exc:
  app.logger.exception("web account operation failed")
  flash(str(exc)[:400])
 return redirect("/accounts")
