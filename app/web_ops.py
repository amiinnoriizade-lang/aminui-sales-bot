import asyncio
import logging
from html import escape
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BufferedInputFile

from .config import load_config
from .db import (
    claim_order, connect, finish_order, finish_renewal, finish_topup, get_order,
    mark_order_unknown, release_order_for_retry,
)
from .security import SecretBox
from .representative_bots import representative_bot_for
from .service import (
    create_panel_account, render_connection, renew_panel_account, topup_panel_account,
    validate_openvpn_transport, get_connection_details,
)
from .protocols import IDENTITY_FIELD
from .vpnui import VPNUIClient
from .representative_panel import panel_for_representative


async def _approve_order_async(order_id):
    cfg = load_config()
    box = SecretBox(cfg.encryption_key)
    panel = VPNUIClient(cfg.panel_base_url, cfg.panel_username,
                        cfg.panel_password, cfg.verify_tls, cfg.dry_run)
    bot = Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        if cfg.dry_run:
            raise RuntimeError("ساخت واقعی به دلیل DRY_RUN متوقف شد.")
        order = await get_order(cfg.database_path, order_id)
        if not order:
            raise ValueError("سفارش پیدا نشد.")
        if order["representative_id"] is not None:
            dedicated_bot = representative_bot_for(cfg.database_path, cfg.encryption_key, int(order["representative_id"]))
            if dedicated_bot is not None:
                await bot.session.close()
                bot = dedicated_bot
        # Renewals always return to the exact source panel recorded on the account.
        if order["renewal_account_id"]:
            async with connect(cfg.database_path) as db:
                source_account = await (await db.execute(
                    "SELECT * FROM accounts WHERE id=? AND telegram_id=?",
                    (order["renewal_account_id"], order["telegram_id"])
                )).fetchone()
            if not source_account:
                raise ValueError("حساب مقصد تمدید پیدا نشد.")
            if source_account["representative_id"] is None:
                from .multi_vpnui import panel_client
                await panel.close()
                panel = panel_client(cfg, panel_id=source_account["panel_id"])
            order_panel_id = source_account["panel_id"]
        else:
            from .multi_vpnui import panel_client
            await panel.close()
            panel = panel_client(cfg, inbound_id=int(order["inbound_id"]))
            order_panel_id = None
            # Record panel ownership before any remote write; legacy panel remains NULL.
            async with connect(cfg.database_path) as db:
                for candidate in await (await db.execute(
                    "SELECT id,inbound_ids_json FROM vpnui_panels WHERE enabled=1"
                )).fetchall():
                    import json
                    if int(order["inbound_id"]) in set(json.loads(candidate["inbound_ids_json"] or "[]")):
                        order_panel_id = int(candidate["id"])
                        break
                await db.execute("UPDATE orders SET panel_id=? WHERE id=?", (order_panel_id, int(order_id)))
                await db.commit()
        if order["representative_id"] is not None:
            await panel.close()
            panel = panel_for_representative(cfg, int(order["representative_id"]))
            await panel.reseller_balance()
        async with connect(cfg.database_path) as db:
            crypto_payment = await (await db.execute(
                "SELECT status FROM representative_crypto_payments WHERE order_id=?",
                (int(order_id),),
            )).fetchone()
        if crypto_payment and crypto_payment["status"] != "verified":
            raise ValueError("پرداخت رمزارزی هنوز تأیید زنجیره‌ای معتبر ندارد.")
        if not await claim_order(cfg.database_path, order_id):
            raise ValueError("این سفارش قبلاً بررسی شده یا در وضعیت بررسی نیست.")
        order = await get_order(cfg.database_path, order_id)
        if not order:
            raise ValueError("سفارش پیدا نشد.")
        write_started = False
        profile = None
        filename = None
        file_content = None
        existing = None
        made = None
        delivery_note = ""
        try:
            if order["renewal_account_id"]:
                async with connect(cfg.database_path) as db:
                    existing = await (await db.execute(
                        "SELECT * FROM accounts WHERE id=? AND telegram_id=?",
                        (order["renewal_account_id"], order["telegram_id"])
                    )).fetchone()
                if not existing:
                    raise ValueError("حساب مقصد تمدید پیدا نشد.")
                inbound = await panel.get_inbound(existing["inbound_id"])
                if existing["protocol"] != "openvpn":
                    render_connection(cfg, existing["protocol"], inbound,
                                      existing["username"], "PREFLIGHT")
                else:
                    validate_openvpn_transport(inbound, existing["transport"])
                    profile = await panel.download_openvpn_profile(
                        existing["inbound_id"], existing["transport"])
                if order["order_type"] == "topup":
                    # Resolve delivery details before the remote quota write so a
                    # formatting/download error cannot happen after the order is paid.
                    connection, filename, file_content = await get_connection_details(
                        panel, cfg, existing["protocol"], inbound, existing["username"],
                        box.dec(existing["credential_enc"]), existing["panel_identity"],
                        existing["transport"])
                    write_started = True
                    new_volume = await topup_panel_account(
                        panel, existing, order["topup_gb"])
                    await finish_topup(
                        cfg.database_path, order_id, existing["id"], order["topup_gb"])
                    expiry = int(existing["expiry_ms"] or 0)
                    delivery_note = f"\nحجم جدید: {new_volume} GB"
                else:
                    write_started = True
                    expiry = await renew_panel_account(
                        panel, existing, order["months"], order["volume_gb"])
                    connection, filename, file_content = await get_connection_details(
                        panel, cfg, existing["protocol"], inbound, existing["username"],
                        box.dec(existing["credential_enc"]), existing["panel_identity"],
                        existing["transport"])
                    await finish_renewal(cfg.database_path, order_id, existing["id"],
                                         expiry, order["volume_gb"])
                    delivery_note = ""
                credential = box.dec(existing["credential_enc"])
                transport = existing["transport"]
                username = existing["username"]
            else:
                inbound = await panel.get_inbound(order["inbound_id"])
                if order["protocol"] != "openvpn":
                    render_connection(cfg, order["protocol"], inbound,
                                      order["username"], "PREFLIGHT")
                else:
                    validate_openvpn_transport(inbound, order["transport"])
                    profile = await panel.download_openvpn_profile(
                        order["inbound_id"], order["transport"])
                write_started = True
                made = await create_panel_account(
                    panel, cfg, order["protocol"], order["inbound_id"],
                    order["username"], order["telegram_id"], order["volume_gb"],
                    order["months"], transport=order["transport"], inbound_obj=inbound)
                connection, filename, file_content = await get_connection_details(
                    panel, cfg, order["protocol"], inbound, order["username"],
                    made["credential"], made["identity"], order["transport"])
                values = (
                    order["telegram_id"], order["username"], order["protocol"],
                    order["inbound_id"], made["identity"], box.enc(made["credential"]),
                    made["email"], order["volume_gb"], made["expiry_ms"], "active",
                    order_id, order["transport"])
                await finish_order(cfg.database_path, order_id, made["identity"], values)
                credential = made["credential"]
                transport = order["transport"]
                username = order["username"]
        except Exception as exc:
            if write_started:
                await mark_order_unknown(cfg.database_path, order_id, str(exc))
                logging.exception("web approval provisioning outcome unknown: order %s", order_id)
                raise RuntimeError(
                    "نتیجه عملیات پنل نامشخص است؛ سفارش قفل شد و نباید دوباره تأیید شود. "
                    "ابتدا وجود حساب را در پنل VPN بررسی کنید.") from exc
            await release_order_for_retry(cfg.database_path, order_id, str(exc))
            raise

        try:
            if file_content is not None:
                await bot.send_document(
                    order["telegram_id"],
                    BufferedInputFile(file_content, filename=filename or f"{username}-config.txt"),
                    caption=(f"پرداخت سفارش #{order_id} تأیید شد.{delivery_note}\n"
                             f"نام کاربری: <code>{username}</code>"))
            else:
                await bot.send_message(
                    order["telegram_id"],
                    f"پرداخت سفارش #{order_id} تأیید شد.{delivery_note}\n{escape(connection)}",
                    disable_web_page_preview=True)
        except Exception:
            logging.exception("VPN account saved but Telegram delivery failed: %s", order_id)
            return "اکانت در پنل ساخته و ثبت شد، اما ارسال تلگرام ناموفق بود. اطلاعات حساب را از بخش اشتراک‌ها بررسی کنید."
        return "پرداخت تأیید شد؛ حجم به اکانت قبلی اضافه شد و تاریخ انقضا تغییر نکرد." if order["order_type"] == "topup" else "پرداخت تأیید شد؛ اکانت VPN ساخته/تمدید و برای مشتری ارسال شد."
    finally:
        await panel.close()
        await bot.session.close()


