"""Idempotent customer quota notifications based on live VPN-UI traffic."""
from __future__ import annotations
from .db import connect, get_setting

async def run_quota_alert_cycle(path, panel_factory, sender, thresholds=(80,95,100), max_accounts=500):
    enabled=await get_setting(path,"quota_alerts_enabled","1")
    if enabled=="0": return {"sent":0,"failed":0,"skipped":0,"disabled":True}
    clean=sorted({int(x) for x in thresholds if 1<=int(x)<=100})
    if not clean: clean=[80,95,100]
    async with connect(path) as db:
        await db.execute("""CREATE TABLE IF NOT EXISTS account_usage_alerts(
          account_id INTEGER NOT NULL,quota_cycle TEXT NOT NULL,threshold_pct INTEGER NOT NULL,
          usage_bytes INTEGER NOT NULL DEFAULT 0,status TEXT NOT NULL DEFAULT 'sending'
            CHECK(status IN ('sending','sent')),
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,sent_at TEXT,
          PRIMARY KEY(account_id,quota_cycle,threshold_pct))""")
        rows=await (await db.execute("""SELECT * FROM accounts
          WHERE status='active' AND volume_gb>0 ORDER BY id DESC LIMIT ?""",(int(max_accounts),))).fetchall()
        await db.commit()
    sent=failed=skipped=0
    for account in rows:
        client=None
        try:
            client=panel_factory(account)
            traffic=await client.get_client_traffic(account["panel_identity"])
            used=max(0,int(traffic.get("up") or 0))+max(0,int(traffic.get("down") or 0))
            quota=int(account["volume_gb"])*1024**3
            pct=min(100,int(used*100//quota)) if quota else 0
            cycle=f'{int(account["expiry_ms"] or 0)}:{int(account["volume_gb"])}'
            for threshold in clean:
                if pct<threshold: continue
                async with connect(path) as db:
                    await db.execute("BEGIN IMMEDIATE")
                    cur=await db.execute("""INSERT INTO account_usage_alerts
                      (account_id,quota_cycle,threshold_pct,usage_bytes,status)
                      VALUES(?,?,?,?,'sending')
                      ON CONFLICT(account_id,quota_cycle,threshold_pct) DO UPDATE SET
                        usage_bytes=excluded.usage_bytes,status='sending',created_at=CURRENT_TIMESTAMP
                      WHERE account_usage_alerts.status='sending'
                        AND account_usage_alerts.created_at<datetime('now','-15 minutes')""",
                      (int(account["id"]),cycle,threshold,used))
                    await db.commit()
                if cur.rowcount!=1:
                    skipped+=1
                    continue
                remaining=max(0,quota-used)
                message=(f"📊 هشدار مصرف سرویس {account['username']}\n"
                         f"مصرف: {used/1024**3:.2f} از {account['volume_gb']} گیگابایت ({pct}٪)\n"
                         f"باقی‌مانده: {remaining/1024**3:.2f} گیگابایت\n"
                         +("⚠️ سهمیه حجمی به پایان رسیده است." if threshold==100 else "برای جلوگیری از قطع سرویس، تمدید یا افزایش حجم را در نظر بگیرید."))
                try:
                    await sender(int(account["telegram_id"]),message,int(account["id"]),threshold)
                except Exception:
                    async with connect(path) as db:
                        await db.execute("DELETE FROM account_usage_alerts WHERE account_id=? AND quota_cycle=? AND threshold_pct=? AND status='sending'",(int(account["id"]),cycle,threshold))
                        await db.commit()
                    failed+=1
                else:
                    async with connect(path) as db:
                        await db.execute("UPDATE account_usage_alerts SET status='sent',sent_at=CURRENT_TIMESTAMP WHERE account_id=? AND quota_cycle=? AND threshold_pct=?",(int(account["id"]),cycle,threshold))
                        await db.commit()
                    sent+=1
        except Exception:
            failed+=1
        finally:
            if client:
                try: await client.close()
                except Exception: pass
    return {"sent":sent,"failed":failed,"skipped":skipped,"checked":len(rows)}
