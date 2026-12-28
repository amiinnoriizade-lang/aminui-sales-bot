import os, hmac, secrets, sqlite3, asyncio, json, hashlib, re
from pathlib import Path
from contextlib import closing
from html import escape
from .order_labels import protocol_display_label, volume_display_label
from .plan_catalog import ensure_plan_catalog_schema, manager_plan_catalog_filter
from .catalog_order import move_catalog_item, set_catalog_item_order, ensure_catalog_order_schema
from io import BytesIO
from functools import wraps
from flask import Flask, request, session, redirect, url_for, render_template_string, flash, abort, send_file, jsonify
ROOT=Path(__file__).resolve().parent.parent
def dbpath():
 p=Path(os.getenv("DATABASE_PATH","./data/bot.sqlite3"))
 return p if p.is_absolute() else ROOT/p
def db():
 c=sqlite3.connect(dbpath(),timeout=10); c.row_factory=sqlite3.Row; c.execute("PRAGMA busy_timeout=10000"); return c
app=Flask(__name__); app.secret_key=os.getenv("WEB_SESSION_SECRET") or secrets.token_urlsafe(48)
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Lax",SESSION_COOKIE_SECURE=os.getenv("WEB_COOKIE_SECURE","false")=="true",PERMANENT_SESSION_LIFETIME=__import__("datetime").timedelta(hours=8),MAX_CONTENT_LENGTH=536870912)
USER=os.getenv("WEB_ADMIN_USER","admin"); PASSWORD=os.getenv("WEB_ADMIN_PASSWORD","")
if not PASSWORD: raise RuntimeError("WEB_ADMIN_PASSWORD must be configured in .env")
def token():
 if "_csrf" not in session: session["_csrf"]=secrets.token_urlsafe(32)
 return session["_csrf"]
def check():
 if not hmac.compare_digest(str(request.form.get("_csrf","")),str(session.get("_csrf","!"))): abort(400)