async def _reject_order_async(order_id):
    cfg = load_config()
    async with connect(cfg.database_path) as db:
        order_owner = await (await db.execute("SELECT representative_id FROM orders WHERE id=?", (int(order_id),))).fetchone()
        star_payment = await (await db.execute(
            "SELECT status FROM telegram_star_payments WHERE order_id=?", (int(order_id),)
        )).fetchone()
        if star_payment and star_payment["status"] == "paid":
            raise ValueError(
                "این سفارش با Telegram Stars پرداخت شده است؛ رد عادی مجاز نیست. "
                "برای استرداد امن، از منوی سفارش‌های ربات و گزینه استرداد Stars استفاده کنید."
            )
        cur = await db.execute(
            "UPDATE orders SET status='rejected',updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND status='review'", (order_id,))
        await db.execute(
            "UPDATE promotion_redemptions SET status='released' WHERE order_id=? AND status='reserved'",
            (order_id,))
        await db.execute(
            """UPDATE representative_crypto_payments SET status='rejected',
            updated_at=CURRENT_TIMESTAMP WHERE order_id=? AND status IN ('submitted','verified')""",
            (order_id,))
        await db.execute(
            "UPDATE sales_automation_jobs SET status='cancelled',updated_at=CURRENT_TIMESTAMP "
            "WHERE order_id=? AND status IN ('pending','sending')", (order_id,))
        await db.commit()
    if cur.rowcount != 1:
        raise ValueError("فقط سفارش‌های در انتظار بررسی قابل رد هستند.")
    bot = Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    if order_owner and order_owner["representative_id"] is not None:
        dedicated_bot = representative_bot_for(cfg.database_path, cfg.encryption_key, int(order_owner["representative_id"]))
        if dedicated_bot is not None:
            await bot.session.close()
            bot = dedicated_bot
    try:
        await bot.send_message(order_user_id(cfg.database_path, order_id),
                               f"رسید سفارش #{order_id} رد شد. برای پیگیری با پشتیبانی تماس بگیرید.")
    finally:
        await bot.session.close()
    return "رسید رد شد و به مشتری اطلاع داده شد."


