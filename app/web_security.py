"""Security event log and active session management."""
from contextlib import closing
from html import escape

from flask import abort, flash, redirect, session

from .web import (
    app, auth, check, db, page, token,
    _ensure_security_tables, _record_security_event, _security_identity,
)


@app.get("/security")
@auth
def security_dashboard():
    current_id=session.get("security_session_id")
    with closing(db()) as conn:
        _ensure_security_tables(conn)
        active=conn.execute("""
            SELECT * FROM web_sessions
            WHERE revoked_at IS NULL AND expires_at>datetime('now')
            ORDER BY last_seen_at DESC LIMIT 200
        """).fetchall()
        events=conn.execute("""
            SELECT * FROM security_events ORDER BY id DESC LIMIT 150
        """).fetchall()
        failed=conn.execute("""
            SELECT COUNT(*) FROM security_events
            WHERE event_type='login_failure' AND created_at>=datetime('now','-24 hours')
        """).fetchone()[0]
        high=conn.execute("""
            SELECT COUNT(*) FROM security_events
            WHERE risk_level='high' AND created_at>=datetime('now','-24 hours')
        """).fetchone()[0]
    can_manage=session.get("role")!="staff" or "security.manage" in session.get("permissions",[])
    body=(
        '<section class="grid">'
        f'<article class="glass stat"><small>نشست‌های فعال</small><strong>{len(active)}</strong></article>'
        f'<article class="glass stat"><small>ورود ناموفق در ۲۴ ساعت</small><strong>{int(failed)}</strong></article>'
        f'<article class="glass stat"><small>رخدادهای پرریسک در ۲۴ ساعت</small><strong>{int(high)}</strong></article>'
        '</section><section class="glass panel"><h3>مدیریت نشست‌ها</h3>'
        + (('<form method="post" action="/security/sessions/revoke-others">'
           f'<input type="hidden" name="_csrf" value="{token()}">'
           '<button class="btn">خروج از تمام نشست‌های دیگر</button></form>') if can_manage else '')
        + '<table><tr><th>کاربر</th><th>نوع</th><th>IP</th><th>مرورگر/دستگاه</th><th>ایجاد</th><th>آخرین فعالیت</th><th>انقضا</th><th>عملیات</th></tr>'
    )
    for row in active:
        is_current=int(row["id"])==int(current_id or 0)
        body+=(
            f'<tr><td>{escape(row["username"])} {"(نشست فعلی)" if is_current else ""}</td>'
            f'<td>{escape(row["user_type"])}</td><td>{escape(row["ip_address"])}</td>'
            f'<td>{escape(row["user_agent"][:100])}</td><td>{escape(row["created_at"])}</td>'
            f'<td>{escape(row["last_seen_at"])}</td><td>{escape(row["expires_at"])}</td><td>'
        )
        if not is_current and can_manage:
            body+=(f'<form method="post" action="/security/sessions/{int(row["id"])}/revoke">'
                   f'<input type="hidden" name="_csrf" value="{token()}"><button class="btn">لغو نشست</button></form>')
        elif is_current:
            body+="نشست فعلی"
        else:
            body+="فقط مشاهده"
        body+="</td></tr>"
    body+='</table></section><section class="glass panel"><h3>رخدادهای امنیتی اخیر</h3><table><tr><th>زمان</th><th>رخداد</th><th>کاربر</th><th>IP</th><th>ریسک</th><th>جزئیات</th></tr>'
    for row in events:
        body+=(
            f'<tr><td>{escape(row["created_at"])}</td><td>{escape(row["event_type"])}</td>'
            f'<td>{escape(row["username"])}</td><td>{escape(row["ip_address"])}</td>'
            f'<td>{escape(row["risk_level"])}</td><td>{escape(row["details"])}</td></tr>'
        )
    body+='</table></section>'
    return page("امنیت و نشست‌های فعال",body)


@app.post("/security/sessions/<int:session_id>/revoke")
@auth
def security_session_revoke(session_id):
    check()
    current_id=int(session.get("security_session_id") or 0)
    with closing(db()) as conn:
        _ensure_security_tables(conn)
        row=conn.execute("SELECT user_type,user_id,username FROM web_sessions WHERE id=?",(session_id,)).fetchone()
        if not row: abort(404)
        cur=conn.execute("""
            UPDATE web_sessions SET revoked_at=CURRENT_TIMESTAMP,revoked_by=?
            WHERE id=? AND revoked_at IS NULL
        """,(str(session.get("user", "admin"))[:120],session_id))
        conn.commit()
    if cur.rowcount:
        _record_security_event("session_revoked",row["user_type"],row["user_id"],row["username"],
                               f"session {session_id} revoked by administrator","high")
        flash("نشست انتخاب‌شده لغو شد.")
    if session_id==current_id:
        session.clear()
        return redirect("/login")
    return redirect("/security")


@app.post("/security/sessions/revoke-others")
@auth
def security_sessions_revoke_others():
    check()
    current_id=int(session.get("security_session_id") or 0)
    with closing(db()) as conn:
        _ensure_security_tables(conn)
        cur=conn.execute("""
            UPDATE web_sessions SET revoked_at=CURRENT_TIMESTAMP,revoked_by='revoke_others'
            WHERE revoked_at IS NULL AND id<>?
        """,(current_id,))
        count=cur.rowcount
        conn.commit()
    _record_security_event("sessions_revoked",*_security_identity(),
                           details=f"{count} other sessions revoked",risk_level="medium")
    flash(f"{count} نشست دیگر لغو شد.")
    return redirect("/security")