def _ensure_security_tables(conn):
 conn.execute("""CREATE TABLE IF NOT EXISTS web_sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,token_hash TEXT NOT NULL UNIQUE,
  user_type TEXT NOT NULL,user_id TEXT NOT NULL,username TEXT NOT NULL,
  ip_address TEXT NOT NULL DEFAULT '',user_agent TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at TEXT NOT NULL,revoked_at TEXT,revoked_by TEXT NOT NULL DEFAULT '')""")
 conn.execute("""CREATE TABLE IF NOT EXISTS security_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,event_type TEXT NOT NULL,
  user_type TEXT NOT NULL DEFAULT '',user_id TEXT NOT NULL DEFAULT '',
  username TEXT NOT NULL DEFAULT '',ip_address TEXT NOT NULL DEFAULT '',
  user_agent TEXT NOT NULL DEFAULT '',details TEXT NOT NULL DEFAULT '',
  risk_level TEXT NOT NULL DEFAULT 'low',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
 conn.execute("CREATE INDEX IF NOT EXISTS idx_web_sessions_active ON web_sessions(revoked_at,expires_at,last_seen_at)")
 conn.execute("CREATE INDEX IF NOT EXISTS idx_security_events_recent ON security_events(created_at,event_type,risk_level)")


def _security_identity():
 role=str(session.get("role") or "admin")
 if role=="staff":
  return role,str(session.get("staff_id") or ""),str(session.get("staff_username") or "")
 if role=="representative":
  return role,str(session.get("representative_id") or ""),str(session.get("representative_name") or "")
 return "admin","admin",USER


def _record_security_event(event_type,user_type="",user_id="",username="",details="",risk_level="low",ip=None):
 with closing(db()) as conn:
  _ensure_security_tables(conn)
  conn.execute("""INSERT INTO security_events
   (event_type,user_type,user_id,username,ip_address,user_agent,details,risk_level)
   VALUES(?,?,?,?,?,?,?,?)""",
   (event_type,str(user_type)[:32],str(user_id)[:120],str(username)[:120],
    (ip if ip is not None else (request.remote_addr or "unknown"))[:64],
    (request.headers.get("User-Agent","") or "")[:300],str(details)[:500],risk_level))
  conn.commit()


def _register_security_session(legacy=False):
 user_type,user_id,username=_security_identity()
 ip=(request.remote_addr or "unknown")[:64]
 agent=(request.headers.get("User-Agent","") or "")[:300]
 token_value=secrets.token_urlsafe(32)
 token_hash=hashlib.sha256(token_value.encode()).hexdigest()
 with closing(db()) as conn:
  _ensure_security_tables(conn)
  prior=conn.execute("""SELECT COUNT(*) FROM security_events
   WHERE event_type='login_success' AND user_type=? AND user_id=?
     AND ip_address<>? AND created_at>=datetime('now','-30 days')""",
   (user_type,user_id,ip)).fetchone()[0]
  cur=conn.execute("""INSERT INTO web_sessions
   (token_hash,user_type,user_id,username,ip_address,user_agent,expires_at)
   VALUES(?,?,?,?,?,?,datetime('now','+8 hours'))""",
   (token_hash,user_type,user_id,username,ip,agent))
  session["security_session_id"]=int(cur.lastrowid)
  session["security_session_token"]=token_value
  conn.execute("""INSERT INTO security_events
   (event_type,user_type,user_id,username,ip_address,user_agent,details,risk_level)
   VALUES(?,?,?,?,?,?,?,?)""",
   ("session_migrated" if legacy else "login_success",user_type,user_id,username,ip,agent,
    "legacy session registered" if legacy else "successful login","low"))
  if prior and not legacy:
   conn.execute("""INSERT INTO security_events
    (event_type,user_type,user_id,username,ip_address,user_agent,details,risk_level)
    VALUES(?,?,?,?,?,?,?,?)""",
    ("new_ip_login",user_type,user_id,username,ip,agent,
     "successful login from an IP not seen for this account in the last 30 days","high"))
  conn.commit()


def _revoke_current_security_session(reason="logout"):
 sid=session.get("security_session_id")
 if not sid: return
 with closing(db()) as conn:
  _ensure_security_tables(conn)
  conn.execute("""UPDATE web_sessions SET revoked_at=CURRENT_TIMESTAMP,revoked_by=?
   WHERE id=? AND revoked_at IS NULL""",(str(reason)[:120],int(sid)))
  conn.commit()


@app.before_request
def _security_session_guard():
 if not (session.get("ok") or session.get("representative_ok")):
  return None
 sid=session.get("security_session_id")
 token_value=session.get("security_session_token")
 if not sid or not token_value:
  _register_security_session(legacy=True)
  return None
 token_hash=hashlib.sha256(str(token_value).encode()).hexdigest()
 ip=(request.remote_addr or "unknown")[:64]
 agent=(request.headers.get("User-Agent","") or "")[:300]
 with closing(db()) as conn:
  _ensure_security_tables(conn)
  row=conn.execute("SELECT * FROM web_sessions WHERE id=?",(int(sid),)).fetchone()
  expected_type,expected_id,expected_username=_security_identity()
  if (not row or row["revoked_at"] or row["expires_at"]<=__import__("datetime").datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
      or not hmac.compare_digest(str(row["token_hash"]),token_hash)
      or row["user_type"]!=expected_type or row["user_id"]!=expected_id):
   conn.commit()
   session.clear()
   flash("نشست شما پایان یافته یا اعتبار آن تغییر کرده است؛ دوباره وارد شوید.")
   return redirect("/login")
  if row["ip_address"]!=ip:
   conn.execute("""INSERT INTO security_events
    (event_type,user_type,user_id,username,ip_address,user_agent,details,risk_level)
    VALUES(?,?,?,?,?,?,?,?)""",
    ("session_ip_changed",row["user_type"],row["user_id"],row["username"],ip,agent,
     "IP address changed during an active session","medium"))
  conn.execute("""UPDATE web_sessions SET ip_address=?,user_agent=?,
   last_seen_at=CURRENT_TIMESTAMP,expires_at=datetime('now','+8 hours') WHERE id=?""",
   (ip,agent,int(sid)))
  conn.commit()
 return None


STAFF_PERMISSION_PREFIXES = {
 "/": "dashboard.view", "/traffic-topups": "settings.manage", "/orders": "orders.view", "/customers": "customers.view", "/renewals": "settings.manage", "/automation": "settings.manage", "/finance": "finance.view", "/security": "security.view",
 "/accounts": "accounts.view", "/plans": "catalog.manage", "/services": "catalog.manage",
 "/welcome": "settings.manage", "/branding": "settings.manage", "/payments": "finance.manage", "/reports": "reports.view",
 "/promotions": "promotions.manage", "/support": "support.manage",
 "/representatives": "representatives.manage", "/representative-applications": "representatives.manage", "/representative-contract-plans": "representatives.manage", "/backup": "system.backup",
 "/restore": "system.restore", "/activity": "audit.view", "/system": "system.view",
 "/monitoring": "monitoring.view", "/api/host-stats": "monitoring.view", "/api/system-health": "system.view",
 "/api/inbound-health": "monitoring.view"
}
def _staff_permission(path,method='GET'):
 if method == 'POST' and path.startswith('/customers/'):
  return 'customers.manage'
 if method == 'POST' and path.startswith('/finance/'):
  return 'finance.manage'
 if method == 'POST' and path.startswith('/security/'):
  return 'security.manage'
 if method == 'POST' and path.startswith('/orders/'):
  return 'orders.manage'
 if method == 'POST' and path.startswith('/accounts/'):
  return 'accounts.manage'
 for prefix,permission in STAFF_PERMISSION_PREFIXES.items():
  if path == prefix or (prefix != "/" and path.startswith(prefix+"/")):
   return permission
 return "admin.manage"

def auth(fn):
 @wraps(fn)
 def inner(*a,**kw):
  if not session.get("ok"): return redirect(url_for("login"))
  if session.get("role") == "staff":
   try:
    with closing(db()) as c:
     staff=c.execute("SELECT active,permissions_json FROM admin_users WHERE id=?",(session.get("staff_id"),)).fetchone()
    if not staff or not staff["active"]:
     _revoke_current_security_session("staff disabled")
     session.clear()
     return redirect(url_for("login"))
    try: session["permissions"]=json.loads(staff["permissions_json"] or "[]")
    except (TypeError,ValueError): session["permissions"]=[]
   except sqlite3.Error:
    app.logger.exception("staff permission lookup failed")
    abort(503)
   required=_staff_permission(request.path,request.method)
   permissions=set(session.get("permissions",[]))
   if required not in permissions and not (
       (required=="finance.view" and "finance.manage" in permissions) or
       (required=="security.view" and "security.manage" in permissions)
   ):
    abort(403)
  return fn(*a,**kw)
 return inner

from .protocols import SUPPORTED_PROTOCOLS, normalize_protocol
SUPPORTED_PLAN_PROTOCOLS=SUPPORTED_PROTOCOLS

def fetch_live_inbounds():
 """Fetch live Inbounds from the default VPN-UI and every enabled mapped panel."""
 from .config import load_config
 from .multi_vpnui import list_all_inbounds
 return asyncio.run(list_all_inbounds(load_config()))

def live_plan_inbounds():
 """Return every real Inbound from the configured VPN-UI panel, including disabled/unsupported ones."""
 result=[]
 for row in fetch_live_inbounds() or []:
  if not isinstance(row,dict): continue
  try: inbound_id=int(row.get("id"))
  except (TypeError,ValueError): continue
  try: port=int(row.get("port") or 0)
  except (TypeError,ValueError): port=0
  result.append({"id":inbound_id,"protocol":normalize_protocol(row.get("protocol") or "unknown"),
                 "port":port,"remark":str(row.get("remark") or "")[:100],
                 "enable":row.get("enable") in (True,1,"1")})
 return result

def saleable_inbounds(rows):
 """Only currently implemented provisioning protocols may be offered for sale."""
 return [x for x in (rows or []) if x.get("enable") and x.get("protocol") in SUPPORTED_PLAN_PROTOCOLS]
STYLE="""@import url('https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;500;600;700;800;900&display=swap');
:root{color-scheme:dark;--bg:#080b16;--panel:#11182a;--line:#28344e;--cyan:#37e8ef;--blue:#5797ff;--violet:#a879ff;--pink:#ff63b7;--gold:#f2c86c;--green:#4be0a1;--muted:#9eabc4}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;min-height:100vh;color:#f4f7ff;font-family:Vazirmatn,sans-serif;background:radial-gradient(ellipse at 12% 4%,#176a8830,transparent 34%),radial-gradient(ellipse at 88% 12%,#7735a52a,transparent 32%),radial-gradient(ellipse at 60% 100%,#1d4c8030,transparent 40%),var(--bg);background-attachment:fixed}
body:before{content:"";position:fixed;inset:0;pointer-events:none;opacity:.16;background-image:linear-gradient(#8aa7ff0b 1px,transparent 1px),linear-gradient(90deg,#8aa7ff0b 1px,transparent 1px);background-size:38px 38px;mask-image:linear-gradient(to bottom,#000,transparent 85%)}
a{color:inherit;text-decoration:none}.layout{display:grid;grid-template-columns:252px minmax(0,1fr);min-height:100vh;position:relative}
.side{position:sticky;top:0;height:100vh;box-sizing:border-box;overflow-y:auto;overscroll-behavior:contain;scrollbar-width:thin;scrollbar-color:#37e8ef66 transparent;padding:25px 17px;background:linear-gradient(180deg,#0d1425f5,#090e1cf5);border-left:1px solid #3ce5ec3d;box-shadow:-15px 0 55px #0007;backdrop-filter:blur(20px);z-index:5}
.logo{font-size:23px;font-weight:900;letter-spacing:1px;color:#f5f8ff;text-shadow:0 0 22px #36dce866;margin:8px 10px 34px;display:flex;align-items:center;gap:10px}.logo b{background:linear-gradient(90deg,var(--cyan),var(--violet),var(--pink));-webkit-background-clip:text;background-clip:text;color:transparent}
.logo-mark{display:inline-grid;place-items:center;width:44px;height:44px;border:1px solid #42e7eeaa;border-radius:15px;color:#07131d;background:linear-gradient(140deg,var(--cyan),#7f8fff 65%,var(--pink));box-shadow:0 0 25px #37e8ef55;font-weight:900}
nav{display:grid;gap:9px}nav a{display:flex;align-items:center;gap:12px;padding:13px 15px;margin:0;border:1px solid transparent;border-radius:14px;color:#aab8d2;font-size:14px;font-weight:600;transition:.22s ease;background:#ffffff03}
nav a:before{content:"";width:9px;height:9px;border-radius:4px;background:#71809b;box-shadow:0 0 0 4px #71809b18;flex:none}
nav a:nth-child(1):before{background:var(--cyan);box-shadow:0 0 12px #37e8ef}nav a:nth-child(2):before{background:var(--pink);box-shadow:0 0 12px #ff63b7}nav a:nth-child(3):before{background:var(--violet);box-shadow:0 0 12px #a879ff}nav a:nth-child(4):before{background:var(--green);box-shadow:0 0 12px #4be0a1}nav a:nth-child(5):before{background:var(--gold);box-shadow:0 0 12px #f2c86c}nav a:nth-child(6):before{background:#ff718b;box-shadow:0 0 12px #ff718b}
nav a:hover{transform:translateX(-3px);border-color:#48dce855;background:linear-gradient(100deg,#37e8ef16,#a879ff12);color:#fff;box-shadow:0 8px 25px #0005}
.layout main{padding:34px clamp(18px,3vw,48px);max-width:1600px;width:100%;margin:0 auto;position:relative}
.layout main>h1{font-size:clamp(23px,2.4vw,32px);font-weight:900;margin:0 0 5px;color:#f5f8ff;letter-spacing:-.4px;text-shadow:0 0 25px #5797ff25}
.layout main>h1:after{content:"";display:block;width:64px;height:3px;margin-top:12px;border-radius:9px;background:linear-gradient(90deg,var(--cyan),var(--violet),transparent);box-shadow:0 0 14px #37e8ef77}
.layout main>p.muted{margin:10px 0 25px;color:#9eabc4;font-size:13px}
h2,h3{color:#eef4ff;margin-top:0}h3{font-size:17px}
.glass{background:linear-gradient(145deg,#172139eF,#101729f2 60%,#111326f2);border:1px solid #50648670;border-radius:21px;box-shadow:inset 0 1px #ffffff12,0 16px 42px #0006,0 0 26px #5797ff0c;backdrop-filter:blur(18px);position:relative}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:17px}
.stat{padding:23px 22px;min-height:126px;overflow:hidden;isolation:isolate;transition:transform .22s ease,border-color .22s ease,box-shadow .22s ease}
.stat:before{content:"";position:absolute;inset:auto -25px -65px auto;width:145px;height:145px;border-radius:50%;background:var(--accent,var(--cyan));filter:blur(50px);opacity:.2;z-index:-1}
.stat:after{content:"";position:absolute;right:0;top:18px;width:3px;height:48px;border-radius:5px;background:var(--accent,var(--cyan));box-shadow:0 0 15px var(--accent,var(--cyan))}
.stat:nth-child(1){--accent:var(--cyan);border-color:#37e8ef55}.stat:nth-child(2){--accent:var(--green);border-color:#4be0a155}.stat:nth-child(3){--accent:var(--violet);border-color:#a879ff55}.stat:nth-child(4){--accent:var(--pink);border-color:#ff63b755}
.stat:hover{transform:translateY(-5px);box-shadow:0 20px 45px #0008,0 0 24px color-mix(in srgb,var(--accent) 22%,transparent)}
.stat small{color:#aebbd3;font-size:13px;font-weight:600}.stat strong{display:block;font-size:clamp(23px,2vw,30px);margin-top:11px;color:var(--accent,var(--cyan));text-shadow:0 0 20px color-mix(in srgb,var(--accent) 35%,transparent);direction:ltr;text-align:right;font-weight:900}
.panel{padding:23px;margin-top:22px;overflow:auto}.panel h3{display:flex;align-items:center;gap:10px}.panel h3:before{content:"";width:8px;height:8px;border-radius:50%;background:var(--cyan);box-shadow:0 0 12px var(--cyan)}
table{width:100%;border-collapse:separate;border-spacing:0;white-space:nowrap;min-width:650px}
td,th{text-align:right;padding:14px 13px;border-bottom:1px solid #ffffff12;font-size:13px}
th{color:#91e9f2;font-weight:800;background:#1a2942a8;position:sticky;top:0}
th:first-child{border-radius:0 10px 0 0}th:last-child{border-radius:10px 0 0 0}
tbody tr:hover,table tr:hover td{background:#ffffff08}td{color:#dce5f7}tr:last-child td{border-bottom:0}
.pill{display:inline-flex;align-items:center;gap:6px;border-radius:30px;background:#37e8ef16;color:#77f2f2;padding:6px 11px;border:1px solid #37e8ef44;font-size:12px;font-weight:700}
.btn{background:linear-gradient(110deg,#26bfc9,#637dff 55%,#a879ff);border:1px solid #8ceef0;color:#07131e;border-radius:11px;padding:10px 15px;font:inherit;font-size:13px;font-weight:900;cursor:pointer;box-shadow:0 7px 20px #37e8ef24;transition:.2s ease}
.btn:hover{transform:translateY(-2px);filter:brightness(1.12);box-shadow:0 10px 25px #37e8ef35}
button[style*="ff6588"]{background:linear-gradient(110deg,#ff718b,#db4d8c)!important;border-color:#ff9db5!important;color:#250914!important;box-shadow:0 7px 20px #ff568522!important}
.field{background:#0b1222;color:#edf4ff;border:1px solid #425575;border-radius:10px;padding:10px 12px;font:inherit;max-width:190px;outline:none;transition:.2s}
.field:focus{border-color:var(--cyan);box-shadow:0 0 0 3px #37e8ef1c}
input,select{accent-color:#37e8ef}option{background:#101729;color:#fff}
.flash{padding:13px 16px;border:1px solid #4be0a177;background:linear-gradient(100deg,#4be0a11b,#37e8ef0c);color:#b9ffe1;border-radius:13px;margin:13px 0;box-shadow:0 8px 22px #0003}
.empty{text-align:center;padding:35px 20px;color:#aebbd3;border:1px dashed #506486;border-radius:14px;background:#ffffff04}
.form-grid{display:grid;grid-template-columns:repeat(4,minmax(130px,1fr));gap:14px;align-items:end}
.form-grid label{display:block;color:#aebbd3;font-size:12px;font-weight:700;margin-bottom:7px}.form-grid input,.form-grid select{width:100%;max-width:none}.form-grid .wide{grid-column:span 2}
.form-grid textarea{width:100%;max-width:none;min-height:96px;resize:vertical;line-height:1.8}.plan-cards{grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));align-items:stretch}.plan-card{min-width:0;overflow:visible;display:flex;flex-direction:column;gap:12px}.plan-description{white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;line-height:1.9;color:#dce7fa;background:#0b122277;border:1px solid #42557566;border-radius:12px;padding:13px 15px;margin:0;font-size:13px}.plan-card .form-grid{margin-top:auto}
.login-page{min-height:100vh;display:grid;place-items:center;padding:24px;background:radial-gradient(ellipse at 50% 18%,#37e8ef18,transparent 48%),radial-gradient(ellipse at 80% 85%,#a879ff16,transparent 40%),var(--bg)}
.login-wrap{width:min(100%,460px);text-align:center;padding:12px}
.login-brand{padding:24px 24px 18px;border:1px solid #37e8ef66;border-bottom:0;border-radius:25px 25px 0 0;background:linear-gradient(135deg,#142238f5,#11172af5);box-shadow:0 0 35px #37e8ef18,inset 0 1px #ffffff18}
.login-brand .logo{margin:0 0 8px;font-size:31px;justify-content:center;color:#f5f8ff}
.login-brand p{color:#91e9f2;margin:0;font-size:11px;letter-spacing:2px}
.login{padding:28px 34px 34px;text-align:right;border:1px solid #37e8ef66;border-top:1px solid #a879ff55;background:linear-gradient(145deg,#172139f5,#101729f5);border-radius:0 0 25px 25px;box-shadow:0 24px 80px #000b,0 0 34px #37e8ef12,inset 0 1px #ffffff12}
.login h2{color:#eafaff;text-align:center;margin:0 0 8px;font-size:22px}
.login .hint{text-align:center;color:#9eabc4;font-size:12px;margin:0 0 25px}
.login label{display:block;color:#b9dbe8;font-size:13px;margin:13px 0 7px}
.login input{display:block;width:100%;margin:0 0 8px;max-width:none;padding:13px 14px;background:#0b1222;color:#edfaff;border:1px solid #425575;border-radius:12px;outline:none}
.login input:focus{border-color:var(--cyan);box-shadow:0 0 0 3px #37e8ef22}
.login .btn{width:100%;margin-top:16px;padding:13px;background:linear-gradient(110deg,#26bfc9,#637dff 55%,#a879ff);border:1px solid #8ceef0;color:#07131e;font-weight:900;box-shadow:0 8px 24px #37e8ef33}
@media(max-width:1050px){.layout{grid-template-columns:215px minmax(0,1fr)}.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.form-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:760px){.layout{grid-template-columns:1fr}.side{position:relative;height:auto;padding:12px 14px;border-left:0;border-bottom:1px solid #37e8ef44}.logo{margin:4px 8px 13px;font-size:20px}nav{display:flex;overflow-x:auto;gap:7px;padding-bottom:3px}nav a{white-space:nowrap;margin:0;padding:10px 12px;font-size:12px;flex:none}.layout main{padding:22px 14px}.panel{padding:16px;margin-top:16px}.stat{padding:18px;min-height:112px}}
@media(max-width:480px){.grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.stat{padding:15px 13px}.stat small{font-size:11px}.stat strong{font-size:22px}.form-grid{grid-template-columns:1fr}.form-grid .wide{grid-column:auto}.login{padding:25px 20px}.login-brand .logo{font-size:27px}}

/* Live host monitor */
.host-monitor{margin:24px 0 8px;padding:24px;overflow:hidden;border-color:#37e8ef55;background:radial-gradient(ellipse at 92% 0%,#a879ff20,transparent 36%),radial-gradient(ellipse at 0% 100%,#37e8ef13,transparent 40%),linear-gradient(145deg,#131e35f5,#0d1426f7)}
.host-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:18px}
.host-title{display:flex;align-items:center;gap:12px}.host-orb{width:42px;height:42px;display:grid;place-items:center;border-radius:14px;color:#07131d;background:linear-gradient(135deg,var(--cyan),var(--violet),var(--pink));box-shadow:0 0 25px #37e8ef66;font-size:21px;animation:host-float 4s ease-in-out infinite}
.host-title h3{margin:0}.host-title p{margin:3px 0 0;color:var(--muted);font-size:11px}
.host-live{display:inline-flex;align-items:center;gap:8px;color:#8effc8;border:1px solid #4be0a155;background:#4be0a112;border-radius:30px;padding:7px 12px;font-size:11px}
.host-live i{width:7px;height:7px;border-radius:50%;background:var(--green);box-shadow:0 0 12px var(--green);animation:host-pulse 1.7s infinite}
.host-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px}
.host-card{position:relative;min-width:0;padding:17px;border-radius:17px;border:1px solid #50648670;background:linear-gradient(145deg,#1b2944c9,#0d1528d9);overflow:hidden;transition:.25s}
.host-card:hover{transform:translateY(-4px);border-color:#54e8ef99;box-shadow:0 12px 30px #0006,0 0 22px #37e8ef18}
.host-card:after{content:"";position:absolute;width:100px;height:100px;border-radius:50%;right:-42px;bottom:-55px;background:var(--glow);filter:blur(35px);opacity:.28;pointer-events:none}
.host-card-top{display:flex;align-items:center;justify-content:space-between;color:#aebbd3;font-size:12px;font-weight:700}
.host-icon{font-size:19px;filter:drop-shadow(0 0 8px var(--glow))}
.host-value{font-size:25px;font-weight:900;direction:ltr;text-align:right;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin:12px 0 3px;color:var(--glow);text-shadow:0 0 18px color-mix(in srgb,var(--glow) 35%,transparent)}
.host-sub{font-size:10px;color:#92a2bf;direction:rtl}
.host-meter{height:6px;border-radius:10px;background:#ffffff12;margin-top:14px;overflow:hidden}
.host-meter span{display:block;width:0;height:100%;border-radius:10px;background:linear-gradient(90deg,var(--glow),#fff);box-shadow:0 0 12px var(--glow);transition:width .8s cubic-bezier(.2,.8,.2,1)}
.host-ring{width:48px;height:48px;display:grid;place-items:center;border-radius:50%;background:conic-gradient(var(--glow) var(--pct,0%),#ffffff12 0);box-shadow:0 0 17px color-mix(in srgb,var(--glow) 22%,transparent);position:relative}
.host-ring:before{content:"";position:absolute;inset:5px;border-radius:50%;background:#121c31}
.host-ring b{position:relative;font-size:10px;color:#f5f8ff;direction:ltr}
.host-meta{display:grid;grid-template-columns:1.4fr 1fr 1fr;gap:12px;margin-top:13px}
.host-meta-item{padding:13px 15px;border-radius:14px;border:1px solid #50648655;background:#ffffff05;min-width:0}
.host-meta-item small{display:block;color:#8fa1bf;font-size:10px;margin-bottom:5px}
.host-meta-item strong{display:block;color:#e7f4ff;font-size:13px;direction:ltr;text-align:right;overflow-wrap:anywhere}
.host-foot{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:13px;color:#7789a8;font-size:10px}
.host-scan{height:2px;position:absolute;left:0;right:0;top:0;background:linear-gradient(90deg,transparent,var(--cyan),var(--pink),transparent);opacity:.65;animation:host-scan 5s linear infinite}
.host-error{color:#ffb1c6;font-size:12px}
@keyframes host-pulse{50%{opacity:.35;box-shadow:0 0 3px var(--green)}}
@keyframes host-float{50%{transform:translateY(-4px) rotate(4deg)}}
@keyframes host-scan{0%{transform:translateX(100%)}100%{transform:translateX(-100%)}}
@media(max-width:1050px){.host-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:560px){.host-monitor{padding:16px}.host-grid{gap:9px}.host-card{padding:13px}.host-value{font-size:21px}.host-meta{grid-template-columns:1fr 1fr}.host-meta-item:first-child{grid-column:span 2}}
@media(prefers-reduced-motion:reduce){.host-orb,.host-live i,.host-scan{animation:none!important}.host-card,.host-meter span{transition:none!important}}

@media(prefers-reduced-motion:reduce){*,*:before,*:after{scroll-behavior:auto!important;transition:none!important;animation:none!important}}
/* Mobile navigation and viewport overflow correction */
@media(max-width:760px){
  html,body{width:100%;max-width:100%;overflow-x:hidden}
  .layout{width:100%;min-width:0;grid-template-columns:minmax(0,1fr)}
  .side{width:100%;min-width:0;position:relative;overflow:visible}
  nav{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;width:100%;overflow:visible;padding:0}
  nav a{min-width:0;white-space:normal;overflow-wrap:anywhere;justify-content:flex-start;padding:11px 10px;margin:0;font-size:12px}
  .layout main{width:100%;min-width:0;max-width:100%;overflow-x:hidden}
  .glass,.panel,.form-grid,.grid{min-width:0;max-width:100%}
  .panel{overflow-x:auto}
}
@media(max-width:380px){
  nav{grid-template-columns:minmax(0,1fr)}
  nav a{font-size:13px;padding:12px}
}

/* Complete mobile usability: manager and representative share this layout. */
@media(max-width:760px){
  html,body{width:100%;max-width:100%;overflow-x:clip}
  body{min-width:0}
  .layout{display:flex;flex-direction:column;width:100%;min-width:0;max-width:100%}
  .side{position:relative;inset:auto;width:100%;height:auto;min-width:0;max-height:none;overflow:visible;padding:12px 14px;border-left:0;border-bottom:1px solid #37e8ef44}
  .logo{margin:4px 8px 12px;font-size:20px;gap:8px;min-width:0;overflow-wrap:anywhere}
  .logo img{flex:none}
  nav{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px;width:100%;min-width:0;overflow:visible;padding:0}
  nav a{display:flex;align-items:center;min-width:0;min-height:44px;margin:0;padding:9px 10px;white-space:normal;overflow-wrap:anywhere;word-break:normal;line-height:1.55;font-size:12px;gap:8px}
  nav a:before{width:7px;height:7px;flex:0 0 7px}
  nav a:hover{transform:none}
  .layout main{display:block;width:100%;min-width:0;max-width:100%;margin:0;padding:22px 14px 32px;overflow-x:clip}
  .layout main>*{min-width:0;max-width:100%}
  .glass,.panel,.grid,.form-grid,.host-monitor,.host-grid,.host-card{min-width:0;max-width:100%}
  .panel{padding:15px;margin-top:16px;overflow-x:auto;overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}
  .panel>table{width:max-content;min-width:650px;max-width:none}
  .grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
  .stat{min-width:0;padding:15px 12px;min-height:104px}
  .stat small{font-size:11px;line-height:1.5;overflow-wrap:anywhere}
  .stat strong{font-size:clamp(18px,5vw,24px);overflow-wrap:anywhere}
  .form-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
  .form-grid>*{min-width:0;max-width:100%}
  .form-grid .wide{grid-column:1/-1}
  .form-grid input,.form-grid select,.form-grid textarea,.field,.login input{width:100%;min-width:0;max-width:100%;font-size:16px}
  input,select,textarea,button{max-width:100%}
  textarea{overflow-wrap:anywhere}
  form{min-width:0;max-width:100%}
  form[style*="display:flex"]{flex-wrap:wrap;align-items:stretch}
  form[style*="display:flex"] .field{flex:1 1 150px}
  form[style*="display:flex"] .btn{flex:0 0 auto}
  .btn,button,.pill{min-height:40px;max-width:100%;white-space:normal;line-height:1.5}
  td,th{padding:11px 9px;font-size:12px}
  .host-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .host-meta{grid-template-columns:repeat(2,minmax(0,1fr))}
  .host-meta-item{min-width:0;padding:10px}
  .login-page{min-height:100svh;padding:16px 10px}
  .login-wrap{width:100%;max-width:460px;padding:6px}
  .login-brand{padding:20px 14px 16px}
  .login{padding:22px 18px 24px}
  .theme-toggle{top:9px;left:9px;max-width:calc(100vw - 18px)}
  pre,code,.plan-description{max-width:100%;overflow-wrap:anywhere;white-space:pre-wrap}
}
@media(max-width:480px){
  .layout main{padding:18px 10px 26px}
  .side{padding:10px}
  nav{gap:6px}
  nav a{padding:8px 8px;font-size:11px;min-height:44px}
  .grid,.host-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
  .form-grid{grid-template-columns:minmax(0,1fr)}
  .form-grid .wide{grid-column:auto}
  .panel{padding:12px;border-radius:15px}
  .host-monitor{padding:13px}
  .host-meta{grid-template-columns:1fr 1fr}
  .login-brand .logo{font-size:24px}
  .login{padding:20px 15px}
}
@media(max-width:340px){
  nav{grid-template-columns:minmax(0,1fr)}
  nav a{font-size:12px}
  .grid,.host-grid{grid-template-columns:minmax(0,1fr)}
  .stat{min-height:88px}
}
@media(hover:none){
  nav a:hover,.btn:hover{transform:none}
}
""" 
def _brand_settings():
 with closing(db()) as c:
  c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
  rows=c.execute("SELECT key,value FROM settings WHERE key LIKE 'brand_%'").fetchall()
  values={r["key"]:r["value"] for r in rows}
 name=values.get("brand_name","AMIN SALES")
 tagline=values.get("brand_tagline","مدیریت یکپارچه فروش ربات تلگرام و وب‌پنل")
 primary=values.get("brand_primary","#37E8EF")
 secondary=values.get("brand_secondary","#A879FF")
 if not re.fullmatch(r"#[0-9A-Fa-f]{6}",primary): primary="#37E8EF"
 if not re.fullmatch(r"#[0-9A-Fa-f]{6}",secondary): secondary="#A879FF"
 logo=values.get("brand_logo_data","")
 mime=values.get("brand_logo_mime","image/png")
 if mime not in ("image/png","image/jpeg","image/webp") or not re.fullmatch(r"[A-Za-z0-9+/=]*",logo): logo=""
 return {"name":name[:40],"tagline":tagline[:120],"primary":primary,"secondary":secondary,"logo":logo,"mime":mime}


def _installed_version():
 try:
  value=(ROOT/"VERSION").read_text(encoding="utf-8").strip()
  return value if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?",value) else "نامشخص"
 except (OSError,UnicodeError):
  return "نامشخص"


def page(title,body,nav=True):
 brand=_brand_settings()
 brand_name=escape(brand["name"])
 logo=(f'<img src="data:{brand["mime"]};base64,{brand["logo"]}" alt="logo" style="width:42px;height:42px;object-fit:contain;background:#fff;border-radius:12px;padding:4px">' if brand["logo"] else '<span class="logo-mark">◈</span>')
 menu=(nav if isinstance(nav,str) else (f'<aside class="side"><div class="logo">{logo}<span>{brand_name}</span></div><nav>'
 '<a href="/">◈ داشبورد</a><a href="/orders">▤ سفارش‌ها</a><a href="/customers">♙ مشتریان</a><a href="/traffic-topups">➕ قیمت افزایش حجم</a>'
 '<a href="/renewals">⏰ تمدید هوشمند</a><a href="/automation">⚙ اتوماسیون فروش</a>'
 '<a href="/finance">💰 حسابداری</a><a href="/security">🛡 امنیت و نشست‌ها</a>'
 '<a href="/accounts">⌁ اشتراک‌ها</a><a href="/plans">▦ پلن‌ها</a>'
 '<a href="/services">▤ سرویس‌های حجمی</a><a href="/monitoring">🩺 پایش Inboundها</a>'
 '<a href="/welcome">💬 پیام خوش‌آمد</a><a href="/branding">🎨 شخصی‌سازی برند</a>'
 '<a href="/payments">💳 روش‌های پرداخت</a><a href="/reports">📊 گزارش فروش</a>'
 '<a href="/promotions">🏷 تخفیف‌ها و کمپین‌ها</a><a href="/support">🎧 پشتیبانی</a>'
 '<a href="/vpnui-panels">🌐 مدیریت چند پنل VPN-UI</a>'
 '<a href="/representatives">♙ مدیریت نمایندگان</a><a href="/representative-applications">📨 درخواست‌های نمایندگی</a><a href="/representative-contract-plans">📑 پلن‌های قرارداد نمایندگی</a><a href="/admins">🛡 مدیران پنل</a>'
 '<a href="/api-keys">🔑 API</a><a href="/backup">💾 دریافت بکاپ کامل</a>'
 '<a href="/restore">♻️ بازیابی بکاپ</a><a href="/logout">↪ خروج</a></nav></aside>')) if nav and (session.get("ok") or session.get("representative_ok")) else ""
 style=STYLE.replace("--cyan:#37e8ef",f"--cyan:{brand['primary']}").replace("--violet:#a879ff",f"--violet:{brand['secondary']}")
 style += ".app-version{margin:28px 0 0;padding:12px 15px;border:1px solid #37e8ef35;border-radius:12px;background:linear-gradient(110deg,#37e8ef0d,#a879ff0d);color:var(--muted);font-size:12px;text-align:center;direction:rtl}.app-version strong{color:var(--cyan);font-weight:800;letter-spacing:.3px}:root[data-theme=\"light\"] .app-version{background:linear-gradient(110deg,#e8fbfc,#f1edff);border-color:#b9dfe6}"

 style += "/* Persistent light theme; dark remains the default. */\n:root[data-theme=\"light\"]{color-scheme:light;--bg:#f2f6fc;--panel:#fff;--line:#d8e1ef;--muted:#58677f}\n:root[data-theme=\"light\"] body{color:#17243a;background:radial-gradient(ellipse at 12% 4%,#bdeef333,transparent 34%),radial-gradient(ellipse at 88% 12%,#d9c8ff55,transparent 32%),#f2f6fc}\n:root[data-theme=\"light\"] body:before{opacity:.08}\n:root[data-theme=\"light\"] .side{background:linear-gradient(180deg,#fffffffa,#edf3fbfa);border-left-color:#9bb8d7;box-shadow:-12px 0 35px #243b5a18}\n:root[data-theme=\"light\"] .logo,:root[data-theme=\"light\"] .layout main>h1{color:#17243a;text-shadow:none}\n:root[data-theme=\"light\"] nav a{color:#40516b;background:#ffffff80}\n:root[data-theme=\"light\"] nav a:hover{color:#14243b;background:linear-gradient(100deg,#d9f7f8,#eee6ff);border-color:#9abbd4}\n:root[data-theme=\"light\"] .glass{background:linear-gradient(145deg,#fff,#f7faff);border-color:#d6e0ee;box-shadow:inset 0 1px #fff,0 12px 30px #29436512}\n:root[data-theme=\"light\"] .stat small,:root[data-theme=\"light\"] .form-grid label{color:#53647d}\n:root[data-theme=\"light\"] .stat strong{ text-shadow:none}\n:root[data-theme=\"light\"] h2,:root[data-theme=\"light\"] h3{color:#20314a}\n:root[data-theme=\"light\"] td{color:#30415b;border-bottom-color:#e3eaf3}\n:root[data-theme=\"light\"] th{color:#24536a;background:#e8f2fa}\n:root[data-theme=\"light\"] tbody tr:hover,:root[data-theme=\"light\"] table tr:hover td{background:#eaf3fb}\n:root[data-theme=\"light\"] .pill{background:#e4f7f7;color:#08717a;border-color:#a9e3e5}\n:root[data-theme=\"light\"] .field,:root[data-theme=\"light\"] .login input{background:#fff;color:#1b2b43;border-color:#c5d2e3}\n:root[data-theme=\"light\"] option{background:#fff;color:#1b2b43}\n:root[data-theme=\"light\"] .flash{background:#e8f8ef;color:#17633e;border-color:#a6dfbf;box-shadow:none}\n:root[data-theme=\"light\"] .empty{color:#596a82;border-color:#c4d2e3;background:#f8fbff}\n:root[data-theme=\"light\"] .login-brand{background:linear-gradient(135deg,#fff,#edf5fc)}\n:root[data-theme=\"light\"] .login-brand .logo,:root[data-theme=\"light\"] .login h2{color:#1c2d45}\n:root[data-theme=\"light\"] .login{background:linear-gradient(145deg,#fff,#f3f7fc);border-color:#c6d9e8;box-shadow:0 24px 70px #29436520}\n:root[data-theme=\"light\"] .login label{color:#435873}\n:root[data-theme=\"light\"] .login .hint,:root[data-theme=\"light\"] .login-brand p{color:#536d86}\n:root[data-theme=\"light\"] .host-monitor{background:linear-gradient(145deg,#fff,#eef5fc);border-color:#d2dfed}\n:root[data-theme=\"light\"] .host-title p,:root[data-theme=\"light\"] .host-meta-item small{color:#596b83}\n:root[data-theme=\"light\"] .host-card{background:#f8fbff;border-color:#d8e3ef}\n:root[data-theme=\"light\"] .host-card-top,:root[data-theme=\"light\"] .host-meta-item strong{color:#263a55}\n.theme-toggle{position:fixed;left:18px;top:16px;z-index:20;border:1px solid #6f91b5;border-radius:999px;padding:9px 14px;background:#17243a;color:#fff;font:700 12px Vazirmatn,sans-serif;cursor:pointer;box-shadow:0 5px 18px #0002}\n:root[data-theme=\"light\"] .theme-toggle{background:#fff;color:#203650;border-color:#b8c9dc}\n@media(max-width:700px){.theme-toggle{top:10px;left:10px;padding:8px 11px}.layout main{padding-top:62px}}"
 theme_script = """<script>(function(){try{var t=localStorage.getItem('amin-sales-theme');if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t)}catch(e){}})();</script>"""
 theme_button = '<button type="button" class="theme-toggle" id="theme-toggle" aria-label="تغییر پوسته">☀️ تم روشن</button>'
 theme_bind = """<script>(function(){var b=document.getElementById('theme-toggle');if(!b)return;function paint(){var light=document.documentElement.getAttribute('data-theme')==='light';b.textContent=light?'🌙 تم تیره':'☀️ تم روشن';b.setAttribute('aria-pressed',light?'true':'false')}paint();b.addEventListener('click',function(){var next=document.documentElement.getAttribute('data-theme')==='light'?'dark':'light';document.documentElement.setAttribute('data-theme',next);try{localStorage.setItem('amin-sales-theme',next)}catch(e){}paint()})})();</script>"""
 flashes="".join('<div class="flash">'+escape(str(x))+'</div>' for x in __import__("flask").get_flashed_messages())
 return render_template_string('<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+brand_name+' | '+title+'</title><style>'+style+'</style>'+theme_script+'<body>'+theme_button+theme_bind+('<div class="layout">'+menu+'<main>' if menu else '<main>')+'<h1>'+title+'</h1><p class="muted">'+escape(brand["tagline"])+'</p>'+flashes+body+('<div class="app-version">نسخه نصب‌شده پنل: <strong>v'+escape(_installed_version())+'</strong></div>' if (session.get("ok") or session.get("representative_ok")) else '')+'</main>'+('</div>' if menu else '')+'</body></html>',csrf=token())
def _login_fingerprint(username):
 import hashlib
 return hashlib.sha256(str(username or "").strip().casefold().encode("utf-8")).hexdigest()

def _login_attempts_remaining(ip,username):
 with closing(db()) as c:
  c.execute("CREATE TABLE IF NOT EXISTS web_login_attempts(id INTEGER PRIMARY KEY AUTOINCREMENT,ip_address TEXT NOT NULL,username_hash TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
  c.execute("DELETE FROM web_login_attempts WHERE created_at<datetime('now','-7 days')")
  row=c.execute("SELECT COUNT(*) n FROM web_login_attempts WHERE ip_address=? AND username_hash=? AND created_at>=datetime('now','-15 minutes')",(ip, _login_fingerprint(username))).fetchone()
  return max(0,8-int(row["n"]))

def _record_login_failure(ip,username):
 with closing(db()) as c:
  c.execute("CREATE TABLE IF NOT EXISTS web_login_attempts(id INTEGER PRIMARY KEY AUTOINCREMENT,ip_address TEXT NOT NULL,username_hash TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
  c.execute("INSERT INTO web_login_attempts(ip_address,username_hash) VALUES(?,?)",(ip,_login_fingerprint(username)))
  count=c.execute("""SELECT COUNT(*) FROM web_login_attempts
   WHERE ip_address=? AND username_hash=? AND created_at>=datetime('now','-15 minutes')""",
   (ip,_login_fingerprint(username))).fetchone()[0]
  c.commit()
 _record_security_event("login_failure","unknown",_login_fingerprint(username),str(username)[:120],
  "invalid username/password", "high" if count>=5 else "medium",ip=ip)
 if count and count%5==0:
  _record_security_event("login_lockout","unknown",_login_fingerprint(username),str(username)[:120],
   f"{count} failed attempts in 15 minutes","high",ip=ip)

def _clear_login_failures(ip,username):
 with closing(db()) as c:
  c.execute("CREATE TABLE IF NOT EXISTS web_login_attempts(id INTEGER PRIMARY KEY AUTOINCREMENT,ip_address TEXT NOT NULL,username_hash TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
  c.execute("DELETE FROM web_login_attempts WHERE ip_address=? AND username_hash=?",(ip,_login_fingerprint(username)))
  c.commit()


@app.get("/login")
def login():
 flashes="".join('<div class="flash">'+escape(str(x))+'</div>' for x in __import__("flask").get_flashed_messages())
 theme_css = ':root[data-theme="light"] body{background:#f2f6fc;color:#17243a}:root[data-theme="light"] .login-brand{background:linear-gradient(135deg,#fff,#edf5fc);border-color:#c6d9e8;box-shadow:0 0 25px #426b8c18}:root[data-theme="light"] .login-brand .logo,:root[data-theme="light"] .login h2{color:#1c2d45}:root[data-theme="light"] .login-brand p,:root[data-theme="light"] .login .hint,:root[data-theme="light"] .login label{color:#536d86}:root[data-theme="light"] .login{background:linear-gradient(145deg,#fff,#f3f7fc);border-color:#c6d9e8;box-shadow:0 24px 70px #29436520}:root[data-theme="light"] .login input{background:#fff;color:#1b2b43;border-color:#c5d2e3}.theme-toggle{position:fixed;left:18px;top:16px;z-index:20;border:1px solid #6f91b5;border-radius:999px;padding:9px 14px;background:#17243a;color:#fff;font:700 12px Vazirmatn,sans-serif;cursor:pointer}:root[data-theme="light"] .theme-toggle{background:#fff;color:#203650;border-color:#b8c9dc}'
 theme_script = """<script>(function(){try{var t=localStorage.getItem('amin-sales-theme');if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t)}catch(e){}})();</script>"""
 theme_button = '<button type="button" class="theme-toggle" id="theme-toggle" aria-label="تغییر پوسته">☀️ تم روشن</button>'
 theme_bind = """<script>(function(){var b=document.getElementById('theme-toggle');if(!b)return;function paint(){var light=document.documentElement.getAttribute('data-theme')==='light';b.textContent=light?'🌙 تم تیره':'☀️ تم روشن';b.setAttribute('aria-pressed',light?'true':'false')}paint();b.addEventListener('click',function(){var next=document.documentElement.getAttribute('data-theme')==='light'?'dark':'light';document.documentElement.setAttribute('data-theme',next);try{localStorage.setItem('amin-sales-theme',next)}catch(e){}paint()})})();</script>"""
 brand=_brand_settings()
 brand_name=escape(brand["name"])
 brand_logo=(f'<img src="data:{brand["mime"]};base64,{brand["logo"]}" alt="logo" style="width:38px;height:38px;object-fit:contain;background:#fff;border-radius:10px;padding:3px">' if brand["logo"] else '<span class="logo-mark">◈</span>')
 return render_template_string('<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ورود | '+brand_name+'</title><style>'+STYLE+theme_css+'</style>'+theme_script+'<body>'+theme_button+theme_bind+'<div class="login-page"><div class="login-wrap"><header class="login-brand"><div class="logo">'+brand_logo+' '+brand_name+'</div><p>SALES & SUBSCRIPTION MANAGEMENT</p></header><section class="glass login"><h2>ورود به پنل مدیریت</h2><p class="hint">برای ادامه، اطلاعات مدیر را وارد کنید</p>'+flashes+'<form method="post"><input type="hidden" name="_csrf" value="'+token()+'"><label>نام کاربری</label><input name="username" autocomplete="username" placeholder="نام کاربری مدیر" required><label>رمز عبور</label><input type="password" name="password" autocomplete="current-password" placeholder="رمز عبور" required><button class="btn">ورود امن به پنل</button></form></section></div></div></body></html>')
@app.post("/login")
def login_post():
 check()
 username=request.form.get("username","")
 ip=(request.remote_addr or "unknown")[:64]
 if _login_attempts_remaining(ip,username)<=0:
  _record_security_event("login_lockout","unknown",_login_fingerprint(username),str(username)[:120],
   "login attempted while rate-limited","high",ip=ip)
  flash("به‌دلیل چند تلاش ناموفق، ورود این نام کاربری از این IP برای ۱۵ دقیقه محدود شده است.")
  return redirect("/login")
 if hmac.compare_digest(username,USER) and hmac.compare_digest(request.form.get("password",""),PASSWORD):
  _clear_login_failures(ip,username)
  session.clear();session["ok"]=True;session["role"]="admin";session.permanent=True;token();_register_security_session();return redirect("/")
 try:
  from werkzeug.security import check_password_hash
  with closing(db()) as c:
   c.execute("CREATE TABLE IF NOT EXISTS admin_users(id INTEGER PRIMARY KEY AUTOINCREMENT,username TEXT NOT NULL UNIQUE COLLATE NOCASE,password_hash TEXT NOT NULL,permissions_json TEXT NOT NULL DEFAULT '[]',active INTEGER NOT NULL DEFAULT 1,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
   staff=c.execute("SELECT * FROM admin_users WHERE username=? COLLATE NOCASE AND active=1",(request.form.get("username","").strip(),)).fetchone()
  if staff and check_password_hash(staff["password_hash"],request.form.get("password","")):
   session.clear();session["ok"]=True;session["role"]="staff"
   session["staff_id"]=int(staff["id"]);session["staff_username"]=staff["username"]
   try: session["permissions"]=json.loads(staff["permissions_json"] or "[]")
   except (TypeError,ValueError): session["permissions"]=[]
   _clear_login_failures(ip,username)
   session.permanent=True;token();_register_security_session();target=next((path for path,perm in (("/","dashboard.view"),("/orders","orders.view"),("/customers","customers.view"),("/accounts","accounts.view"),("/reports","reports.view"),("/support","support.manage"),("/finance","finance.view"),("/finance","finance.manage"),("/security","security.view"),("/security","security.manage"),("/monitoring","monitoring.view")) if perm in session["permissions"]),"/");return redirect(target)
  from .resellers import ensure_schema, authenticate_representative
  with closing(db()) as c:
   ensure_schema(c)
   rep=authenticate_representative(c,request.form.get("username",""),request.form.get("password",""))
   if rep:
    session.clear();session["representative_ok"]=True;session["role"]="representative"
    session["representative_id"]=int(rep["id"]);session["representative_name"]=rep["display_name"]
    _clear_login_failures(ip,username)
    session.permanent=True;token();_register_security_session();return redirect("/rep")
 except sqlite3.Error:
  app.logger.exception("representative login lookup failed")
 _record_login_failure(ip,username)
 flash("نام کاربری یا رمز عبور اشتباه است.");return redirect("/login")
@app.get("/logout")
def logout():
 _revoke_current_security_session("logout")
 if session.get("ok") or session.get("representative_ok"):
  _record_security_event("logout",*_security_identity(),details="user logged out")
 session.clear()
 return redirect("/login")
@app.get("/")
@auth
def dashboard():
 with closing(db()) as c:
  users=c.execute("select count(*) from users").fetchone()[0]; accounts=c.execute("select count(*) from accounts where status='active'").fetchone()[0]; revenue=c.execute("select coalesce(sum(amount),0) from orders where status='paid'").fetchone()[0]; pending=c.execute("select count(*) from orders where status='review'").fetchone()[0]; rows=c.execute("select id,username,protocol,amount,status,created_at from orders order by id desc limit 10").fetchall()
 body='<section class="grid">'+''.join(f'<div class="glass stat"><small>{label}</small><strong>{value}</strong></div>' for label,value in [('کل مشتریان',users),('اشتراک فعال',accounts),('درآمد (تومان)',format(revenue,',')),('رسیدهای در انتظار',pending)])+'</section>'
 body+='<section class="glass host-monitor" id="host-monitor"><div class="host-scan"></div><div class="host-head"><div class="host-title"><span class="host-orb">⌁</span><div><h3>مرکز فرماندهی سرور</h3><p>پایش زنده منابع سخت‌افزاری میزبان</p></div></div><span class="host-live"><i></i> سیستم آنلاین</span></div>'
 body+='<div class="host-grid">'
 for key,label,icon,color,sub in [("cpu","پردازنده CPU","◉","#37e8ef","درصد استفاده لحظه‌ای"),("ram","حافظه RAM","▤","#a879ff","حافظه در حال استفاده"),("disk","فضای ذخیره‌سازی","▰","#ff63b7","فضای دیسک اصلی")]:
  body+=f'<article class="host-card" id="host-{key}" style="--glow:{color}"><div class="host-card-top"><span>{label}</span><span class="host-icon">{icon}</span></div><div style="display:flex;align-items:center;justify-content:space-between;gap:8px"><div style="min-width:0"><div class="host-value" id="{key}-value">--</div><div class="host-sub" id="{key}-sub">{sub}</div></div><div class="host-ring" id="{key}-ring"><b id="{key}-pct">--</b></div></div><div class="host-meter"><span id="{key}-bar"></span></div></article>'
 body+='</div><div class="host-meta"><div class="host-meta-item"><small>IP عمومی سرور</small><strong id="host-ip">در حال دریافت…</strong></div><div class="host-meta-item"><small>مدت روشن بودن</small><strong id="host-uptime">--</strong></div><div class="host-meta-item"><small>هسته‌های CPU</small><strong id="host-cores">--</strong></div><div class="host-meta-item"><small>Load Average · 1 / 5 / 15</small><strong id="host-load">--</strong></div><div class="host-meta-item"><small>نام میزبان</small><strong id="host-name">--</strong></div></div><div class="host-foot"><span id="host-updated">در انتظار اولین نمونه اطلاعات…</span><span>به‌روزرسانی خودکار هر ۵ ثانیه</span></div><div id="host-error" class="host-error" role="status"></div></section>'
 body+='<section class="glass panel"><h3>آخرین سفارش‌ها</h3>'+table(rows,['id','username','protocol','amount','status','created_at'])+'</section>'
 body+="""<script>
 (()=>{const el=id=>document.getElementById(id),fmt=n=>new Intl.NumberFormat('en-US').format(n),gb=n=>(n/1073741824).toFixed(1)+' GB';
 function meter(key,pct){const p=Math.max(0,Math.min(100,Number(pct)||0));el(key+'-bar').style.width=p+'%';el(key+'-ring').style.setProperty('--pct',p+'%');el(key+'-pct').textContent=Math.round(p)+'%'}
 function duration(s){s=Math.max(0,Number(s)||0);const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);return (d?d+' روز ':'')+h+' ساعت '+m+' دقیقه'}
 async function refresh(){try{const r=await fetch('/api/host-stats',{cache:'no-store',credentials:'same-origin'});if(!r.ok)throw Error('HTTP '+r.status);const x=await r.json();const cpu=x.cpu_percent??0,ram=x.ram||{},disk=x.disk||{};el('cpu-value').textContent=x.cpu_percent==null?'—':cpu.toFixed(1)+'%';el('cpu-sub').textContent=(x.cpu_cores||'—')+' هسته · '+(x.platform||'');meter('cpu',cpu);el('ram-value').textContent=gb(ram.used||0);el('ram-sub').textContent=gb(ram.used||0)+' از '+gb(ram.total||0);meter('ram',ram.percent);el('disk-value').textContent=gb(disk.used||0);el('disk-sub').textContent=gb(disk.free||0)+' آزاد از '+gb(disk.total||0);meter('disk',disk.percent);el('host-ip').textContent=x.public_ip||'نامشخص';el('host-uptime').textContent=duration(x.uptime_seconds);el('host-cores').textContent=String(x.cpu_cores||'—');el('host-load').textContent=(x.load_average||[]).join(' / ')||'—';el('host-name').textContent=x.hostname||'—';el('host-updated').textContent='آخرین دریافت: '+new Date(x.updated_at*1000).toLocaleTimeString('fa-IR');el('host-error').textContent=''}catch(e){el('host-error').textContent='دریافت اطلاعات سرور ناموفق بود؛ اتصال را بررسی کنید.';el('host-updated').textContent='ارتباط با سرویس پایش برقرار نشد.'}}
 refresh();setInterval(refresh,5000)})();
 </script>"""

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
  order_type=r["order_type"] if "order_type" in r.keys() else "sale"
  rid=int(r["id"]); status=escape(str(r["status"])); receipt=f'<a href="/orders/{rid}/receipt" target="_blank" rel="noopener"><img src="/orders/{rid}/receipt" alt="رسید سفارش {rid}" loading="lazy" style="width:92px;height:68px;object-fit:cover;border-radius:10px;border:1px solid #6f91b5"></a>' if r["receipt_file_id"] else '—'
  actions='—'
  if r["status"]=="review":
   actions=(f'<form method="post" action="/orders/{rid}/approve" style="display:inline"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">{ "تأیید و افزایش حجم" if order_type == "topup" else "تأیید و ساخت/تمدید" }</button></form> '
            f'<form method="post" action="/orders/{rid}/reject" style="display:inline"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">رد رسید</button></form>')
  elif r["status"]=="provisioning_unknown":
   actions='<span class="pill" style="color:#ffb36b">نیازمند بررسی دستی پنل؛ تأیید مجدد ممنوع</span>'
  if r["status"] not in ("processing","provisioning_unknown"):
   actions += (f'<form method="post" action="/orders/{rid}/delete" style="display:inline" onsubmit="return confirm(\'این سفارش فقط از دیتابیس ربات حذف می‌شود. ادامه می‌دهید؟\')">'
               f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">حذف سفارش</button></form>')
  html+=f'<tr><td>{rid}</td><td>{r["telegram_id"]}</td><td>{escape(str(r["username"]))}</td><td>{escape(protocol_display_label(r["protocol"]))}</td><td>{escape(volume_display_label(r["volume_gb"]))}</td><td>{"—" if order_type == "topup" else r["months"]}</td><td>{r["amount"]:,}</td><td>{status}</td><td>{receipt}</td><td>{actions}</td></tr>'
 return page("سفارش‌ها و رسیدها",html+'</table></section>')

@app.post("/orders/<int:order_id>/delete")
@auth
def delete_order(order_id):
 check()
 with db() as c:
  c.execute("BEGIN IMMEDIATE")
  row=c.execute("SELECT status FROM orders WHERE id=?",(order_id,)).fetchone()
  if not row:
   c.rollback()
   abort(404)
  if row["status"] in ("processing","provisioning_unknown"):
   c.rollback()
   flash("سفارش در حال پردازش یا دارای نتیجه نامشخص است و برای حفظ امکان پیگیری قابل حذف نیست.")
   return redirect("/orders")
  c.execute("UPDATE accounts SET order_id=NULL WHERE order_id=?",(order_id,))
  tables={row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
  for table in ("sales_automation_jobs","payment_reconciliations",
                "telegram_star_payments","promotion_redemptions",
                "representative_crypto_payments","representative_ledger",
                "representative_finance_ledger"):
   if table in tables:
    c.execute("DELETE FROM %s WHERE order_id=?" % table,(order_id,))
  c.execute("DELETE FROM orders WHERE id=?",(order_id,))
  c.commit()
 flash("سفارش از دیتابیس ربات حذف شد؛ اکانت ساخته‌شده در VPN-UI و رکورد اشتراک آن حفظ شد.")
 return redirect("/orders")

@app.get("/customers")
@auth
def customers():
 from .web_crm import render_customers
 return render_customers()
@app.get("/accounts")
@auth
def accounts():
 with db() as c: rows=c.execute("select * from accounts order by id desc limit 300").fetchall()
 import_form=('<section class="glass panel"><h3>واردکردن حساب قدیمی از VPN-UI</h3>'
  '<p class="muted">تمام اکانت‌های سرویس‌های قابل‌دسترسی به‌صورت خودکار نمایش داده می‌شوند. مشتری باید قبلاً ربات را Start کرده باشد.</p>'
  '<form method="post" action="/accounts/import" class="form-grid">'
  f'<input type="hidden" name="_csrf" value="{token()}">'
  '<input type="hidden" name="inbound_id" id="legacy-client-inbound">'

  '<div class="wide"><label>جستجوی کاربر <span aria-hidden="true">🔎</span></label><input class="field" id="legacy-client-search" type="search" placeholder="نام یا ایمیل کاربر را جستجو کنید..." disabled></div>'
   '<div class="wide"><label>انتخاب کاربر از فهرست VPN-UI</label><select class="field" id="legacy-client-email" name="email" required disabled><option value="">در حال بارگذاری فهرست اکانت‌ها...</option></select><small id="legacy-client-status" class="muted">فهرست همه کاربران پس از بارگذاری پنل نمایش داده می‌شود.</small></div>'
  '<div><label>Telegram ID مشتری</label><input class="field" name="telegram_id" type="text" placeholder="123456789 یا @username" required></div>'
  '<div><button class="btn">بررسی و واردکردن حساب</button></div></form>'
  '<p class="muted">برای پیدا کردن سریع‌تر، بخشی از ایمیل یا نام کاربر را در کادر جستجو بنویسید.</p></section>')
 import_form += """<script>(function(){const f=document.querySelector('form[action="/accounts/import"]');if(!f)return;const q=f.querySelector("#legacy-client-search"),sel=f.querySelector("#legacy-client-email"),ib=f.querySelector("#legacy-client-inbound"),st=f.querySelector("#legacy-client-status");let all=[];function filter(){const term=q.value.trim().toLowerCase();for(const o of sel.options)if(o.value)o.hidden=!!term&&!o.dataset.search.includes(term);const shown=Array.from(sel.options).filter(o=>o.value&&!o.hidden).length;st.textContent=all.length+" اکانت بارگذاری شد · "+shown+" نتیجه";}async function load(){sel.disabled=true;q.disabled=true;sel.innerHTML='<option value="">در حال دریافت همه اکانت‌ها...</option>';st.textContent="در حال دریافت کاربران از پنل VPN-UI...";try{const r=await fetch("/accounts/import/clients",{credentials:"same-origin"});const d=await r.json();if(!r.ok||!d.success)throw Error(d.error||"دریافت ناموفق بود");all=d.clients||[];sel.innerHTML='<option value="">انتخاب اکانت موردنظر</option>';for(const c of all){const o=document.createElement("option");o.value=c.email;o.textContent=c.label;o.dataset.search=(c.email+" "+c.label).toLowerCase();o.dataset.inbound=c.inbound_id;sel.appendChild(o);}sel.disabled=!all.length;q.disabled=!all.length;st.textContent=all.length?all.length+" اکانت از همه سرویس‌های قابل‌دسترسی دریافت شد.":"اکانتی برای نمایش پیدا نشد.";}catch(e){sel.innerHTML='<option value="">خطا در دریافت فهرست</option>';st.textContent=e.message;}}sel.addEventListener("change",()=>{const o=sel.selectedOptions[0];ib.value=o?o.dataset.inbound||"":"";});q.addEventListener("input",filter);load();})();</script>"""
 html=import_form+'<section class="glass panel"><table><tr><th>#</th><th>مشتری</th><th>نام کاربری</th><th>پروتکل</th><th>Inbound</th><th>حجم</th><th>وضعیت</th><th>انقضا</th><th>عملیات</th></tr>'
 for r in rows:
  aid=int(r["id"]); status=escape(str(r["status"])); expiry='بدون انقضا' if not r["expiry_ms"] else __import__("datetime").datetime.fromtimestamp(r["expiry_ms"]/1000).strftime("%Y-%m-%d %H:%M")
  actions='—'
  if status!="deleted":
   toggle="disable" if status=="active" else "enable"
   label="غیرفعال‌سازی" if status=="active" else "فعال‌سازی"
   actions=(f'<form method="post" action="/accounts/{aid}/{toggle}" style="display:inline"><input type="hidden" name="_csrf" value="{token()}"><button class="btn">{label}</button></form> '
            f'<form method="post" action="/accounts/{aid}/delete" style="display:inline" onsubmit="return confirm(\'حذف دائمی از پنل VPN؟\')"><input type="hidden" name="_csrf" value="{token()}"><button class="btn" style="border-color:#ff6588">حذف از VPN</button></form>')
  link_form=(f'<form method="post" action="/accounts/{aid}/link" style="display:flex;gap:4px;min-width:190px"><input type="hidden" name="_csrf" value="{token()}"><input class="field" name="telegram_id" type="text" placeholder="ID یا @username" required><button class="btn">اتصال</button></form>')
  html+=f'<tr><td>{aid}</td><td>{r["telegram_id"]}</td><td>{escape(str(r["username"]))}</td><td>{escape(protocol_display_label(r["protocol"]))}</td><td>{r["inbound_id"]}</td><td>{escape(volume_display_label(r["volume_gb"]))}</td><td>{status}</td><td>{expiry}</td><td>{actions}<br>{link_form}</td></tr>'
 return page("اشتراک‌های VPN",html+'</table></section>')
@app.get("/accounts/import/clients")
@auth
def account_import_clients():
 try:
  from .config import load_config
  from .multi_vpnui import list_all_inbounds, panel_client, list_panels
  cfg=load_config()
  live=asyncio.run(list_all_inbounds(cfg))
  panel_names={int(x["id"]):x["name"] for x in list_panels(cfg.database_path)}
  result=[]
  for row in live:
   inbound_id=int(row.get("id") or 0)
   if inbound_id<=0 or row.get("enable") not in (True,1,"1"): continue
   settings=row.get("settings",{})
   if isinstance(settings,str):
    try: settings=json.loads(settings)
    except (TypeError,ValueError): settings={}
   items=settings.get("clients",[]) if isinstance(settings,dict) else []
   if not isinstance(items,list) or not items:
    panel_id=row.get("_panel_id")
    c=panel_client(cfg,panel_id=int(panel_id)) if panel_id is not None else panel_client(cfg)
    try:
     detail=asyncio.run(c.get_inbound(inbound_id))
     settings=detail.get("settings",{})
     if isinstance(settings,str):
      try: settings=json.loads(settings)
      except (TypeError,ValueError): settings={}
     items=settings.get("clients",[]) if isinstance(settings,dict) else []
    finally: asyncio.run(c.close())
   panel_name=panel_names.get(int(row["_panel_id"]),"پنل اصلی") if row.get("_panel_id") else "پنل اصلی"
   protocol=protocol_display_label(normalize_protocol(row.get("protocol") or "unknown"))
   service=f'{panel_name} · {protocol} · پورت {int(row.get("port") or 0)} · {str(row.get("remark") or "بدون نام")[:60]}'
   for item in items if isinstance(items,list) else []:
    if not isinstance(item,dict): continue
    email=str(item.get("email") or "").strip()
    if not email or len(email)>254: continue
    comment=str(item.get("comment") or "").strip()
    label=email+((" · "+comment) if comment and comment.casefold()!=email.casefold() else "")+" — "+service
    result.append({"email":email,"inbound_id":inbound_id,"label":label})
  return jsonify(success=True,clients=result)
 except Exception as exc:
  app.logger.exception("VPN-UI client list for account import failed")
  return jsonify(success=False,error=str(exc)[:240]),502

@app.post("/accounts/import")
@auth
def account_import_existing():
 check()
 client=None
 try:
  from .config import load_config
  from .security import SecretBox
  from .multi_vpnui import panel_client, list_all_inbounds
  from .account_linking import import_existing_panel_account
  cfg=load_config()
  inbound_id=int(request.form.get("inbound_id","0"))
  telegram_id=request.form.get("telegram_id","").strip()
  email=request.form.get("email","").strip()
  available=asyncio.run(list_all_inbounds(cfg))
  selected=next((x for x in available if int(x.get("id") or 0)==inbound_id),None)
  if not selected or selected.get("enable") not in (True,1,"1"):
   raise ValueError("سرویس انتخاب‌شده در پنل پیدا نشد یا غیرفعال است؛ فهرست را تازه‌سازی کنید.")
  panel_id=selected.get("_panel_id")
  client=panel_client(cfg,panel_id=int(panel_id)) if panel_id is not None else panel_client(cfg)
  message=asyncio.run(import_existing_panel_account(
   cfg.database_path,client,SecretBox(cfg.encryption_key),inbound_id,email,telegram_id,
   representative_id=None,panel_id=panel_id))
  flash(message)
 except Exception as exc:
  app.logger.exception("legacy VPN-UI account import failed")
  flash(str(exc)[:300])
 finally:
  if client:
   try: asyncio.run(client.close())
   except Exception: pass
 return redirect("/accounts")


@app.post("/accounts/<int:account_id>/link")
@auth
def account_link_customer(account_id):
 check()
 try:
  from .account_linking import link_existing_account, queue_pending_username_link
  telegram_id=request.form.get("telegram_id","").strip()
  try:
   message=link_existing_account(str(dbpath()),account_id,telegram_id)
  except ValueError as link_error:
   if "هنوز در ربات شناخته نشده" not in str(link_error):
    raise
   message=queue_pending_username_link(
    str(dbpath()),account_id,telegram_id,actor_id=str(session.get("user","admin"))
   )
  flash(message)
 except Exception as exc:
  flash(str(exc)[:300])
 return redirect("/accounts")

@app.get("/plans")
@auth
def plans():
 with closing(db()) as c:
  ensure_plan_catalog_schema(c)
  ensure_catalog_order_schema(c)
  rows=c.execute(
   "SELECT p.* FROM plans p WHERE " + manager_plan_catalog_filter("p") +
   " ORDER BY p.sort_order,p.code"
  ).fetchall()
 inbound_error=None
 try:
  all_inbounds=live_plan_inbounds()
 except Exception:
  app.logger.exception("could not load live VPN-UI Inbounds for plans page")
  all_inbounds=[]; inbound_error="دریافت Inboundها از پنل VPN-UI ناموفق بود؛ اتصال و تنظیمات پنل را بررسی کن."
 inbounds=saleable_inbounds(all_inbounds)
 options=''.join(
  f'<option value="{x["id"]}" data-protocol="{escape(x["protocol"],quote=True)}" '
  f'{" " if x["enable"] and x["protocol"] in SUPPORTED_PLAN_PROTOCOLS else "disabled "}>'
  f'#{x["id"]} · {escape(protocol_display_label(x["protocol"]))} · Port {x["port"]} · '
  f'{escape(x["remark"] or "بدون توضیح")}'
  f'{" · غیرفعال" if not x["enable"] else ""}'
  f'{" · هنوز قابل فروش نیست" if x["protocol"] not in SUPPORTED_PLAN_PROTOCOLS else ""}</option>'
  for x in all_inbounds)
 protocol_options=''.join(f'<option value="{p}">{protocol_display_label(p)}</option>' for p in sorted({x["protocol"] for x in inbounds}))
 state_message=('<p class="flash">'+escape(inbound_error)+'</p>' if inbound_error else
  ('<p class="muted">تمام Inboundهای واقعی پنل در فهرست زیر نمایش داده شده‌اند. فقط Inboundهای فعال با موتور فروش فعلی قابل انتخاب‌اند.</p>' if all_inbounds else
   '<p class="flash">پنل هیچ Inboundی برنگرداند.</p>'))
 html='<section class="glass panel"><h3>افزودن پلن جدید</h3><form method="post" action="/plans/add" class="form-grid"><input type="hidden" name="_csrf" value="'+token()+'"><div><label>کد یکتا</label><input class="field" name="code" pattern="[A-Za-z0-9_-]{2,40}" placeholder="vless-30g-1m" required></div><div><label>پروتکل قابل فروش</label><select class="field" id="plan-protocol" name="protocol" required>'+protocol_options+'</select></div><div><label>Inboundهای پنل (همه نمایش داده می‌شوند)</label><select class="field" id="plan-inbound" name="inbound_id" required '+("disabled" if not inbounds else "")+'><option value="">انتخاب Inbound</option>'+options+'</select></div><div><label>حجم (GB)</label><input class="field" type="number" name="volume_gb" min="0" max="10000" required></div><div><label>مدت (ماه)</label><input class="field" type="number" name="months" min="1" max="36" value="1" required></div><div><label>قیمت (تومان)</label><input class="field" type="number" name="price" min="0" max="1000000000000" required></div><div class="wide"><label>توضیحات پلن برای مشتری</label><textarea class="field" name="description" rows="3" maxlength="1000" placeholder="مثلاً: مخصوص آیفون و روتر؛ برای اندروید از پلن V2Ray استفاده کنید."></textarea><label style="display:flex;align-items:center;gap:8px;margin-top:8px"><input type="checkbox" name="show_description" value="1" checked> نمایش توضیحات به مشتری</label></div><div><label>انتقال OpenVPN</label><select class="field" name="transport"><option value="udp">UDP</option><option value="tcp">TCP</option></select></div><div><button class="btn" '+("disabled" if not inbounds else "")+'>＋ افزودن پلن</button></div></form>'+state_message+'</section>'
 html+='<section class="glass panel"><h3>تمام Inboundهای دریافت‌شده از VPN-UI</h3>'
 if all_inbounds:
  html+='<table><tr><th>ID</th><th>پروتکل واقعی</th><th>پورت</th><th>نام/توضیح</th><th>وضعیت</th><th>فروش</th></tr>'
  for x in all_inbounds:
   can_sell=x["enable"] and x["protocol"] in SUPPORTED_PLAN_PROTOCOLS
   html+=(f'<tr><td>#{x["id"]}</td><td>{escape(protocol_display_label(x["protocol"]))}</td><td>{x["port"]}</td>'
    f'<td>{escape(x["remark"] or "—")}</td><td>{"فعال" if x["enable"] else "غیرفعال"}</td>'
    f'<td>{"قابل انتخاب" if can_sell else "فقط نمایش"}</td></tr>')
  html+='</table>'
 else: html+='<div class="empty">Inboundی از پنل دریافت نشد.</div>'
 html+='</section>'
 html+='<section class="grid plan-cards">'
 for r in rows:
  code=escape(str(r["code"]),quote=True)
  volume=volume_display_label(r["volume_gb"])
  protocol=escape(protocol_display_label(r["protocol"]))
  status="فعال" if r["enabled"] else "غیرفعال"
  description=escape(str(r["description"] or ""))
  description_block=(f'<div class="plan-description">{description}</div>' if description else '<div class="plan-description muted">برای این پلن هنوز توضیحی ثبت نشده است.</div>')
  html+=(f'<article class="glass panel plan-card"><div style="display:flex;justify-content:space-between;align-items:center;gap:8px"><span class="pill">{status}</span><b>{protocol}</b></div>'
    f'<h2 style="font-size:26px;margin:15px 0 5px">{volume}</h2><p class="muted">{r["months"]} ماه · Inbound #{r["inbound_id"]}</p>'
    f'<h3 style="color:var(--cyan)">{r["price"]:,} تومان</h3>' + description_block +
    f'<form method="post" action="/plans/{code}" class="form-grid" style="grid-template-columns:repeat(2,minmax(0,1fr))">'
    f'<input type="hidden" name="_csrf" value="{token()}">'
    f'<div><label>حجم (GB)</label><input class="field" type="number" min="0" max="10000" name="volume_gb" value="{r["volume_gb"]}" required></div>'
    f'<div><label>مدت (ماه)</label><input class="field" type="number" min="1" max="36" name="months" value="{r["months"]}" required></div>'
    f'<div><label>قیمت (تومان)</label><input class="field" type="number" min="0" max="1000000000000" name="price" value="{r["price"]}" required></div>'
    f'<div class="wide"><label>توضیحات قابل نمایش به مشتری</label><textarea class="field" name="description" rows="4" maxlength="1000">{escape(str(r["description"] or ""))}</textarea><label style="display:flex;align-items:center;gap:8px;margin-top:8px"><input type="checkbox" name="show_description" value="1" {"checked" if int(r["show_description"] or 0) else ""}> نمایش توضیحات به مشتری</label></div>'
    f'<div><label>وضعیت</label><select class="field" name="enabled"><option value="1" {"selected" if r["enabled"] else ""}>فعال</option><option value="0" {"selected" if not r["enabled"] else ""}>غیرفعال</option></select></div>'
    f'<div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn">ذخیره تغییرات</button></form>'
    f'<form method="post" action="/plans/{code}/order" style="display:flex;align-items:end;gap:6px;flex-wrap:wrap"><input type="hidden" name="_csrf" value="{token()}"><div><label>شماره ترتیب نمایش</label><input class="field" type="number" name="position" min="1" max="{len(rows)}" value="{r["sort_order"]}" required style="width:90px"></div><button class="btn" type="submit">ثبت ترتیب</button></form>'
    f'<form method="post" action="/plans/{code}/delete" onsubmit="return confirm(\'حذف این پلن فقط در صورتی انجام می‌شود که هیچ سفارش ثبت‌شده‌ای نداشته باشد. ادامه می‌دهید؟\')">'
    f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn" type="submit" style="border-color:#ff6588">🗑 حذف پلن</button></form></div></article>')
 html+='</section>'
 return page("مدیریت پلن‌های فروش",html)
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
  description=request.form.get("description","").strip()
  show_description=1 if request.form.get("show_description")=="1" else 0
  if len(description)>1000: raise ValueError("توضیحات پلن حداکثر ۱۰۰۰ نویسه باشد.")
  if not re.fullmatch(r"[A-Za-z0-9_-]{2,40}",code): raise ValueError("کد پلن باید ۲ تا ۴۰ نویسه انگلیسی، عدد، خط تیره یا زیرخط باشد.")
  if protocol not in SUPPORTED_PLAN_PROTOCOLS: raise ValueError("پروتکل پشتیبانی نمی‌شود.")
  if inbound_id<1 or not 0<=volume<=10000 or not 1<=months<=36 or not 0<=price<=10**12: raise ValueError("مقادیر پلن خارج از محدوده مجاز است.")
  try: live_inbounds=saleable_inbounds(live_plan_inbounds())
  except Exception as exc:
   app.logger.exception("could not validate submitted VPN-UI Inbound")
   raise ValueError("ارتباط با پنل VPN-UI برقرار نشد؛ پلن ثبت نشد.") from exc
  selected=next((x for x in live_inbounds if x["id"]==inbound_id),None)
  if not selected: raise ValueError("Inbound انتخاب‌شده فعال نیست یا پشتیبانی نمی‌شود.")
  if selected["protocol"]!=protocol: raise ValueError("نوع پروتکل با Inbound انتخاب‌شده مطابقت ندارد.")
  if transport not in ("tcp","udp"): raise ValueError("نوع انتقال نامعتبر است.")
  if protocol!="openvpn": transport="udp"
  with closing(db()) as c:
   ensure_plan_catalog_schema(c)
   c.execute("INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport,description,show_description) VALUES(?,?,?,?,?,?,1,?,?,?)",(code,protocol,inbound_id,volume,months,price,transport,description,show_description))
   c.commit()
  flash("پلن جدید با موفقیت اضافه شد.")
 except sqlite3.IntegrityError:
  flash("این کد پلن قبلاً ثبت شده است.")
 except (ValueError,TypeError) as exc:
  message=str(exc)
  flash(message if message and message!="invalid literal for int() with base 10: ''" else "اطلاعات پلن نامعتبر است؛ همه فیلدها را بررسی کن.")
 return redirect("/plans")
@app.post("/plans/<code>")
@auth
def plan_update(code):
 check()
 try:
  price=int(request.form["price"]);enabled=int(request.form["enabled"]);volume=int(request.form["volume_gb"]);months=int(request.form["months"]);description=request.form.get("description","").strip();show_description=1 if request.form.get("show_description")=="1" else 0
  if len(description)>1000: raise ValueError()
  if not 0<=price<=10**12 or enabled not in (0,1) or not 0<=volume<=10000 or not 1<=months<=36:raise ValueError()
  with db() as c:
   ensure_plan_catalog_schema(c)
   cur=c.execute("update plans set price=?,enabled=?,volume_gb=?,months=?,description=?,show_description=? where code=?",(price,enabled,volume,months,description,show_description,code))
   if cur.rowcount!=1:abort(404)
   c.commit()
  flash("پلن ذخیره شد.")
 except (ValueError,KeyError):flash("مقادیر نامعتبر است.")
 return redirect("/plans")
@app.post("/plans/<code>/order")
@auth
def plan_set_order(code):
 check()
 try:
  position=int(request.form.get("position",""))
  with closing(db()) as conn:
   ensure_plan_catalog_schema(conn)
   ensure_catalog_order_schema(conn)
   if not set_catalog_item_order(conn,"plans",code,position):
    flash("پلن پیدا نشد.")
   else:
    flash("شماره ترتیب نمایش پلن ذخیره شد.")
 except (TypeError,ValueError) as exc:
  flash(str(exc) if str(exc).startswith("position must be") else "شماره ترتیب نامعتبر است.")
 return redirect("/plans")

@app.post("/plans/<code>/delete")
@auth
def plan_delete(code):
 check()
 with closing(db()) as conn:
  conn.execute("BEGIN IMMEDIATE")
  exists=conn.execute("SELECT 1 FROM plans WHERE code=?",(code,)).fetchone()
  if not exists:
   conn.rollback()
   abort(404)
  # Historical orders keep their own protocol/volume/month/price/inbound snapshots.
  # Remove only the catalog entry so it disappears from management and sales lists.
  conn.execute("DELETE FROM plans WHERE code=?",(code,))
  conn.commit()
 flash("پلن از فهرست به‌طور کامل حذف شد؛ سفارش‌ها و سوابق قبلی بدون تغییر حفظ شدند.")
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
  return send_file(BytesIO(data),mimetype="image/jpeg",download_name=f"receipt-{order_id}.jpg",as_attachment=False)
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


# Register additional admin pages after the core Flask app and routes exist.
from . import web_extra  # noqa: E402,F401
from . import web_payments  # noqa: E402,F401
from . import web_payment_hub  # noqa: E402,F401

from . import host_monitor  # noqa: E402,F401
from . import web_representatives  # noqa: E402,F401
from . import web_tenant_gateways  # noqa: E402,F401
from . import web_rep_branding  # noqa: E402,F401
from . import web_crm  # noqa: E402,F401
from . import web_finance  # noqa: E402,F401
from . import web_security  # noqa: E402,F401
from . import web_multi_vpnui  # noqa: E402,F401
from . import web_branding  # noqa: E402,F401



@app.get("/traffic-topups")
@auth
def traffic_topups_settings():
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key='traffic_topup_price_per_gb'"
        ).fetchone()
    price = row["value"] if row else ""
    body = (
        '<section class="glass panel"><h2>قیمت افزایش حجم اکانت</h2>'
        '<p>این قیمت فقط برای مشتریان مدیر اصلی اعمال می‌شود. نماینده‌ها قیمت مستقل خودشان را دارند.</p>'
        '<form method="post" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        f'<div><label>قیمت هر گیگابایت (تومان)</label><input class="field" type="number" name="price_per_gb" min="1" max="1000000000000" step="1" value="{escape(str(price))}" required></div>'
        '<div><button class="btn">ذخیره قیمت هر گیگ</button></div></form></section>'
    )
    return page("قیمت افزایش حجم", body)


@app.post("/traffic-topups")
@auth
def traffic_topups_settings_save():
    check()
    try:
        price = int(request.form.get("price_per_gb", "0"))
        if not 1 <= price <= 10**12:
            raise ValueError("قیمت هر گیگ باید عددی مثبت و معتبر باشد.")
        with closing(db()) as conn:
            conn.execute(
                """INSERT INTO settings(key,value) VALUES('traffic_topup_price_per_gb',?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (str(price),),
            )
            conn.commit()
        flash("قیمت هر گیگ افزایش حجم ذخیره شد.")
    except (TypeError, ValueError) as exc:
        flash(str(exc))
    return redirect("/traffic-topups")

