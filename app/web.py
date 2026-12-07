import os, hmac, secrets, sqlite3
from pathlib import Path
from contextlib import closing
from html import escape\nfrom io import BytesIO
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
STYLE="""@import url('https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;600;700;800&display=swap');*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 10% 5%,#173b58,transparent 35%),radial-gradient(ellipse at 90% 20%,#421944,transparent 32%),#070914;color:#eef4ff;font-family:Vazirmatn,sans-serif;min-height:100vh}a{color:inherit;text-decoration:none}.layout{display:grid;grid-template-columns:235px 1fr;min-height:100vh}.side{padding:24px 16px;background:#070b19dc;border-left:1px solid #54f4ff44;backdrop-filter:blur(20px)}.logo{font-size:22px;font-weight:800;color:#fff;text-shadow:0 0 16px #54f4ff;margin:8px 10px 28px}.logo b{color:#54f4ff}nav a{display:block;padding:12px 14px;margin:7px 0;border:1px solid transparent;border-radius:13px;color:#aab8d4}nav a:hover{border-color:#54f4ff66;background:#54f4ff12;color:white}main{padding:30px;max-width:1450px;width:100%;margin:auto}h1{font-size:25px;margin:0 0 6px}.muted{color:#91a1c0}.glass{background:linear-gradient(135deg,#18233bc9,#10152bd9);border:1px solid #68eaff44;border-radius:19px;box-shadow:inset 0 1px #ffffff18,0 12px 36px #0006,0 0 22px #54f4ff12;backdrop-filter:blur(18px)}.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:15px}.stat{padding:20px;position:relative;overflow:hidden}.stat small{color:#aab8d4}.stat strong{display:block;font-size:27px;margin-top:8px}.panel{padding:20px;margin-top:20px;overflow:auto}table{width:100%;border-collapse:collapse;white-space:nowrap}td,th{text-align:right;padding:12px;border-bottom:1px solid #ffffff15;font-size:13px}th{color:#9eb4d8}.pill{border-radius:30px;background:#54f4ff19;color:#54f4ff;padding:4px 10px}.btn{background:linear-gradient(110deg,#12485a,#482456);border:1px solid #54f4ff77;color:white;border-radius:10px;padding:9px 14px;font:inherit;cursor:pointer}.field{background:#080e20;color:white;border:1px solid #637797;border-radius:9px;padding:9px;font:inherit;max-width:150px}.flash{padding:12px;border:1px solid #57ffc266;background:#57ffc216;border-radius:12px;margin:12px 0}.login{max-width:420px;margin:10vh auto;padding:30px}.login input{display:block;width:100%;margin:8px 0 16px}.empty{text-align:center;padding:25px;color:#9eaccb}@media(max-width:850px){.layout{grid-template-columns:1fr}.side{padding:12px}.logo{margin:4px 8px 10px}nav{display:flex;overflow:auto;gap:4px}nav a{white-space:nowrap;margin:0;padding:9px}main{padding:15px}.grid{grid-template-columns:repeat(2,1fr)}}"""
def page(title,body,nav=True):
 menu='<aside class="side"><div class="logo">AMIN <b>SALES</b> ◈</div><nav><a href="/">◈ داشبورد</a><a href="/orders">▤ سفارش‌ها</a><a href="/customers">♙ مشتریان</a><a href="/accounts">⌁ اشتراک‌ها</a><a href="/plans">▦ پلن‌ها</a><a href="/logout">↪ خروج</a></nav></aside>' if nav and session.get("ok") else ""
 flashes="".join('<div class="flash">'+escape(str(x))+'</div>' for x in __import__("flask").get_flashed_messages())
 return render_template_string('<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title><style>'+STYLE+'</style><body>'+('<div class="layout">'+menu+'<main>' if menu else '<main>')+'<h1>'+title+'</h1><p class="muted">مدیریت یکپارچه فروش ربات تلگرام و وب‌پنل</p>'+flashes+body+'</main>'+('</div>' if menu else '')+'</body></html>',csrf=token())
@app.get("/login")
def login():
 return page("ورود مدیر",'<section class="glass login"><div class="logo">AMIN <b>SALES</b> ◈</div><form method="post"><input type="hidden" name="_csrf" value="'+token()+'"><label>نام کاربری</label><input class="field" name="username" required><label>رمز عبور</label><input class="field" type="password" name="password" required><button class="btn">ورود امن</button></form></section>',False)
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
 with db() as c: rows=c.execute("select * from plans order by protocol,months,volume_gb").fetchall()
 html='<section class="glass panel"><table><tr><th>کد</th><th>پروتکل</th><th>Inbound</th><th>حجم</th><th>ماه</th><th>قیمت</th><th>وضعیت</th><th>ذخیره</th></tr>'
 for r in rows:
  html+=f'<tr><form method="post" action="/plans/{escape(str(r["code"]), quote=True)}"><input type="hidden" name="_csrf" value="{token()}"><td>{escape(str(r["code"]))}</td><td>{escape(str(r["protocol"]))}</td><td>{r["inbound_id"]}</td><td>{r["volume_gb"]}</td><td>{r["months"]}</td><td><input class="field" type="number" min="0" name="price" value="{r["price"]}" required></td><td><select class="field" name="enabled"><option value="1" {"selected" if r["enabled"] else ""}>فعال</option><option value="0" {"selected" if not r["enabled"] else ""}>غیرفعال</option></select></td><td><button class="btn">ذخیره</button></td></form></tr>'
 return page("پلن‌های فروش",html+'</table></section>')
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