def order_user_id(path, order_id):
    import sqlite3
    with sqlite3.connect(path) as db:
        row = db.execute("SELECT telegram_id FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        raise ValueError("سفارش پیدا نشد.")
    return int(row[0])


async def _account_action_async(account_id, action):
    cfg = load_config()
    panel = VPNUIClient(cfg.panel_base_url, cfg.panel_username,
                        cfg.panel_password, cfg.verify_tls, cfg.dry_run)
    try:
        async with connect(cfg.database_path) as db:
            account = await (await db.execute(
                "SELECT * FROM accounts WHERE id=?", (account_id,))).fetchone()
        if not account:
            raise ValueError("حساب پیدا نشد.")
        if account["representative_id"] is None:
            from .multi_vpnui import panel_client
            await panel.close()
            panel = panel_client(cfg, panel_id=account["panel_id"])
        if account["representative_id"] is not None:
            await panel.close()
            panel = panel_for_representative(cfg, int(account["representative_id"]))
            await panel.reseller_balance()
        if account["status"] == "deleted":
            raise ValueError("این حساب قبلاً حذف شده است.")
        if action == "delete":
            result = await panel.delete_client(account["inbound_id"],
                                                account["panel_identity"])
            new_status = "deleted"
        elif action in ("enable", "disable"):
            inbound = await panel.get_inbound(account["inbound_id"])
            settings = inbound.get("settings", {})
            if isinstance(settings, str):
                import json
                settings = json.loads(settings)
            clients = settings.get("clients", []) if isinstance(settings, dict) else []
            key = IDENTITY_FIELD.get(str(account["protocol"]).lower())
            if not key:
                raise ValueError("فیلد هویت این پروتکل شناخته‌شده نیست.")
            match = next((x for x in clients
                          if str(x.get(key)) == str(account["panel_identity"])), None)
            if match is None:
                raise ValueError("کلاینت در Inbound پنل پیدا نشد؛ وضعیت دیتابیس تغییر نکرد.")
            enabled = action == "enable"
            match["enable"] = enabled
            result = await panel.update_client(account["inbound_id"],
                                               account["panel_identity"], match)
            new_status = "active" if enabled else "disabled"
        else:
            raise ValueError("عملیات نامعتبر است.")
        if not isinstance(result, dict) or result.get("success") is False or result.get("dry_run"):
            raise RuntimeError("پنل عملیات را تأیید نکرد؛ وضعیت دیتابیس تغییر نکرد.")
        async with connect(cfg.database_path) as db:
            await db.execute("UPDATE accounts SET status=? WHERE id=?",
                             (new_status, account_id))
            await db.commit()
        return "عملیات در پنل VPN و دیتابیس با موفقیت انجام شد."
    finally:
        await panel.close()


def run_approve_order(order_id):
    return asyncio.run(_approve_order_async(order_id))


def run_reject_order(order_id):
    return asyncio.run(_reject_order_async(order_id))


def run_account_action(account_id, action):
    return asyncio.run(_account_action_async(account_id, action))
