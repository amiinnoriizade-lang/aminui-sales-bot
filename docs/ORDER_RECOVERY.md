# راهنمای بازیابی امن سفارش‌های نامشخص / Safe recovery of uncertain orders

این راهنما فقط برای سفارش‌هایی است که وضعیت آن‌ها `provisioning_unknown` شده و خطای ثبت‌شده در دیتابیس صراحتاً خطای کمبود اعتبار ترافیک VPN-UI است. این روش یک بازیابی دستی است؛ پنل در حال حاضر دکمه خودکار برای آزادسازی این سفارش‌ها ندارد.

## چه زمانی مجاز است؟

همه شرط‌های زیر باید هم‌زمان برقرار باشند:

1. سفارش در دیتابیس ربات با وضعیت `provisioning_unknown` باشد.
2. خطای سفارش شامل پیام صریح کمبود اعتبار مانند `not enough traffic left on your balance` باشد.
3. اعتبار حساب **Reseller همان نماینده** در VPN-UI افزایش یافته باشد.
4. با ورود به VPN-UI از طریق همان حساب Reseller، در **همان Inbound سفارش**، نبودن کلاینت با نام کاربری سفارش بررسی شده باشد.
5. برای سفارش، هیچ ردیفی در جدول `accounts` وجود نداشته باشد و `panel_client_id` نیز خالی باشد.

اگر هرکدام از این موارد قابل تأیید نیست، ادامه ندهید. به‌خصوص اگر کلاینت در پنل وجود دارد یا نتیجه نوشتن API مبهم است، سفارش را به حالت قابل تأیید برنگردانید؛ ابتدا باید وضعیت پنل و دیتابیس توسط مدیر فنی تطبیق داده شود.

## مراحل بازیابی

1. از دیتابیس نسخه پشتیبان بگیرید.
2. سفارش و اطلاعات آن را از دیتابیس بررسی کنید؛ شناسه سفارش، نماینده، پروتکل، نام کاربری و Inbound را با هم تطبیق دهید.
3. اعتبار Reseller را افزایش دهید.
4. در همان Inbound و با همان حساب Reseller نبودن کلاینت را بررسی کنید.
5. فقط پس از تأیید تمام شرط‌های بالا، دستور زیر را روی **سرور ربات** اجرا کنید. مقدار `ORDER_ID` را با شناسه همان سفارش جایگزین کنید:

```bash
cd /opt/aminui-sales-bot && ORDER_ID=11 python3 - <<'PY'
import os
import sqlite3

order_id = int(os.environ["ORDER_ID"])
db = sqlite3.connect("data/bot.sqlite3")
try:
    db.execute("BEGIN IMMEDIATE")
    cur = db.execute("""
        UPDATE orders
        SET status='review',
            error=NULL,
            updated_at=CURRENT_TIMESTAMP
        WHERE id=?
          AND status='provisioning_unknown'
          AND error LIKE '%not enough traffic left on your balance%'
          AND panel_client_id IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM accounts WHERE order_id=?
          )
    """, (order_id, order_id))
    db.commit()
    if cur.rowcount == 1:
        print(f"OK: order #{order_id} returned to review.")
    else:
        print("STOP: safety conditions did not match; no order was changed.")
finally:
    db.close()
PY
```

این دستور فقط همان سفارش را در صورت برقرار بودن تمام شرط‌ها تغییر می‌دهد. اگر پیام `STOP` دیدید، شرط‌ها را دور نزنید و دستور را با تغییر دستی وضعیت تکرار نکنید.

6. پس از پیام `OK`، از پنل مدیر ربات **همان سفارش قبلی** را تأیید کنید. سفارش جدید نسازید.
7. نتیجه را در VPN-UI و سپس در صفحه اشتراک‌های ربات بررسی کنید؛ باید یک کلاینت و یک رکورد محلی برای همان سفارش وجود داشته باشد.

## موارد ممنوع

- تأیید مجدد مستقیم سفارش `provisioning_unknown` بدون بررسی پنل.
- ساخت سفارش جدید برای جبران سفارش قبلی، پیش از تعیین تکلیف آن.
- اجرای دستور برای خطاهایی غیر از کمبود صریح اعتبار.
- آزادسازی سفارش وقتی کلاینت وجود دارد، `panel_client_id` پر است، یا نتیجه API نامشخص باقی مانده است.
- اجرای این دستور روی سرور VPN-UI؛ دیتابیس موردنظر روی سرور ربات است.

## English summary

This is a manual recovery procedure for a narrowly defined case: VPN-UI explicitly rejected a representative's create-client request due to insufficient reseller traffic balance. After topping up the same reseller, verify that the client is absent in the exact inbound using that reseller account. Then the guarded SQL update may return only that order from `provisioning_unknown` to `review`, provided no local account row exists and `panel_client_id` is null. Re-approve the original order; do not create a replacement order. Never use this procedure for ambiguous API outcomes or any other error.
