"""Multi VPN-UI connection registry with encrypted credentials and explicit inbound routing."""
from __future__ import annotations
import asyncio, json, sqlite3
from .security import SecretBox
from .vpnui import VPNUIClient

def ensure_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS vpnui_panels(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL UNIQUE COLLATE NOCASE,
      base_url TEXT NOT NULL,
      username TEXT NOT NULL,
      password_enc TEXT NOT NULL,
      verify_tls INTEGER NOT NULL DEFAULT 1,
      enabled INTEGER NOT NULL DEFAULT 1,
      inbound_ids_json TEXT NOT NULL DEFAULT '[]',
      created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_vpnui_panels_enabled ON vpnui_panels(enabled,id)")

def list_panels(path):
    with sqlite3.connect(path) as c:
        c.row_factory=sqlite3.Row
        ensure_schema(c)
        rows=c.execute("SELECT id,name,base_url,username,verify_tls,enabled,inbound_ids_json,created_at FROM vpnui_panels ORDER BY id").fetchall()
        return [dict(r) for r in rows]

def save_panel(path,key,*,panel_id=None,name,base_url,username,password,verify_tls,inbound_ids):
    from urllib.parse import urlparse
    name=" ".join(str(name).split())[:60]
    base_url=str(base_url).strip().rstrip("/")
    username=str(username).strip()
    if not name or not username or not password: raise ValueError("نام پنل، نام کاربری و رمز عبور الزامی است.")
    u=urlparse(base_url)
    if u.scheme!="https" or not u.hostname or u.username or u.password: raise ValueError("آدرس پنل باید HTTPS معتبر و بدون اطلاعات ورود داخل URL باشد.")
    ids=sorted({int(x) for x in inbound_ids if str(x).strip()})
    if not ids or any(x<=0 for x in ids): raise ValueError("حداقل یک شناسه Inbound معتبر وارد کنید.")
    with sqlite3.connect(path) as c:
        c.row_factory=sqlite3.Row
        ensure_schema(c)
        for other in c.execute("SELECT id,inbound_ids_json FROM vpnui_panels WHERE (? IS NULL OR id<>?)",(panel_id,panel_id)):
            overlap=set(json.loads(other["inbound_ids_json"] or "[]")) & set(ids)
            if overlap: raise ValueError("Inboundهای تکراری بین پنل‌ها مجاز نیستند: "+", ".join(map(str,sorted(overlap))))
        enc=SecretBox(key).enc(password)
        if panel_id:
            cur=c.execute("""UPDATE vpnui_panels SET name=?,base_url=?,username=?,password_enc=?,verify_tls=?,inbound_ids_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (name,base_url,username,enc,int(bool(verify_tls)),json.dumps(ids),int(panel_id)))
            if cur.rowcount!=1: raise ValueError("پنل پیدا نشد.")
            result=int(panel_id)
        else:
            cur=c.execute("""INSERT INTO vpnui_panels(name,base_url,username,password_enc,verify_tls,inbound_ids_json) VALUES(?,?,?,?,?,?)""",
                (name,base_url,username,enc,int(bool(verify_tls)),json.dumps(ids)))
            result=int(cur.lastrowid)
        c.commit()
        return result

def set_panel_enabled(path,panel_id,enabled):
    with sqlite3.connect(path) as c:
        ensure_schema(c)
        cur=c.execute("UPDATE vpnui_panels SET enabled=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",(int(bool(enabled)),int(panel_id)))
        c.commit()
        return cur.rowcount==1

def delete_panel(path,panel_id):
    with sqlite3.connect(path) as c:
        ensure_schema(c)
        # Historical accounts/orders retain panel_id; deletion would make their origin unresolvable.
        cur=c.execute("UPDATE vpnui_panels SET enabled=0,updated_at=CURRENT_TIMESTAMP WHERE id=?",(int(panel_id),))
        c.commit()
        return cur.rowcount==1

def panel_client(cfg,panel_id=None,inbound_id=None):
    if panel_id is not None or inbound_id is not None:
        conn=sqlite3.connect(cfg.database_path,timeout=5); conn.row_factory=sqlite3.Row
        try:
            ensure_schema(conn)
            if panel_id is not None:
                row=conn.execute("SELECT * FROM vpnui_panels WHERE id=?",(int(panel_id),)).fetchone()
            else:
                matches=[]
                for candidate in conn.execute("SELECT * FROM vpnui_panels"):
                    if int(inbound_id) in set(json.loads(candidate["inbound_ids_json"] or "[]")): matches.append(candidate)
                if len(matches)>1: raise ValueError("Inbound به بیش از یک پنل متصل است؛ نگاشت را اصلاح کنید.")
                row=matches[0] if matches else None
            if row:
                if not row["enabled"]: raise ValueError("پنل مبدأ این سرویس غیرفعال است؛ ابتدا آن را فعال کنید.")
                return VPNUIClient(row["base_url"],row["username"],SecretBox(cfg.encryption_key).dec(row["password_enc"]),bool(row["verify_tls"]),cfg.dry_run)
        finally: conn.close()
    return VPNUIClient(cfg.panel_base_url,cfg.panel_username,cfg.panel_password,cfg.verify_tls,cfg.dry_run)

async def test_panel(cfg,panel_id):
    client=panel_client(cfg,panel_id=panel_id)
    try:
        rows=await client.list_inbounds()
        return [{"id":int(x.get("id") or 0),"protocol":str(x.get("protocol") or ""),"port":int(x.get("port") or 0),"enabled":bool(x.get("enable"))} for x in rows if isinstance(x,dict)]
    finally: await client.close()


async def list_all_inbounds(cfg):
    """Read live Inbounds from the legacy panel and every enabled mapped VPN-UI panel.

    Registered panels expose only the Inbound IDs explicitly mapped to that panel.
    Duplicate IDs are rejected because orders store the Inbound ID as their route key.
    """
    from .protocols import normalize_protocol
    rows = []
    seen = {}
    clients = []
    legacy = VPNUIClient(cfg.panel_base_url, cfg.panel_username, cfg.panel_password, cfg.verify_tls, False)
    clients.append((legacy, None, None))
    for panel in list_panels(cfg.database_path):
        if not panel["enabled"]:
            continue
        client = panel_client(cfg, panel_id=int(panel["id"]))
        try:
            mapped_ids = {int(x) for x in json.loads(panel.get("inbound_ids_json") or "[]")}
        except (TypeError, ValueError):
            mapped_ids = set()
        clients.append((client, int(panel["id"]), mapped_ids))
    try:
        for client, panel_id, mapped_ids in clients:
            live = await client.list_inbounds()
            for item in live or []:
                if not isinstance(item, dict):
                    continue
                try:
                    inbound_id = int(item.get("id") or 0)
                except (TypeError, ValueError):
                    continue
                if inbound_id <= 0:
                    continue
                if mapped_ids and inbound_id not in mapped_ids:
                    continue
                if inbound_id in seen:
                    raise ValueError(
                        f"Inbound ID {inbound_id} در بیش از یک پنل وجود دارد؛ "
                        "شناسه‌های Inbound پنل‌ها باید یکتا باشند."
                    )
                seen[inbound_id] = panel_id
                row = dict(item)
                row["protocol"] = normalize_protocol(row.get("protocol"))
                row["_panel_id"] = panel_id
                rows.append(row)
        return rows
    finally:
        await asyncio.gather(*(client.close() for client, _, _ in clients), return_exceptions=True)
