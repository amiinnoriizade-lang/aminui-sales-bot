"""Customer CRM: tenant-safe customer profiles, notes, tags and activity history."""
from contextlib import closing
from html import escape

from flask import abort, flash, redirect, request, session

from .order_labels import protocol_display_label, volume_display_label
from .web import app, auth, check, db, page, token


def ensure_customer_crm_schema(conn):
    user_columns = {row[1] for row in conn.execute('PRAGMA table_info(users)')}
    for column, definition in (("first_name", "TEXT"), ("last_name", "TEXT"), ("last_seen", "TEXT")):
        if column not in user_columns:
            conn.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
    conn.execute("UPDATE users SET last_seen=COALESCE(NULLIF(last_seen,''),first_seen,CURRENT_TIMESTAMP)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_last_seen ON users(last_seen)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS customer_notes(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            note TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS customer_tags(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS customer_tag_assignments(
            telegram_id INTEGER NOT NULL,
            tag_id INTEGER NOT NULL,
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(telegram_id,tag_id)
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_customer_notes_user ON customer_notes(telegram_id,id DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_customer_tags_user ON customer_tag_assignments(telegram_id)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS support_messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    support_columns = {row[1] for row in conn.execute("PRAGMA table_info(support_messages)")}
    for column, definition in (
        ("status", "TEXT NOT NULL DEFAULT 'open'"),
        ("priority", "TEXT NOT NULL DEFAULT 'normal'"),
    ):
        if column not in support_columns:
            conn.execute("ALTER TABLE support_messages ADD COLUMN %s %s" % (column, definition))
    conn.commit()


def render_customers():
    query = request.args.get("q", "").strip()[:100]
    raw_tag = request.args.get("tag", "").strip()
    try:
        tag_id = int(raw_tag) if raw_tag else None
    except ValueError:
        tag_id = None
    with closing(db()) as conn:
        ensure_customer_crm_schema(conn)
        tags = conn.execute("SELECT id,name FROM customer_tags ORDER BY name").fetchall()
        activity = conn.execute("""SELECT COUNT(*) total, COALESCE(SUM(CASE WHEN date(first_seen)=date('now') THEN 1 ELSE 0 END),0) new_today, COALESCE(SUM(CASE WHEN datetime(first_seen)>=datetime('now','-6 days') THEN 1 ELSE 0 END),0) new_7d, COALESCE(SUM(CASE WHEN datetime(first_seen)>=datetime('now','-29 days') THEN 1 ELSE 0 END),0) new_30d, COALESCE(SUM(CASE WHEN datetime(last_seen)>=datetime('now','-1 day') THEN 1 ELSE 0 END),0) active_24h, COALESCE(SUM(CASE WHEN datetime(last_seen)>=datetime('now','-30 days') THEN 1 ELSE 0 END),0) active_30d FROM users""").fetchone()
        daily_rows = conn.execute("""SELECT date(first_seen) day,COUNT(*) count FROM users WHERE datetime(first_seen)>=datetime('now','-29 days') GROUP BY date(first_seen) ORDER BY day""").fetchall()
        sql = """
            SELECT u.telegram_id,u.username,u.first_name,u.last_name,u.first_seen,u.last_seen,
                   COALESCE(a.account_count,0) AS account_count,
                   COALESCE(o.order_count,0) AS order_count,
                   COALESCE(o.paid_total,0) AS paid_total
            FROM users u
            LEFT JOIN (
                SELECT telegram_id,COUNT(*) account_count FROM accounts GROUP BY telegram_id
            ) a ON a.telegram_id=u.telegram_id
            LEFT JOIN (
                SELECT telegram_id,COUNT(*) order_count,
                       SUM(CASE WHEN status='paid' THEN amount ELSE 0 END) paid_total
                FROM orders GROUP BY telegram_id
            ) o ON o.telegram_id=u.telegram_id
            WHERE 1=1
        """
        params = []
        if query:
            sql += " AND (CAST(u.telegram_id AS TEXT) LIKE ? OR COALESCE(u.username,'') LIKE ? OR COALESCE(u.first_name,'') LIKE ? OR COALESCE(u.last_name,'') LIKE ?)"
            params.extend((f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%"))
        if tag_id is not None:
            sql += """
                AND EXISTS(SELECT 1 FROM customer_tag_assignments ta
                           WHERE ta.telegram_id=u.telegram_id AND ta.tag_id=?)
            """
            params.append(tag_id)
        sql += " ORDER BY u.first_seen DESC LIMIT 500"
        rows = conn.execute(sql, params).fetchall()
        tag_map = {}
        for row in conn.execute("""
            SELECT ta.telegram_id,GROUP_CONCAT(t.name, ', ') names
            FROM customer_tag_assignments ta JOIN customer_tags t ON t.id=ta.tag_id
            GROUP BY ta.telegram_id
        """).fetchall():
            tag_map[int(row["telegram_id"])] = row["names"] or ""
    max_daily = max((int(row["count"] or 0) for row in daily_rows), default=1) or 1
    chart_html = '<section class="glass panel"><h3>روند ورودی کاربران · ۳۰ روز اخیر</h3><div style="display:flex;align-items:flex-end;gap:4px;height:116px;padding:12px 0 0">'
    for day in daily_rows:
        count = int(day["count"] or 0)
        height = max(4, round(count * 100 / max_daily))
        chart_html += f'<div title="{escape(str(day["day"]))}: {count}" style="flex:1;min-width:3px;height:{height}px;border-radius:5px 5px 0 0;background:linear-gradient(180deg,#43d9e8,#a879ff)"></div>'
    chart_html += '</div></section>'
    options = '<option value="">همه برچسب‌ها</option>'
    options += "".join(
        f'<option value="{tag["id"]}" {"selected" if tag_id == tag["id"] else ""}>{escape(tag["name"])}</option>'
        for tag in tags
    )
    body = (
        '<section class="grid">' + ''.join(f'<article class="glass stat"><small>{label}</small><strong>{int(activity[key] or 0):,}</strong></article>' for label,key in (("کل کاربران","total"),("ورودی امروز","new_today"),("ورودی ۷ روز","new_7d"),("ورودی ۳۰ روز","new_30d"),("فعال ۲۴ ساعت","active_24h"),("فعال ۳۰ روز","active_30d"))) + '</section>'
        + chart_html
        + '<section class="glass panel"><h3>جست‌وجو و فیلتر مشتریان</h3>'
        '<form method="get" action="/customers" class="form-grid">'
        f'<div><label>نام، نام کاربری یا شناسه تلگرام</label><input class="field" name="q" value="{escape(query, quote=True)}" maxlength="100"></div>'
        f'<div><label>برچسب</label><select class="field" name="tag">{options}</select></div>'
        '<div><button class="btn">جست‌وجو</button> <a class="pill" href="/customers">پاک‌کردن فیلتر</a></div>'
        '</form></section>'
        '<section class="glass panel"><h3>پرونده مشتریان</h3>'
        '<table><tr><th>نام</th><th>Username</th><th>شناسه تلگرام</th><th>سفارش</th><th>اشتراک</th><th>فروش قطعی (تومان)</th><th>برچسب‌ها</th><th>اولین حضور</th><th>آخرین فعالیت</th></tr>'
    )
    for row in rows:
        uid = int(row["telegram_id"])
        body += (
            f'<tr><td><a class="pill" href="/customers/{uid}">{escape(((row["first_name"] or "")+" "+(row["last_name"] or "")).strip() or "بدون نام")}</a></td>'
            f'<td>@{escape(str(row["username"] or "—"))}</td><td>{uid}</td><td>{row["order_count"]}</td><td>{row["account_count"]}</td>'
            f'<td>{int(row["paid_total"] or 0):,}</td><td>{escape(tag_map.get(uid,"—"))}</td>'
            f'<td>{escape(str(row["first_seen"] or "—"))}</td><td>{escape(str(row["last_seen"] or "—"))}</td></tr>'
        )
    if not rows:
        body += '<tr><td colspan="9">مشتری‌ای با این فیلتر پیدا نشد.</td></tr>'
    body += '</table></section>'
    return page("CRM مشتریان", body)


@app.get("/customers/<int:telegram_id>")
@auth
def customer_profile(telegram_id):
    with closing(db()) as conn:
        ensure_customer_crm_schema(conn)
        customer = conn.execute(
            "SELECT * FROM users WHERE telegram_id=?", (telegram_id,)
        ).fetchone()
        if not customer:
            abort(404)
        orders = conn.execute(
            "SELECT id,username,protocol,amount,status,created_at FROM orders WHERE telegram_id=? ORDER BY id DESC LIMIT 100",
            (telegram_id,),
        ).fetchall()
        accounts = conn.execute(
            "SELECT id,username,protocol,inbound_id,volume_gb,expiry_ms,status,created_at FROM accounts WHERE telegram_id=? ORDER BY id DESC LIMIT 100",
            (telegram_id,),
        ).fetchall()
        notes = conn.execute(
            "SELECT * FROM customer_notes WHERE telegram_id=? ORDER BY id DESC LIMIT 100",
            (telegram_id,),
        ).fetchall()
        tags = conn.execute("""
            SELECT t.id,t.name FROM customer_tag_assignments ta
            JOIN customer_tags t ON t.id=ta.tag_id
            WHERE ta.telegram_id=? ORDER BY t.name
        """, (telegram_id,)).fetchall()
        messages = conn.execute(
            "SELECT id,message,created_at,status,priority FROM support_messages WHERE telegram_id=? ORDER BY id DESC LIMIT 100",
            (telegram_id,),
        ).fetchall()
    body = (
        '<section class="grid">'
        f'<article class="glass stat"><small>شناسه تلگرام</small><strong>{telegram_id}</strong></article>'
        f'<article class="glass stat"><small>نام و نام خانوادگی</small><strong>{escape(((customer["first_name"] or "")+" "+(customer["last_name"] or "")).strip() or "—")}</strong></article>'
        f'<article class="glass stat"><small>نام کاربری</small><strong>{escape(str(customer["username"] or "—"))}</strong></article>'
        f'<article class="glass stat"><small>اولین ورود</small><strong>{escape(str(customer["first_seen"] or "—"))}</strong></article>'
        f'<article class="glass stat"><small>آخرین فعالیت</small><strong>{escape(str(customer["last_seen"] or "—"))}</strong></article>'
        f'<article class="glass stat"><small>سفارش‌ها</small><strong>{len(orders)}</strong></article>'
        f'<article class="glass stat"><small>اشتراک‌ها</small><strong>{len(accounts)}</strong></article>'
        '</section>'
        '<section class="glass panel"><h3>برچسب‌های مشتری</h3><div>'
    )
    for tag in tags:
        body += (
            f'<span class="pill">{escape(tag["name"])} '
            f'<form method="post" action="/customers/{telegram_id}/tags/{tag["id"]}/remove" style="display:inline">'
            f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">×</button></form></span> '
        )
    body += (
        '</div><form method="post" action="/customers/' + str(telegram_id) + '/tags" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>افزودن برچسب (چند مورد با کاما)</label><input class="field" name="tags" maxlength="400" placeholder="VIP, تمدید نزدیک, پیگیری"></div>'
        '<div><button class="btn">ذخیره برچسب‌ها</button></div></form></section>'
        '<section class="glass panel"><h3>یادداشت داخلی مدیر</h3>'
        '<form method="post" action="/customers/' + str(telegram_id) + '/notes">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<textarea class="field" name="note" rows="3" maxlength="2000" required placeholder="یادداشت داخلی؛ برای مشتری ارسال نمی‌شود"></textarea>'
        '<button class="btn">ثبت یادداشت</button></form>'
        '<h4>سوابق یادداشت</h4><table><tr><th>زمان</th><th>ثبت‌کننده</th><th>یادداشت</th></tr>'
    )
    for note in notes:
        body += (
            f'<tr><td>{escape(note["created_at"])}</td><td>{escape(note["created_by"])}</td>'
            f'<td>{escape(note["note"])}</td></tr>'
        )
    body += '</table></section>'
    body += '<section class="glass panel"><h3>سفارش‌های مشتری</h3><table><tr><th>#</th><th>نام کاربری</th><th>پروتکل</th><th>مبلغ</th><th>وضعیت</th><th>تاریخ</th></tr>'
    for order in orders:
        body += (
            f'<tr><td>{order["id"]}</td><td>{escape(order["username"])}</td>'
            f'<td>{escape(protocol_display_label(order["protocol"]))}</td><td>{int(order["amount"] or 0):,}</td>'
            f'<td>{escape(order["status"])}</td><td>{escape(str(order["created_at"] or "—"))}</td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>اشتراک‌های مشتری</h3><table><tr><th>#</th><th>نام کاربری</th><th>پروتکل</th><th>Inbound</th><th>حجم</th><th>وضعیت</th><th>انقضا</th></tr>'
    for account in accounts:
        expiry = "بدون انقضا" if not account["expiry_ms"] else __import__("datetime").datetime.fromtimestamp(account["expiry_ms"] / 1000).strftime("%Y-%m-%d %H:%M")
        body += (
            f'<tr><td>{account["id"]}</td><td>{escape(account["username"])}</td>'
            f'<td>{escape(protocol_display_label(account["protocol"]))}</td><td>{account["inbound_id"]}</td>'
            f'<td>{escape(volume_display_label(account["volume_gb"]))}</td><td>{escape(account["status"])}</td><td>{expiry}</td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>گفت‌وگوهای پشتیبانی</h3><table><tr><th>#</th><th>زمان</th><th>وضعیت</th><th>اولویت</th><th>پیام</th></tr>'
    for message in messages:
        body += (
            f'<tr><td>{message["id"]}</td><td>{escape(message["created_at"])}</td>'
            f'<td>{escape(str(message["status"] if "status" in message.keys() else "open"))}</td>'
            f'<td>{escape(str(message["priority"] if "priority" in message.keys() else "normal"))}</td>'
            f'<td>{escape(message["message"][:500])}</td></tr>'
        )
    body += '</table></section>'
    body += (
        '<section class="glass panel"><h3>تاریخچه فعالیت</h3><ul>'
    )
    events = []
    for order in orders:
        events.append((str(order["created_at"] or ""), "سفارش", f'سفارش #{order["id"]} · {order["status"]} · {int(order["amount"] or 0):,} تومان'))
    for account in accounts:
        events.append((str(account["created_at"] or ""), "اشتراک", f'اشتراک {account["username"]} · {account["protocol"]} · {account["status"]}'))
    for note in notes:
        events.append((str(note["created_at"] or ""), "یادداشت", f'یادداشت مدیر: {note["note"][:160]}'))
    for message in messages:
        events.append((str(message["created_at"] or ""), "پشتیبانی", f'پیام پشتیبانی: {message["message"][:160]}'))
    for created_at, kind, description in sorted(events, key=lambda item: item[0], reverse=True)[:200]:
        body += f'<li><b>{escape(kind)}</b> · {escape(created_at)} · {escape(description)}</li>'
    body += '</ul></section><p><a class="pill" href="/customers">بازگشت به فهرست مشتریان</a></p>'
    return page("پرونده مشتری · " + str(telegram_id), body)


@app.post("/customers/<int:telegram_id>/notes")
@auth
def customer_note_add(telegram_id):
    check()
    note = request.form.get("note", "").strip()
    if not note or len(note) > 2000:
        flash("یادداشت خالی یا بیش از حد طولانی است.")
        return redirect(f"/customers/{telegram_id}")
    with closing(db()) as conn:
        ensure_customer_crm_schema(conn)
        if not conn.execute("SELECT 1 FROM users WHERE telegram_id=?", (telegram_id,)).fetchone():
            abort(404)
        conn.execute(
            "INSERT INTO customer_notes(telegram_id,note,created_by) VALUES(?,?,?)",
            (telegram_id, note, str(session.get("user", "admin"))[:120]),
        )
        conn.commit()
    flash("یادداشت داخلی مشتری ثبت شد.")
    return redirect(f"/customers/{telegram_id}")


@app.post("/customers/<int:telegram_id>/tags")
@auth
def customer_tags_add(telegram_id):
    check()
    raw = request.form.get("tags", "")
    values = []
    for value in raw.split(","):
        name = " ".join(value.strip().split())
        if name and name.casefold() not in {x.casefold() for x in values}:
            values.append(name)
    if len(values) > 12 or any(len(name) > 32 for name in values):
        flash("حداکثر ۱۲ برچسب با طول ۳۲ نویسه مجاز است.")
        return redirect(f"/customers/{telegram_id}")
    with closing(db()) as conn:
        ensure_customer_crm_schema(conn)
        if not conn.execute("SELECT 1 FROM users WHERE telegram_id=?", (telegram_id,)).fetchone():
            abort(404)
        for name in values:
            conn.execute("INSERT OR IGNORE INTO customer_tags(name) VALUES(?)", (name,))
            tag = conn.execute("SELECT id FROM customer_tags WHERE name=? COLLATE NOCASE", (name,)).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO customer_tag_assignments(telegram_id,tag_id,created_by) VALUES(?,?,?)",
                (telegram_id, int(tag["id"]), str(session.get("user", "admin"))[:120]),
            )
        conn.commit()
    flash("برچسب‌های مشتری ذخیره شدند.")
    return redirect(f"/customers/{telegram_id}")


@app.post("/customers/<int:telegram_id>/tags/<int:tag_id>/remove")
@auth
def customer_tag_remove(telegram_id, tag_id):
    check()
    with closing(db()) as conn:
        ensure_customer_crm_schema(conn)
        cur = conn.execute(
            "DELETE FROM customer_tag_assignments WHERE telegram_id=? AND tag_id=?",
            (telegram_id, tag_id),
        )
        conn.commit()
        if cur.rowcount != 1:
            abort(404)
    flash("برچسب از پرونده مشتری حذف شد.")
    return redirect(f"/customers/{telegram_id}")
