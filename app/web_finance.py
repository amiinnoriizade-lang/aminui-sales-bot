"""Accounting, expense tracking, and manual payment reconciliation."""
import csv
import io
import re
from contextlib import closing
from datetime import date
from html import escape

from flask import Response, abort, flash, redirect, request, session

from .web import app, auth, check, db, page, token


def _ensure_business_finance_schema(conn):
    order_columns = {row[1] for row in conn.execute("PRAGMA table_info(orders)")}
    if order_columns and "paid_at" not in order_columns:
        conn.execute("ALTER TABLE orders ADD COLUMN paid_at TEXT")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS payment_reconciliations(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL UNIQUE,
            telegram_id INTEGER NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
            method TEXT NOT NULL DEFAULT 'manual_receipt', reference TEXT NOT NULL DEFAULT '',
            receipt_file_id TEXT, status TEXT NOT NULL DEFAULT 'needs_review'
                CHECK(status IN ('matched','needs_review','disputed')),
            reconciled_by TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
            reconciled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    reconciliation_columns = {row[1] for row in conn.execute("PRAGMA table_info(payment_reconciliations)")}
    if "updated_at" not in reconciliation_columns:
        conn.execute("ALTER TABLE payment_reconciliations ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
    conn.execute("""
        UPDATE payment_reconciliations SET updated_at=COALESCE(NULLIF(updated_at,''),reconciled_at,created_at,CURRENT_TIMESTAMP)
        WHERE updated_at=''
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS finance_expenses(
            id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL,
            amount INTEGER NOT NULL CHECK(amount>0), expense_date TEXT NOT NULL,
            vendor TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS finance_adjustments(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_type TEXT NOT NULL CHECK(entry_type IN ('other_income','refund')),
            category TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
            reference TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_finance_ledger(
            id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
            entry_type TEXT NOT NULL, amount INTEGER NOT NULL, order_id INTEGER,
            settlement_id INTEGER, entry_key TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '', actor TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS representative_settlements(
            id INTEGER PRIMARY KEY AUTOINCREMENT, representative_id INTEGER NOT NULL,
            amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            note TEXT NOT NULL DEFAULT '', admin_note TEXT NOT NULL DEFAULT '',
            processed_by TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            processed_at TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_finance_expenses_date ON finance_expenses(expense_date,id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_finance_adjustments_type ON finance_adjustments(entry_type,created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payment_reconciliation_status ON payment_reconciliations(status,reconciled_at)")
    conn.execute("""
        UPDATE orders SET paid_at=COALESCE(paid_at,updated_at,created_at)
        WHERE status='paid' AND paid_at IS NULL
    """)
    conn.execute("""
        INSERT OR IGNORE INTO payment_reconciliations
        (order_id,telegram_id,amount,method,reference,receipt_file_id,status,reconciled_by,reconciled_at)
        SELECT id,telegram_id,amount,'legacy_import','',receipt_file_id,
            CASE WHEN receipt_file_id IS NULL THEN 'needs_review' ELSE 'matched' END,
            'migration',COALESCE(paid_at,updated_at,created_at)
        FROM orders WHERE status='paid' AND amount>0
    """)
    conn.commit()


def _date_range():
    today = date.today()
    start_default = today.replace(day=1).isoformat()
    end_default = today.isoformat()
    start = request.args.get("from", start_default)
    end = request.args.get("to", end_default)
    try:
        start = date.fromisoformat(start).isoformat()
        end = date.fromisoformat(end).isoformat()
        if start > end:
            raise ValueError()
    except ValueError:
        start, end = start_default, end_default
    return start, end


@app.get("/finance")
@auth
def finance_dashboard():
    start, end = _date_range()
    with closing(db()) as conn:
        _ensure_business_finance_schema(conn)
        revenue = conn.execute("""
            SELECT COALESCE(SUM(amount),0),COUNT(*) FROM orders
            WHERE status='paid' AND date(COALESCE(paid_at,updated_at,created_at)) BETWEEN ? AND ?
        """, (start, end)).fetchone()
        expenses = conn.execute("""
            SELECT COALESCE(SUM(amount),0),COUNT(*) FROM finance_expenses
            WHERE expense_date BETWEEN ? AND ?
        """, (start, end)).fetchone()
        adjustments = conn.execute("""
            SELECT
              COALESCE(SUM(CASE WHEN entry_type='other_income' THEN amount ELSE 0 END),0) income,
              COALESCE(SUM(CASE WHEN entry_type='refund' THEN amount ELSE 0 END),0) refunds
            FROM finance_adjustments WHERE date(created_at) BETWEEN ? AND ?
        """, (start, end)).fetchone()
        commissions = conn.execute("""
            SELECT COALESCE(SUM(amount),0) FROM representative_finance_ledger
            WHERE entry_type='commission' AND date(created_at) BETWEEN ? AND ?
        """, (start, end)).fetchone()[0]
        payouts = conn.execute("""
            SELECT COALESCE(SUM(amount),0) FROM representative_settlements
            WHERE status='paid' AND date(COALESCE(processed_at,created_at)) BETWEEN ? AND ?
        """, (start, end)).fetchone()[0]
        unmatched = conn.execute("""
            SELECT COUNT(*) FROM payment_reconciliations
            WHERE status IN ('needs_review','disputed')
              AND date(reconciled_at) BETWEEN ? AND ?
        """, (start, end)).fetchone()[0]
        expense_rows = conn.execute("""
            SELECT * FROM finance_expenses WHERE expense_date BETWEEN ? AND ?
            ORDER BY expense_date DESC,id DESC LIMIT 200
        """, (start, end)).fetchall()
        adjustment_rows = conn.execute("""
            SELECT * FROM finance_adjustments WHERE date(created_at) BETWEEN ? AND ?
            ORDER BY id DESC LIMIT 200
        """, (start, end)).fetchall()
        reconciliation_rows = conn.execute("""
            SELECT r.*,o.username,o.status order_status
            FROM payment_reconciliations r JOIN orders o ON o.id=r.order_id
            WHERE date(r.reconciled_at) BETWEEN ? AND ?
            ORDER BY r.id DESC LIMIT 200
        """, (start, end)).fetchall()
        daily = conn.execute("""
            SELECT date(COALESCE(paid_at,updated_at,created_at)) day,
                   COUNT(*) orders,COALESCE(SUM(amount),0) revenue
            FROM orders WHERE status='paid'
              AND date(COALESCE(paid_at,updated_at,created_at)) BETWEEN ? AND ?
            GROUP BY date(COALESCE(paid_at,updated_at,created_at))
            ORDER BY day DESC LIMIT 90
        """, (start, end)).fetchall()
    revenue_amount = int(revenue[0] or 0)
    expense_amount = int(expenses[0] or 0)
    income_amount = int(adjustments["income"] or 0)
    refund_amount = int(adjustments["refunds"] or 0)
    commission_amount = int(commissions or 0)
    payout_amount = int(payouts or 0)
    gross_profit = revenue_amount - expense_amount
    after_commission = gross_profit - commission_amount
    net_cash = revenue_amount + income_amount - expense_amount - payout_amount - refund_amount
    body = (
        f'<section class="glass panel"><form method="get" action="/finance" class="form-grid">'
        f'<div><label>از تاریخ</label><input class="field" type="date" name="from" value="{start}"></div>'
        f'<div><label>تا تاریخ</label><input class="field" type="date" name="to" value="{end}"></div>'
        '<div><button class="btn">اعمال بازه</button> <a class="pill" href="/finance">ماه جاری</a></div>'
        '</form></section>'
        '<section class="grid">'
        f'<article class="glass stat"><small>فروش قطعی</small><strong>{revenue_amount:,} تومان</strong><small>{int(revenue[1] or 0)} سفارش</small></article>'
        f'<article class="glass stat"><small>هزینه‌ها</small><strong>{expense_amount:,} تومان</strong><small>{int(expenses[1] or 0)} ثبت هزینه</small></article>'
        f'<article class="glass stat"><small>سود عملیاتی قبل از کمیسیون</small><strong>{gross_profit:,} تومان</strong></article>'
        f'<article class="glass stat"><small>کمیسیون ثبت‌شده</small><strong>{commission_amount:,} تومان</strong></article>'
        f'<article class="glass stat"><small>سود پس از کمیسیون</small><strong>{after_commission:,} تومان</strong></article>'
        f'<article class="glass stat"><small>خالص جریان نقدی</small><strong>{net_cash:,} تومان</strong></article>'
        f'<article class="glass stat"><small>تسویه نمایندگان</small><strong>{payout_amount:,} تومان</strong></article>'
        f'<article class="glass stat"><small>مغایرت‌های نیازمند بررسی</small><strong>{int(unmatched)}</strong></article>'
        '</section>'
        '<section class="glass panel"><h3>ثبت هزینه جدید</h3>'
        '<form method="post" action="/finance/expenses" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>دسته هزینه</label><input class="field" name="category" maxlength="80" required placeholder="سرور، دامنه، پشتیبانی..."></div>'
        '<div><label>مبلغ (تومان)</label><input class="field" type="number" name="amount" min="1" max="1000000000000" required></div>'
        f'<div><label>تاریخ</label><input class="field" type="date" name="expense_date" value="{date.today().isoformat()}" required></div>'
        '<div><label>فروشنده/طرف حساب</label><input class="field" name="vendor" maxlength="100"></div>'
        '<div class="wide"><label>توضیحات</label><input class="field" name="description" maxlength="1000"></div>'
        '<div><button class="btn">ثبت هزینه</button></div></form></section>'
        '<section class="glass panel"><h3>ثبت درآمد متفرقه یا برگشت وجه</h3>'
        '<form method="post" action="/finance/adjustments" class="form-grid">'
        f'<input type="hidden" name="_csrf" value="{token()}">'
        '<div><label>نوع</label><select class="field" name="entry_type"><option value="other_income">درآمد متفرقه</option><option value="refund">برگشت وجه</option></select></div>'
        '<div><label>دسته</label><input class="field" name="category" maxlength="80" required></div>'
        '<div><label>مبلغ (تومان)</label><input class="field" type="number" name="amount" min="1" max="1000000000000" required></div>'
        '<div><label>شناسه مرجع</label><input class="field" name="reference" maxlength="120"></div>'
        '<div class="wide"><label>توضیحات</label><input class="field" name="description" maxlength="1000"></div>'
        '<div><button class="btn">ثبت گردش مالی</button></div></form></section>'
        '<section class="glass panel"><h3>هزینه‌های ثبت‌شده</h3><table><tr><th>تاریخ</th><th>دسته</th><th>طرف حساب</th><th>مبلغ</th><th>توضیح</th><th>ثبت‌کننده</th></tr>'
    )
    for row in expense_rows:
        body += (
            f'<tr><td>{escape(row["expense_date"])}</td><td>{escape(row["category"])}</td>'
            f'<td>{escape(row["vendor"])}</td><td>{int(row["amount"]):,}</td>'
            f'<td>{escape(row["description"])}</td><td>{escape(row["created_by"])}</td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>درآمد متفرقه و برگشت وجه</h3><table><tr><th>زمان</th><th>نوع</th><th>دسته</th><th>مبلغ</th><th>مرجع</th><th>توضیح</th></tr>'
    for row in adjustment_rows:
        kind = "درآمد متفرقه" if row["entry_type"] == "other_income" else "برگشت وجه"
        body += (
            f'<tr><td>{escape(row["created_at"])}</td><td>{kind}</td>'
            f'<td>{escape(row["category"])}</td><td>{int(row["amount"]):,}</td>'
            f'<td>{escape(row["reference"])}</td><td>{escape(row["description"])}</td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>تطبیق رسید پرداخت</h3><table><tr><th>سفارش</th><th>مشتری</th><th>مبلغ</th><th>وضعیت</th><th>رسید</th><th>مرجع</th><th>عملیات</th></tr>'
    for row in reconciliation_rows:
        receipt = f'<a href="/orders/{row["order_id"]}/receipt">مشاهده رسید</a>' if row["receipt_file_id"] else "بدون رسید"
        body += (
            f'<tr><td>#{row["order_id"]}</td><td>{escape(row["username"])}</td>'
            f'<td>{int(row["amount"]):,}</td><td>{escape(row["status"])}</td>'
            f'<td>{receipt}</td><td>{escape(row["reference"])}</td><td>'
            f'<form method="post" action="/finance/reconciliations/{row["id"]}" class="form-grid">'
            f'<input type="hidden" name="_csrf" value="{token()}">'
            f'<select class="field" name="status"><option value="matched" {"selected" if row["status"]=="matched" else ""}>تطبیق شد</option>'
            f'<option value="needs_review" {"selected" if row["status"]=="needs_review" else ""}>نیازمند بررسی</option>'
            f'<option value="disputed" {"selected" if row["status"]=="disputed" else ""}>مغایرت</option></select>'
            f'<input class="field" name="reference" maxlength="120" value="{escape(row["reference"], quote=True)}" placeholder="شماره پیگیری بانکی">'
            f'<input class="field" name="note" maxlength="500" value="{escape(row["note"], quote=True)}" placeholder="یادداشت">'
            '<button class="btn">ذخیره</button></form></td></tr>'
        )
    body += '</table></section><section class="glass panel"><h3>فروش روزانه</h3><table><tr><th>روز</th><th>تعداد سفارش</th><th>فروش قطعی</th></tr>'
    for row in daily:
        body += (
            f'<tr><td>{escape(row["day"])}</td><td>{row["orders"]}</td>'
            f'<td>{int(row["revenue"] or 0):,} تومان</td></tr>'
        )
    body += f'</table><p><a class="pill" href="/finance/export.csv?from={start}&amp;to={end}">خروجی CSV بازه انتخاب‌شده</a></p></section>'
    return page("حسابداری و تطبیق مالی", body)


@app.post("/finance/expenses")
@auth
def finance_expense_add():
    check()
    try:
        category = request.form.get("category", "").strip()
        amount = int(request.form.get("amount", "0"))
        expense_date = date.fromisoformat(request.form.get("expense_date", "")).isoformat()
        vendor = request.form.get("vendor", "").strip()
        description = request.form.get("description", "").strip()
        if not category or len(category) > 80 or not 1 <= amount <= 10**12:
            raise ValueError("دسته یا مبلغ هزینه نامعتبر است.")
        if len(vendor) > 100 or len(description) > 1000:
            raise ValueError("توضیحات هزینه بیش از حد مجاز طولانی است.")
        with closing(db()) as conn:
            _ensure_business_finance_schema(conn)
            conn.execute("""
                INSERT INTO finance_expenses(category,amount,expense_date,vendor,description,created_by)
                VALUES(?,?,?,?,?,?)
            """, (category, amount, expense_date, vendor, description,
                  str(session.get("user", "admin"))[:120]))
            conn.commit()
        flash("هزینه ثبت شد.")
    except (ValueError, TypeError) as exc:
        flash(str(exc)[:250])
    return redirect("/finance")


@app.post("/finance/adjustments")
@auth
def finance_adjustment_add():
    check()
    try:
        entry_type = request.form.get("entry_type", "")
        category = request.form.get("category", "").strip()
        amount = int(request.form.get("amount", "0"))
        reference = request.form.get("reference", "").strip()
        description = request.form.get("description", "").strip()
        if entry_type not in ("other_income", "refund") or not category or len(category) > 80:
            raise ValueError("نوع یا دسته گردش مالی نامعتبر است.")
        if not 1 <= amount <= 10**12 or len(reference) > 120 or len(description) > 1000:
            raise ValueError("مبلغ یا توضیحات گردش مالی نامعتبر است.")
        with closing(db()) as conn:
            _ensure_business_finance_schema(conn)
            conn.execute("""
                INSERT INTO finance_adjustments(entry_type,category,amount,reference,description,created_by)
                VALUES(?,?,?,?,?,?)
            """, (entry_type, category, amount, reference, description,
                  str(session.get("user", "admin"))[:120]))
            conn.commit()
        flash("گردش مالی ثبت شد.")
    except (ValueError, TypeError) as exc:
        flash(str(exc)[:250])
    return redirect("/finance")


@app.post("/finance/reconciliations/<int:reconciliation_id>")
@auth
def finance_reconciliation_update(reconciliation_id):
    check()
    status = request.form.get("status", "")
    reference = request.form.get("reference", "").strip()
    note = request.form.get("note", "").strip()
    if status not in ("matched", "needs_review", "disputed") or len(reference) > 120 or len(note) > 500:
        flash("وضعیت یا اطلاعات تطبیق نامعتبر است.")
        return redirect("/finance")
    with closing(db()) as conn:
        _ensure_business_finance_schema(conn)
        cur = conn.execute("""
            UPDATE payment_reconciliations SET status=?,reference=?,note=?,
                reconciled_by=?,updated_at=CURRENT_TIMESTAMP WHERE id=?
        """, (status, reference, note, str(session.get("user", "admin"))[:120], reconciliation_id))
        if cur.rowcount != 1:
            abort(404)
        conn.commit()
    flash("وضعیت تطبیق پرداخت ذخیره شد.")
    return redirect("/finance")


@app.get("/finance/export.csv")
@auth
def finance_export_csv():
    start, end = _date_range()
    with closing(db()) as conn:
        _ensure_business_finance_schema(conn)
        rows = []
        for row in conn.execute("""
            SELECT COALESCE(paid_at,updated_at,created_at) dt,id,amount,username
            FROM orders WHERE status='paid'
              AND date(COALESCE(paid_at,updated_at,created_at)) BETWEEN ? AND ?
        """, (start, end)).fetchall():
            rows.append((row["dt"], "sale", row["id"], "sales", row["amount"], "income", row["username"]))
        for row in conn.execute("""
            SELECT expense_date dt,id,amount,category,description
            FROM finance_expenses WHERE expense_date BETWEEN ? AND ?
        """, (start, end)).fetchall():
            rows.append((row["dt"], "expense", row["id"], row["category"], row["amount"], "outflow", row["description"]))
        for row in conn.execute("""
            SELECT created_at dt,id,amount,category,description,entry_type
            FROM finance_adjustments WHERE date(created_at) BETWEEN ? AND ?
        """, (start, end)).fetchall():
            direction = "income" if row["entry_type"] == "other_income" else "outflow"
            rows.append((row["dt"], row["entry_type"], row["id"], row["category"], row["amount"], direction, row["description"]))
        for row in conn.execute("""
            SELECT COALESCE(processed_at,created_at) dt,id,amount,representative_id
            FROM representative_settlements WHERE status='paid'
              AND date(COALESCE(processed_at,created_at)) BETWEEN ? AND ?
        """, (start, end)).fetchall():
            rows.append((row["dt"], "representative_settlement", row["id"], str(row["representative_id"]), row["amount"], "outflow", ""))
        for row in conn.execute("""
            SELECT created_at dt,id,amount,representative_id
            FROM representative_finance_ledger WHERE entry_type='commission'
              AND date(created_at) BETWEEN ? AND ?
        """, (start, end)).fetchall():
            rows.append((row["dt"], "commission_accrual", row["id"], str(row["representative_id"]), row["amount"], "liability", "commission earned by representative"))
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["date", "type", "reference_id", "category", "amount_toman", "direction", "description"])
    for row in sorted(rows, key=lambda item: item[0]):
        writer.writerow(row)
    response = Response("\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8")
    response.headers["Content-Disposition"] = f'attachment; filename="amin-sales-finance-{start}-to-{end}.csv"'
    return response
