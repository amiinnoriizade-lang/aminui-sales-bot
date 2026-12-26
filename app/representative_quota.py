"""Paid top-ups for representatives' VPN-UI reseller allowance."""
import asyncio
import sqlite3
from contextlib import closing
from .config import load_config
from .representative_panel import linked_vpnui_credentials
from .vpnui import VPNUIClient


def ensure_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS representative_quota_packages(
        id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,
        volume_gb INTEGER NOT NULL CHECK(volume_gb>0),
        price_toman INTEGER NOT NULL CHECK(price_toman>0),
        enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS representative_quota_orders(
        id INTEGER PRIMARY KEY AUTOINCREMENT,representative_id INTEGER NOT NULL,
        volume_gb INTEGER NOT NULL CHECK(volume_gb>0),
        price_per_gb INTEGER NOT NULL DEFAULT 0,
        package_name TEXT NOT NULL DEFAULT '',
        amount INTEGER NOT NULL CHECK(amount>0),
        status TEXT NOT NULL DEFAULT 'awaiting_receipt'
          CHECK(status IN ('awaiting_receipt','pending','processing','paid','rejected','needs_reconcile')),
        receipt_file_id TEXT NOT NULL DEFAULT '',
        payment_reference TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        reviewed_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        paid_at TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_rep_quota_orders_status ON representative_quota_orders(status,id DESC)")
    conn.commit()


def options(path):
    with closing(sqlite3.connect(path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        ensure_schema(conn)
        values={r["key"]:r["value"] for r in conn.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('representative_quota_price_per_gb','representative_quota_min_gb','representative_quota_max_gb')")}
        packages=[dict(r) for r in conn.execute(
            "SELECT id,name,volume_gb,price_toman FROM representative_quota_packages "
            "WHERE enabled=1 ORDER BY volume_gb,id")]
    price=int(values.get("representative_quota_price_per_gb") or 0)
    minimum=int(values.get("representative_quota_min_gb") or 1)
    maximum=int(values.get("representative_quota_max_gb") or 10000)
    if not 1<=minimum<=maximum<=2**31-1 or not 0<=price<=10**12:
        raise ValueError("تنظیمات خرید اعتبار نمایندگی نامعتبر است.")
    return {"price_per_gb":price,"min_gb":minimum,"max_gb":maximum,
            "custom_enabled":price>0,"packages":packages}


def create_order(path, representative_id, gigabytes=None, package_id=None):
    cfg=load_config()
    username,_=linked_vpnui_credentials(path,int(representative_id),cfg.encryption_key)
    opt=options(path)
    package_name=""
    if package_id is not None:
        with closing(sqlite3.connect(path,timeout=10)) as conn:
            conn.row_factory=sqlite3.Row
            row=conn.execute("SELECT * FROM representative_quota_packages WHERE id=? AND enabled=1",(int(package_id),)).fetchone()
        if not row: raise ValueError("بسته انتخابی فعال نیست.")
        gb=int(row["volume_gb"]); amount=int(row["price_toman"]); package_name=str(row["name"]); price=0
    else:
        raw=str(gigabytes or "").strip()
        if not raw.isdigit(): raise ValueError("حجم باید عدد صحیح و بر حسب GB باشد.")
        gb=int(raw)
        if not opt["custom_enabled"]: raise ValueError("خرید حجم دلخواه توسط مدیر فعال نشده است.")
        if not opt["min_gb"]<=gb<=opt["max_gb"]: raise ValueError(f"حجم باید بین {opt['min_gb']} و {opt['max_gb']} GB باشد.")
        price=opt["price_per_gb"]; amount=gb*price
    if not 1<=gb<=2**31-1 or not 1<=amount<=2**63-1: raise ValueError("مبلغ یا حجم سفارش خارج از محدوده مجاز است.")
    with closing(sqlite3.connect(path,timeout=10)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur=conn.execute("""INSERT INTO representative_quota_orders
            (representative_id,volume_gb,price_per_gb,package_name,amount)
            VALUES(?,?,?,?,?)""",(int(representative_id),gb,price,package_name,amount))
        oid=cur.lastrowid; conn.commit()
    return int(oid),{"volume_gb":gb,"amount":amount,"price_per_gb":price,
                     "package_name":package_name,"vpnui_username":username}


def attach_receipt(path, order_id, representative_id, file_id, reference=""):
    with closing(sqlite3.connect(path,timeout=10)) as conn:
        cur=conn.execute("""UPDATE representative_quota_orders SET status='pending',
            receipt_file_id=?,payment_reference=?,updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND representative_id=? AND status='awaiting_receipt'""",
            (str(file_id),str(reference or "")[:120],int(order_id),int(representative_id)))
        conn.commit()
        if cur.rowcount!=1: raise ValueError("سفارش در انتظار رسید پیدا نشد.")


def pending_orders(path, limit=100):
    with closing(sqlite3.connect(path,timeout=10)) as conn:
        conn.row_factory=sqlite3.Row
        ensure_schema(conn)
        return [dict(r) for r in conn.execute("""SELECT q.*,r.display_name,r.username,
            v.vpnui_username FROM representative_quota_orders q
            JOIN representatives r ON r.id=q.representative_id
            LEFT JOIN representative_vpnui_links v ON v.representative_id=q.representative_id
            WHERE q.status IN ('pending','needs_reconcile') ORDER BY q.id LIMIT ?""",
            (max(1,min(int(limit),200)),))]


async def approve_order(path, order_id, actor):
    cfg=load_config()
    with closing(sqlite3.connect(path,timeout=10)) as conn:
        conn.row_factory=sqlite3.Row
        row=conn.execute("""SELECT q.*,v.vpnui_username FROM representative_quota_orders q
            JOIN representative_vpnui_links v ON v.representative_id=q.representative_id
            WHERE q.id=?""",(int(order_id),)).fetchone()
        if not row: raise ValueError("سفارش اعتبار پیدا نشد.")
        if row["status"]!="pending": raise ValueError("این سفارش قبلاً بررسی شده یا رسید آن ثبت نشده است.")
        claimed=conn.execute("UPDATE representative_quota_orders SET status='processing',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",(int(order_id),))
        conn.commit()
        if claimed.rowcount!=1: raise ValueError("این سفارش هم‌زمان توسط مدیر دیگری در حال بررسی است.")
    panel=VPNUIClient(cfg.panel_base_url,cfg.panel_username,cfg.panel_password,cfg.verify_tls,cfg.dry_run)
    try:
        # Match the linked reseller account on the panel using the manager's
        # privileged session; the recharge API is intentionally admin-only.
        resellers=await panel.list_resellers()
        matches=[x for x in resellers if str(x.get("username") or "").casefold()==str(row["vpnui_username"]).casefold()]
        if len(matches)!=1: raise ValueError("حساب Reseller متصل در فهرست VPN-UI دقیقاً یک مورد پیدا نشد.")
        reseller_id=int(matches[0]["id"])
        before=int(matches[0].get("allowanceBytes") or 0)
        if matches[0].get("unlimited") is True: raise ValueError("حساب Reseller نامحدود است؛ شارژ حجمی برای آن مجاز نیست.")
        await panel.recharge_reseller(reseller_id,int(row["volume_gb"]))
        updated=await panel.list_resellers()
        after_matches=[x for x in updated if int(x.get("id") or 0)==reseller_id]
        expected=before+int(row["volume_gb"])*1024*1024*1024
        if len(after_matches)!=1 or int(after_matches[0].get("allowanceBytes") or 0)<expected:
            raise RuntimeError("VPN-UI درخواست شارژ را پذیرفت اما افزایش اعتبار در فهرست Reseller تأیید نشد.")
    except Exception as exc:
        # The request may have reached VPN-UI before a network timeout. Never
        # retry automatically: an operator must reconcile the live balance first.
        with closing(sqlite3.connect(path,timeout=10)) as conn:
            conn.execute("UPDATE representative_quota_orders SET status='needs_reconcile',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='processing'",(str(exc)[:500],int(order_id)))
            conn.commit()
        raise
    finally:
        await panel.close()
    with closing(sqlite3.connect(path,timeout=10)) as conn:
        cur=conn.execute("""UPDATE representative_quota_orders SET status='paid',
            reviewed_by=?,paid_at=CURRENT_TIMESTAMP,error='',updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND status='processing'""",(str(actor)[:100],int(order_id)))
        conn.commit()
        if cur.rowcount!=1: raise RuntimeError("شارژ VPN-UI انجام شد اما ثبت نهایی سفارش ناموفق بود؛ از شارژ مجدد خودداری کنید و سوابق را تطبیق دهید.")
    return {"volume_gb":int(row["volume_gb"]),"amount":int(row["amount"]),
            "representative_id":int(row["representative_id"]),"vpnui_username":str(row["vpnui_username"])}


def reject_order(path, order_id, actor, note=""):
    with closing(sqlite3.connect(path,timeout=10)) as conn:
        cur=conn.execute("""UPDATE representative_quota_orders SET status='rejected',
            reviewed_by=?,error=?,updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND status='pending'""",(str(actor)[:100],str(note)[:500],int(order_id)))
        conn.commit()
        if cur.rowcount!=1: raise ValueError("فقط سفارش در انتظار بررسی قابل رد است.")



def awaiting_receipt_orders(path, representative_id, limit=20):
    with closing(sqlite3.connect(path,timeout=10)) as conn:
        conn.row_factory=sqlite3.Row
        ensure_schema(conn)
        return [dict(row) for row in conn.execute(
            "SELECT id,volume_gb,amount,package_name,created_at FROM representative_quota_orders "
            "WHERE representative_id=? AND status='awaiting_receipt' ORDER BY id DESC LIMIT ?",
            (int(representative_id),max(1,min(int(limit),50))))]
