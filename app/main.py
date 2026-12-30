import asyncio,logging,os,shutil
from aiogram import Bot,Dispatcher,F
from aiogram.filters import CommandStart,Command
from aiogram.types import Message,CallbackQuery,InlineKeyboardMarkup,InlineKeyboardButton,BufferedInputFile
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.state import State,StatesGroup
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from html import escape
from .config import load_config
from .db import *
from .user_analytics import UserActivityMiddleware, user_activity_stats
from .traffic_topups import create_topup_order, topup_price_per_gb
from .vpnui import VPNUIClient,VPNUIError
from .security import SecretBox,valid_username
from .service import create_panel_account,render_connection,add_months_ms,gb_bytes,renew_panel_account,validate_openvpn_transport,get_connection_details
from .protocols import SUPPORTED_PROTOCOLS, normalize_protocol
from .representative_panel import list_representative_inbounds
from .sales_automation import run_sales_reminder_cycle
from .renewals import run_renewal_reminder_cycle
from .quota_alerts import run_quota_alert_cycle
from .order_labels import order_display_label, protocol_display_label, volume_display_label, persian_number, volume_service_button_label, plan_name_without_duration
from .telegram_representatives import (representative_for_telegram, permission_enabled, dashboard as representative_dashboard, representative_orders, representative_order_receipt, representative_customers, representative_accounts, representative_finances, representative_performance, representative_prices, set_representative_markup, set_representative_price_rule, create_settlement_request, pending_settlements, review_settlement, link_representative_telegram, representative_list, submit_representative_application, review_representative_application, representative_application_plans, consume_representative_telegram_token)
from .telegram_admin import (customer_search, customer_profile, customer_add_note, customer_add_tags, customer_remove_tag, promotions_list, promotion_create, promotion_toggle, support_list, support_detail, support_update, support_save_reply)
from .telegram_finance import (finance_summary, finance_add_expense, finance_add_adjustment, reconciliation_list, reconciliation_update, reconciliation_receipt)
from .host_metrics import get_host_metrics
from .system_health import collect_system_health, create_automatic_backup
from .branding import validate_brand_name, validate_brand_tagline, validate_hex_color, validate_public_url, encode_brand_logo
from .telegram_ops import parse_renewal_days, parse_sales_reminder_hours, validate_sales_reminder_template
from .telegram_staff import staff_for_telegram, staff_permissions, staff_has_permission, staff_list, link_staff_telegram, unlink_staff_telegram
from .telegram_menu import MAIN_MENU_BUTTON, persistent_menu_kb
from .representative_crypto import quote_crypto, verify_method_transaction
from .web_ops import _approve_order_async
from .representative_bots import load_bots, representative_for_bot, representative_referral_link, BotProxy, BotContextMiddleware
from .tenant_gateways import save_tenant_gateway_config, get_tenant_gateway_config, list_tenant_gateway_configs, create_tenant_checkout_link, initialize_tenant_gateway_storage
from .catalog_order import set_catalog_item_order
logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
class Flow(StatesGroup): rep_contract_plan_form=State(); rep_application=State(); rep_application_quantity=State(); rep_volume=State(); username=State(); coupon=State(); payment_choice=State(); crypto_txid=State(); receipt=State(); support=State(); support_reply=State(); price=State(); broadcast=State(); card_number=State(); cardholder=State(); payment_text=State(); plan_price=State(); static_plan_volume=State(); static_plan_months=State(); static_plan_price=State(); static_plan_description=State(); plan_description=State(); static_plan_transport=State(); volume=State(); svc_months=State(); svc_rate=State(); svc_min=State(); svc_max=State(); svc_description=State(); welcome_text=State(); svc_edit_months=State(); svc_edit_rate=State(); svc_edit_min=State(); svc_edit_max=State(); svc_edit_discount_from=State(); svc_edit_discount_rate=State(); svc_edit_description=State(); svc_transport=State(); rep_settlement_amount=State(); rep_price_markup=State(); rep_price_rule=State(); rep_link_telegram=State(); rep_plan_name=State(); rep_plan_fixed_volume=State(); rep_plan_min=State(); rep_plan_max=State(); rep_plan_months=State(); rep_plan_price=State(); rep_plan_description=State(); crm_search=State(); crm_note=State(); crm_tags=State(); promotion_create=State(); referral_reward=State(); support_reply_admin=State(); finance_expense=State(); finance_adjustment=State(); renewal_days=State(); automation_hours=State(); automation_template=State(); staff_link_telegram=State(); brand_name=State(); brand_tagline=State(); brand_primary=State(); brand_secondary=State(); brand_public_url=State(); brand_logo=State(); rep_brand_name=State(); topup_gb=State(); topup_price=State(); catalog_order=State()
def kb(rows): return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t,callback_data=d) for t,d in r] for r in rows])

async def main():
 cfg=load_config(); await init_db(cfg.database_path,cfg.default_plans,{'vless':cfg.vless_inbound,'l2tp':cfg.l2tp_inbound}); await asyncio.to_thread(initialize_tenant_gateway_storage,cfg.database_path); box=SecretBox(cfg.encryption_key)
 main_bot=Bot(cfg.bot_token,default=DefaultBotProperties(parse_mode=ParseMode.HTML)); dp=Dispatcher(storage=MemoryStorage())
 rep_bot_entries=await load_bots(cfg.database_path,cfg.encryption_key,main_bot.id)
 rep_bots=[entry[1] for entry in rep_bot_entries]
 rep_bot_map={entry[0]:entry[1] for entry in rep_bot_entries}
 bot=BotProxy(main_bot,cfg.database_path,rep_bot_map,cfg.admin_ids)
 dp.update.outer_middleware(BotContextMiddleware())
 dp.message.outer_middleware(UserActivityMiddleware(cfg.database_path))
 dp.callback_query.outer_middleware(UserActivityMiddleware(cfg.database_path))
 panel=VPNUIClient(cfg.panel_base_url,cfg.panel_username,cfg.panel_password,cfg.verify_tls,cfg.dry_run)
 def admin(uid): return uid in cfg.admin_ids
 async def bot_permission(uid, permission):
  if admin(uid): return True
  return await asyncio.to_thread(staff_has_permission,cfg.database_path,uid,permission)

 def inbound(protocol):
  if protocol == 'vless': return cfg.vless_inbound
  if protocol == 'l2tp': return cfg.l2tp_inbound
  if protocol == 'openvpn': return 0
  raise ValueError('پروتکل پشتیبانی نمی‌شود.')
 async def main_menu_rows(uid:int):
  rows=[[('🛍 خرید سرویس','catalog')],[('🧪 اکانت تست یک‌روزه','trial')],[('👤 سرویس‌های من','account')],[('🌐 پنل مشتری من','customerportal')],[('🎁 دعوت دوستان و پاداش','referral')],[('🧾 سفارش‌های من','myorders')],[('☎️ پشتیبانی','support')]]
  if not await asyncio.to_thread(representative_for_telegram,cfg.database_path,uid): rows.append([('🏢 درخواست نمایندگی','repapp:request')])
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,uid)
  if rep: rows.append([('🏢 پنل نماینده','repbot:home')])
  staff=await asyncio.to_thread(staff_for_telegram,cfg.database_path,uid)
  if staff: rows.append([('👨‍💻 پنل اپراتور','tgstaff:home')])
  if admin(uid): rows.append([('⚙️ مدیریت ربات','admin:home')])
  return rows

 @dp.message(F.text.startswith('/importaccount'))
 async def import_existing_account_command(m:Message):
  parts=(m.text or '').strip().split()
  if len(parts)!=4 or not parts[1].isdigit() or not parts[3].isdigit():
   return await m.answer('قالب دستور:\n/importaccount INBOUND_ID EMAIL TELEGRAM_ID\nابتدا مشتری باید ربات را Start کرده باشد.')
  actor=int(m.from_user.id)
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,actor)
  rep_id=None
  client=None
  try:
   from .account_linking import import_existing_panel_account
   from .multi_vpnui import panel_client, list_panels
   if admin(actor):
    iid=int(parts[1])
    panel_id=None
    for item in list_panels(cfg.database_path):
     try:
      if iid in {int(x) for x in __import__('json').loads(item.get('inbound_ids_json') or '[]')}:
       panel_id=int(item['id']); break
     except (TypeError,ValueError):
      continue
    client=panel_client(cfg,inbound_id=iid)
   else:
    if not rep or not permission_enabled(rep,'accounts.manage'):
     return await m.answer('دسترسی واردکردن حساب ندارید.')
    from .representative_panel import panel_for_representative
    rep_id=int(rep['id']); panel_id=None
    client=panel_for_representative(cfg,rep_id)
   result=await import_existing_panel_account(
    cfg.database_path,client,box,int(parts[1]),parts[2],int(parts[3]),
    representative_id=rep_id,panel_id=panel_id)
   await m.answer(result)
  except Exception as exc:
   logging.exception('legacy VPN-UI account import failed')
   await m.answer('واردکردن حساب ناموفق بود: '+escape(str(exc)[:250]))
  finally:
   if client:
    try: await client.close()
    except Exception: pass

 @dp.message(F.text.startswith('/linkaccount'))
 async def link_existing_account_command(m:Message):
  parts=(m.text or '').strip().split()
  if len(parts)!=3 or not parts[1].isdigit():
   return await m.answer('قالب دستور:\n/linkaccount ACCOUNT_ID TELEGRAM_ID_OR_USERNAME\nبرای یوزرنیم می‌توانید @ را هم وارد کنید؛ مشتری باید اتصال را در ربات تأیید کند.')
  actor=int(m.from_user.id)
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,actor)
  bot_rep_id=await asyncio.to_thread(representative_for_bot,cfg.database_path,m.bot.id)
  rep_id=None
  if bot_rep_id:
   if not rep or int(rep['id'])!=int(bot_rep_id) or not permission_enabled(rep,'accounts.manage'):
    return await m.answer('فقط مدیر همین ربات نمایندگی با دسترسی مدیریت حساب می‌تواند اتصال انجام دهد.')
   rep_id=int(bot_rep_id)
  elif not admin(actor):
   if not rep or not permission_enabled(rep,'accounts.manage'):
    return await m.answer('دسترسی اتصال حساب ندارید.')
   rep_id=int(rep['id'])
  try:
   from .account_linking import link_existing_account, queue_pending_username_link
   target=parts[2].strip()
   if target.lstrip('@').isdigit():
    result=await asyncio.to_thread(link_existing_account,cfg.database_path,int(parts[1]),int(target),rep_id)
   else:
    result=await asyncio.to_thread(queue_pending_username_link,cfg.database_path,int(parts[1]),target,rep_id,str(actor))
   await m.answer(result)
  except Exception as exc:
   await m.answer('اتصال حساب انجام نشد: '+escape(str(exc)[:250]))

 @dp.message(CommandStart())
 async def start(m:Message):
  parts=(m.text or '').split(maxsplit=1)
  payload=parts[1].strip() if len(parts)>1 else ''
  if payload.startswith('repbind_'):
   try:
    linked=await asyncio.to_thread(consume_representative_telegram_token,cfg.database_path,payload[8:],m.from_user.id)
   except Exception as exc:
    logging.warning('representative Telegram deep-link binding rejected: %s',exc)
    return await m.answer(escape(str(exc)[:220]))
   if not linked:
    return await m.answer('لینک اتصال نامعتبر یا منقضی شده است. از مدیر نمایندگی لینک جدید بخواهید.')
   await m.answer(f"✅ حساب تلگرام شما به نمایندگی «{escape(linked['display_name'])}» متصل شد.\nبرای ورود به پنل نمایندگی دستور /rep را بزنید.")
   return
  referral_code=payload[4:] if payload.startswith('ref_') else None
  friend_code=payload[7:] if payload.startswith('friend_') else None
  await save_user(cfg.database_path,m.from_user,referral_code=referral_code,customer_referral_code=friend_code)
  assigned_rep=representative_for_bot(cfg.database_path,m.bot.id)
  if assigned_rep:
   async with connect(cfg.database_path) as customer_db:
    await customer_db.execute('UPDATE users SET representative_id=? WHERE telegram_id=?',(assigned_rep,m.from_user.id))
    await customer_db.commit()
  try:
   from .account_linking import pending_links_for_username
   pending_links=await asyncio.to_thread(pending_links_for_username,cfg.database_path,m.from_user.username or '')
   for pending_link in pending_links:
    await m.answer(
     '🔗 یک درخواست اتصال اکانت قدیمی برای شما ثبت شده است.\n'
     f"اکانت: <b>{escape(str(pending_link['account_username']))}</b>\n"
     'اگر این اکانت متعلق به شماست، اتصال را تأیید کنید.',
     reply_markup=kb([[('✅ تأیید اتصال اکانت','acctclaim:'+str(pending_link['id']))],
                      [('❌ این اکانت من نیست','acctclaim_no:'+str(pending_link['id']))]])
    )
  except Exception:
   logging.exception('pending Telegram account-link lookup failed')
  welcome=await get_setting(cfg.database_path,'welcome_message','سلام به فروشگاه ما خوش آمدید 🌹\n\nلطفاً پلن و حجم مورد نظر خود را انتخاب کنید.\n\nحداکثر ۱۰ دقیقه بعد از ارسال رسید، اکانت شما تحویل داده می‌شود. ✅')
  rep_brand=await get_user_representative(cfg.database_path,m.from_user.id)
  if rep_brand:
   brand_name=str(rep_brand['brand_name'] or rep_brand['display_name'] or '').strip()
   rep_welcome=str(rep_brand['welcome_message'] or '').strip()
   if brand_name: welcome='<b>'+escape(brand_name)+'</b>\n\n'+(escape(rep_welcome) if rep_welcome else escape(welcome))
  await m.answer(welcome if rep_brand else escape(welcome),reply_markup=persistent_menu_kb())
  await m.answer('📋 منوی اصلی خدمات:',reply_markup=kb(await main_menu_rows(m.from_user.id)))

 @dp.callback_query(F.data.startswith('acctclaim:'))
 async def confirm_pending_account_claim(c:CallbackQuery):
  await c.answer()
  try:
   pending_id=int(c.data.split(':',1)[1])
   from .account_linking import confirm_pending_username_link
   result=await asyncio.to_thread(
    confirm_pending_username_link,cfg.database_path,pending_id,c.from_user.id,c.from_user.username or ''
   )
   await c.message.edit_text('✅ '+escape(result))
  except Exception as exc:
   await c.message.answer('اتصال انجام نشد: '+escape(str(exc)[:240]))

 @dp.callback_query(F.data.startswith('acctclaim_no:'))
 async def reject_pending_account_claim(c:CallbackQuery):
  await c.answer('درخواست رد شد.')
  try:
   pending_id=int(c.data.split(':',1)[1])
   async with connect(cfg.database_path) as customer_db:
    await customer_db.execute(
     "UPDATE pending_account_links SET status='cancelled' WHERE id=? AND status='pending' AND username=? COLLATE NOCASE",
     (pending_id,c.from_user.username or '')
    )
    await customer_db.commit()
   await c.message.edit_text('درخواست اتصال رد شد. اگر اشتباه است با پشتیبانی تماس بگیرید.')
  except Exception:
   logging.exception('pending account-link rejection failed')

 @dp.callback_query(F.data=='repapp:request')
 async def representative_application_start(c:CallbackQuery,state):
  await c.answer()
  if await asyncio.to_thread(representative_for_telegram,cfg.database_path,c.from_user.id):
   return await c.message.answer('نمایندگی شما از قبل فعال است.')
  options=await asyncio.to_thread(representative_application_plans,cfg.database_path)
  if not options:
   return await c.message.answer('در حال حاضر مدیر هیچ پلن فعالی برای درخواست نمایندگی تعریف نکرده است.')
  buttons=[]
  for p in options:
   if p['plan_type']=='monthly':
    label=f"{p['name']} | نامحدود | {int(p['price']):,} تومان / {p['duration_months']} ماه"
   elif p['plan_type']=='per_account':
    label=f"{p['name']} | کاربری | هر اکانت {int(p['price_per_account']):,} تومان / {p['duration_months']} ماه"
   else:
    cap=f"تا {int(p['max_gb'])}GB" if int(p['max_gb'] or 0) else "بدون سقف"
    label=f"{p['name']} | حجمی {p['min_gb']}GB-{cap} | هر GB/ماه {int(p['price_per_gb_month']):,} تومان / {p['duration_months']} ماه"
   buttons.append([(label[:64],f"repcontract:{p['id']}")])
  await state.clear()
  await c.message.answer('نوع پنل نمایندگی موردنظر را انتخاب کنید:',reply_markup=kb(buttons))

 @dp.callback_query(F.data.startswith('repcontract:'))
 async def representative_application_choose_contract(c:CallbackQuery,state):
  await c.answer()
  try: plan_id=int(c.data.split(':',1)[1])
  except (TypeError,ValueError): return await c.message.answer('پلن انتخابی معتبر نیست.')
  options=await asyncio.to_thread(representative_application_plans,cfg.database_path)
  plan=next((x for x in options if int(x['id'])==plan_id),None)
  if not plan: return await c.message.answer('این پلن دیگر فعال نیست؛ درخواست را دوباره شروع کنید.')
  await state.update_data(rep_contract_plan_id=plan_id,rep_contract_plan_name=plan['name'],
   rep_contract_plan_type=plan['plan_type'],rep_contract_min=int(plan['min_accounts']),
   rep_contract_max=int(plan['max_accounts']),rep_contract_min_gb=int(plan['min_gb']),
   rep_contract_max_gb=int(plan['max_gb'] or 0),
   rep_contract_unit_price=int(plan['price'] if plan['plan_type']=='monthly' else (plan['price_per_account'] if plan['plan_type']=='per_account' else plan['price_per_gb_month'])),
   rep_contract_duration=int(plan['duration_months']))
  if plan['plan_type'] in ('per_account','volume'):
   await state.set_state(Flow.rep_application_quantity)
   if plan['plan_type']=='per_account':
    cap=f"حداکثر: {plan['max_accounts']}" if int(plan['max_accounts'] or 0) else "حداکثر: بدون سقف"
    prompt=f"تعداد اکانت موردنیاز را وارد کنید.\nحداقل: {plan['min_accounts']}\n{cap}\nقیمت هر اکانت: {int(plan['price_per_account']):,} تومان برای {plan['duration_months']} ماه."
   else:
    cap=f"حداکثر: {plan['max_gb']} GB" if int(plan['max_gb'] or 0) else "حداکثر: بدون سقف"
    prompt=f"حجم موردنیاز را به GB وارد کنید.\nحداقل: {plan['min_gb']} GB\n{cap}\nنرخ هر GB در ماه: {int(plan['price_per_gb_month']):,} تومان\nمدت: {plan['duration_months']} ماه."
   return await c.message.answer(prompt)
  await state.update_data(rep_contract_quantity=1)
  await state.set_state(Flow.rep_application)
  await c.message.answer('اطلاعات درخواست را در یک پیام با این قالب بفرستید:\nنام کامل | شماره تماس (اختیاری) | توضیحات (اختیاری)')

 @dp.message(Flow.rep_application_quantity)
 async def representative_application_quantity(m:Message,state):
  raw=(m.text or '').strip()
  if not raw.isdigit(): return await m.answer('تعداد را فقط به‌صورت عدد وارد کنید.')
  data=await state.get_data()
  quantity=int(raw)
  if data.get('rep_contract_plan_type')=='per_account' and (quantity<int(data.get('rep_contract_min',1)) or (int(data.get('rep_contract_max',0) or 0)>0 and quantity>int(data.get('rep_contract_max',0)))):
   return await m.answer(f"تعداد باید حداقل {data.get('rep_contract_min')} باشد"+(f" و حداکثر {data.get('rep_contract_max')}." if int(data.get('rep_contract_max',0) or 0)>0 else "؛ سقف ندارد."))
  if data.get('rep_contract_plan_type')=='volume':
   maximum=int(data.get('rep_contract_max_gb',0) or 0)
   if quantity<int(data.get('rep_contract_min_gb',1)) or (maximum and quantity>maximum):
    return await m.answer(f"حجم باید حداقل {data.get('rep_contract_min_gb')} GB باشد"+(f" و حداکثر {maximum} GB." if maximum else "."))
  await state.update_data(rep_contract_quantity=quantity)
  await state.set_state(Flow.rep_application)
  await m.answer('اطلاعات درخواست را در یک پیام با این قالب بفرستید:\nنام کامل | شماره تماس (اختیاری) | توضیحات (اختیاری)')

 @dp.message(Flow.rep_application)
 async def representative_application_submit(m:Message,state):
  parts=[x.strip() for x in (m.text or '').split('|',2)]
  if not parts or not parts[0]:
   return await m.answer('نام کامل را وارد کنید؛ قالب: نام کامل | شماره تماس | توضیحات')
  full_name=parts[0]
  contact=parts[1] if len(parts)>1 else ''
  note=parts[2] if len(parts)>2 else ''
  data=await state.get_data()
  plan_id=data.get('rep_contract_plan_id')
  quantity=int(data.get('rep_contract_quantity',1))
  try:
   application_id=await asyncio.to_thread(submit_representative_application,cfg.database_path,
    m.from_user.id,full_name,contact,note,plan_id,quantity)
  except Exception as exc:
   await state.clear()
   return await m.answer(escape(str(exc)[:250]))
  await state.clear()
  markup=kb([[('✅ تأیید درخواست',f'repapp:approve:{application_id}'),('❌ رد درخواست',f'repapp:reject:{application_id}')]])
  plan_label=data.get('rep_contract_plan_name','—')
  plan_type=('نامحدود ماهانه' if data.get('rep_contract_plan_type')=='monthly' else (f"کاربری · {quantity} اکانت" if data.get('rep_contract_plan_type')=='per_account' else f"حجمی · {quantity} GB"))
  contract_amount=int(data.get('rep_contract_unit_price',0))*(1 if data.get('rep_contract_plan_type')=='monthly' else quantity)*(int(data.get('rep_contract_duration',1)) if data.get('rep_contract_plan_type')=='volume' else 1)
  duration=int(data.get('rep_contract_duration',1))
  plan_cost=f" · مبلغ قرارداد {contract_amount:,} تومان / {duration} ماه" if data.get('rep_contract_plan_id') else ''
  caption=f'درخواست نمایندگی جدید #{application_id}\nنام: {escape(full_name)}\nشناسه تلگرام: {m.from_user.id}\nپلن انتخابی: {escape(str(plan_label))} · {plan_type}{plan_cost}\nتماس: {escape(contact or "—")}\nتوضیحات: {escape(note or "—")}\n\n⚠️ قبل از تأیید، دریافت مبلغ قرارداد را دستی بررسی کنید؛ تأیید درخواست باعث فعال شدن پلن می‌شود.'
  for aid in cfg.admin_ids:
   try: await bot.send_message(aid,caption,reply_markup=markup)
   except Exception: logging.exception('representative application notification failed')
  await m.answer('درخواست شما ثبت شد و برای مدیر ارسال شد. پس از بررسی و تأیید، قرارداد انتخابی فعال می‌شود.')

 @dp.callback_query(F.data.startswith('repapp:'))
 async def representative_application_review(c:CallbackQuery):
  parts=c.data.split(':')
  if len(parts)!=3 or parts[1] not in ('approve','reject'):
   return await c.answer('درخواست نامعتبر است.',show_alert=True)
  if not admin(c.from_user.id):
   return await c.answer('فقط مدیر می‌تواند درخواست نمایندگی را بررسی کند.',show_alert=True)
  try:
   result=await asyncio.to_thread(review_representative_application,cfg.database_path,int(parts[2]),parts[1]=='approve',str(c.from_user.id))
  except Exception as exc:
   return await c.answer(escape(str(exc)[:180]),show_alert=True)
  await c.answer('درخواست بررسی شد.')
  if parts[1]=='approve':
   creds=result['credentials']
   contract=creds.get('contract')
   contract_line=(f'\nپلن: {escape(contract["plan_name"])} · {contract["duration_months"]} ماه · '
    f'{contract["amount"]:,} تومان · انقضا: {escape(contract["expires_at"][:10])}'
    + (f' · ظرفیت {contract["quantity"]} اکانت' if contract["plan_type"]=="per_account" else (f' · حجم {contract["quantity"]} GB' if contract["plan_type"]=="volume" else ' · ساخت اکانت نامحدود')) ) if contract else ''
   message=(f'درخواست نمایندگی شما تأیید شد.\nنام کاربری پنل: <code>{escape(creds["username"])}</code>\n'
    f'رمز عبور موقت: <code>{escape(creds["password"])}</code>\nکد معرفی: <code>{escape(creds["referral_code"])}</code>'
    f'{contract_line}\nاین رمز را در جای امن نگه دارید و پس از ورود تغییر دهید.')
  else:
   message='درخواست نمایندگی شما توسط مدیر رد شد. برای اطلاعات بیشتر با پشتیبانی تماس بگیرید.'
  try: await bot.send_message(result['telegram_id'],message)
  except Exception: logging.exception('representative application result delivery failed')
  await c.message.edit_reply_markup(reply_markup=None)
  await c.message.answer('درخواست بررسی شد و نتیجه برای کاربر ارسال شد.')

 @dp.message(F.text == MAIN_MENU_BUTTON)
 async def reopen_main_menu(m:Message,state):
  await state.clear()
  await m.answer('📋 منوی اصلی خدمات:',reply_markup=kb(await main_menu_rows(m.from_user.id)))

 @dp.message(Command('paneltest'))
 async def paneltest(m:Message):
  if not admin(m.from_user.id): return
  try:
   rows=await panel.list_inbounds(); lines=[f"#{x.get('id')} {escape(str(x.get('protocol')))} {'فعال' if x.get('enable') else 'غیرفعال'}" for x in rows[:50]]
   await m.answer('اتصال موفق.\n'+'\n'.join(lines)+f'\nDRY_RUN={cfg.dry_run}')
  except Exception as e: await m.answer('خطا: '+escape(str(e)[:500]))
 @dp.callback_query(F.data=='catalog')
 async def catalog(c:CallbackQuery):
  await c.answer()
  representative_plans=await representative_catalog(cfg.database_path,c.from_user.id)
  if representative_plans is not None:
   rep_brand=await get_user_representative(cfg.database_path,c.from_user.id)
   brand_name=str((rep_brand['brand_name'] or rep_brand['display_name']) if rep_brand else 'فروشگاه نماینده').strip()
   rows=[]
   for p in representative_plans:
    if p['pricing_mode']=='per_gb':
     max_label=(f"از {persian_number(p['min_gb'])} تا {persian_number(p['max_gb'])} گیگ" if int(p['max_gb'] or 0)>0 else f"از {persian_number(p['min_gb'])} گیگ به بالا")
     label=f"{protocol_display_label(p['protocol'])} | {max_label} | هر گیگ {persian_number(format(int(p['price']), ','))} تومان"
    else:
     volume=('نامحدود' if int(p['volume_gb'])==0 else f"{volume_display_label(p['volume_gb'])}")
     label=f"{protocol_display_label(p['protocol'])} | {plan_name_without_duration(p['name'])} | {volume} | {persian_number(p['months'])} ماه | {persian_number(format(int(p['price']), ','))} تومان"
    rows.append([(label if p['pricing_mode']=='per_gb' else label[:64],f"repbuy:{p['id']}")])
   if not rows:
    return await c.message.answer('نماینده شما هنوز پلن اختصاصی فعالی تعریف نکرده است.')
   visible_descriptions=[p for p in representative_plans if int(p['show_description'] or 0)==1 and str(p.get('description') or '').strip()]
   if visible_descriptions:
    guide='📋 <b>توضیحات پلن‌ها</b>\n'+'\n\n'.join('• <b>'+escape(str(p['name']))+'</b>\n'+escape(str(p['description'])) for p in visible_descriptions)
    await c.message.answer(guide[:3900])
   return await c.message.answer('🛍 فروشگاه <b>'+escape(brand_name)+'</b>\nپلن‌های اختصاصی:',reply_markup=kb(rows))
  services=await dynamic_services(cfg.database_path)
  ps=await plans(cfg.database_path)
  rows=[]
  if services:
   rows.append([('── سرویس‌های انتخاب حجم ──','noop')])
   for x in services:
    label=volume_service_button_label(dict(x))
    rows.append([(label[:64],f"service:{x['code']}")])
  if ps:
   rows.append([('── پلن‌های آماده ──','noop')])
   for p in ps:
    vol='نامحدود' if p['volume_gb']==0 else f"{volume_display_label(p['volume_gb'])}"
    rows.append([(f"{protocol_display_label(p['protocol'])}{(' '+p['transport'].upper()) if p['protocol']=='openvpn' else ''} | {vol} | {persian_number(p['months'])} ماه | {p['price']:,} تومان",f"buy:{p['code']}")])
  if not rows: return await c.message.answer('فعلاً سرویسی تعریف نشده است.')
  guide=[]
  for svc in services:
   if int(svc['show_description'] or 0)!=1: continue
   description=str(svc['description'] or '').strip()
   if description:
    guide.append(f"• <b>{escape(protocol_display_label(svc['protocol']))}{(' '+escape(svc['transport'].upper())) if svc['protocol']=='openvpn' else ''} · سرویس حجمی · {persian_number(svc['months'])} ماه</b>\n{escape(description)}")
  for p in ps:
   if int(p['show_description'] or 0)!=1: continue
   description=str(p['description'] or '').strip()
   if not description: continue
   volume='نامحدود' if int(p['volume_gb'])==0 else f"{volume_display_label(p['volume_gb'])}"
   guide.append(f"• <b>{escape(protocol_display_label(p['protocol']))} · {escape(volume)} · {persian_number(p['months'])} ماه · {int(p['price']):,} تومان</b>\n{escape(description)}")
  if guide:
   header='📋 <b>توضیحات پلن‌ها و سرویس‌ها</b>\n\n'
   chunk=''
   for item in guide:
    if chunk and len(header)+len(chunk)+len(item)+3>3500:
     await c.message.answer(header+chunk)
     chunk=''
    chunk+=item+'\n\n'
   if chunk: await c.message.answer(header+chunk)
  await c.message.answer('سرویس موردنظر را انتخاب کنید:',reply_markup=kb(rows))
 @dp.callback_query(F.data.startswith('repbuy:'))
 async def buy_representative_plan(c:CallbackQuery,state):
  await c.answer()
  try: plan_id=int(c.data.split(':',1)[1])
  except (TypeError,ValueError): return await c.message.answer('پلن نامعتبر است.')
  catalog=await representative_catalog(cfg.database_path,c.from_user.id)
  plan=next((x for x in (catalog or []) if int(x['id'])==plan_id),None)
  if not plan: return await c.message.answer('این پلن دیگر در دسترس نیست.')
  await state.update_data(representative_plan_id=plan_id)
  if plan['pricing_mode']=='per_gb':
   await state.update_data(rep_volume_min=int(plan['min_gb']),rep_volume_max=int(plan['max_gb'] or 0))
   await state.set_state(Flow.rep_volume)
   cap=f"حداکثر: {plan['max_gb']} GB" if int(plan['max_gb'] or 0)>0 else "حداکثر: بدون سقف"
   return await c.message.answer(f"حجم موردنظر را انتخاب کنید؛ عدد گیگابایت را ارسال کنید.\nحداقل: {plan['min_gb']} گیگ\n{cap}\nقیمت هر گیگ در ماه: {int(plan['price']):,} تومان\nمدت: {persian_number(plan['months'])} ماه")
  await state.set_state(Flow.username)
  await c.message.answer('نام کاربری دلخواه خود را برای این پلن وارد کنید:')

 @dp.message(Flow.rep_volume)
 async def choose_representative_volume(m:Message,state):
  raw=(m.text or '').strip()
  if not raw.isdigit(): return await m.answer('حجم را فقط به‌صورت عدد صحیح وارد کنید.')
  data=await state.get_data()
  volume=int(raw)
  maximum=int(data.get('rep_volume_max',0) or 0)
  if volume<int(data.get('rep_volume_min',1)) or (maximum and volume>maximum) or volume>10**9:
   return await m.answer(f"حجم باید حداقل {data.get('rep_volume_min')} گیگ باشد"+(f" و حداکثر {maximum} گیگ." if maximum else "؛ سقف ندارد (حداکثر ورودی یک میلیارد GB)."))
  catalog=await representative_catalog(cfg.database_path,m.from_user.id)
  plan=next((x for x in (catalog or []) if int(x['id'])==int(data.get('representative_plan_id',0))),None)
  if not plan: await state.clear(); return await m.answer('پلن نماینده دیگر در دسترس نیست؛ دوباره خرید را شروع کنید.')
  amount=volume*int(plan['price'])*int(plan['months'])
  await state.update_data(rep_volume_gb=volume)
  await state.set_state(Flow.username)
  await m.answer(f"حجم انتخابی: {volume_display_label(volume)}\nمدت: {persian_number(plan['months'])} ماه\nنرخ هر گیگ در ماه: {int(plan['price']):,} تومان\nمبلغ نهایی: {amount:,} تومان\n\nحالا نام کاربری دلخواه را وارد کنید:")

 @dp.callback_query(F.data.startswith('service:'))
 async def choose_service(c:CallbackQuery,state):
  await c.answer(); code=c.data.split(':',1)[1]
  services=await dynamic_services(cfg.database_path)
  svc=next((x for x in services if x['code']==code),None)
  if not svc: return await c.message.answer('این سرویس در دسترس نیست.')
  await state.update_data(service_code=code)
  await state.set_state(Flow.volume)
  cap=f"حداکثر: {persian_number(svc['max_gb'])} گیگابایت" if int(svc['max_gb'] or 0)>0 else "حداکثر: بدون سقف"
  discount_from=int(svc['discount_from_gb'] or 0); discount_rate=int(svc['discount_rate'] or 0)
  tier_line=(f"نرخ تخفیفی از {persian_number(discount_from)} گیگ به بالا: {persian_number(format(discount_rate, ','))} تومان برای هر گیگ در ماه\\n" if discount_from>0 and discount_rate>0 else '')
  description_line=(f"\\n📝 توضیحات: {escape(str(svc['description'] or ''))}" if str(svc['description'] or '').strip() else '')
  await c.message.answer(f"📦 <b>سرویس حجمی {escape(protocol_display_label(svc['protocol']))}</b>\nاین پلن یک‌گیگابایتی ثابت نیست؛ حجم دلخواه خود را وارد کنید.\nحداقل حجم: {persian_number(svc['min_gb'])} گیگابایت\n{cap}\nنرخ پایه هر گیگابایت در هر ماه: {persian_number(format(int(svc['rate']), ','))} تومان\n{tier_line}مدت اشتراک: {persian_number(svc['months'])} ماه\nمبلغ نهایی = حجم انتخابی × نرخ هر گیگ × مدت اشتراک."+description_line)
 @dp.message(Flow.volume)
 async def choose_volume(m:Message,state):
  raw=(m.text or '').strip()
  if not raw.isdigit(): return await m.answer('لطفاً حجم را فقط به‌صورت عدد وارد کنید.')
  volume=int(raw); data=await state.get_data(); svcs=await dynamic_services(cfg.database_path)
  svc=next((x for x in svcs if x['code']==data.get('service_code')),None)
  if not svc: await state.clear(); return await m.answer('سرویس دیگر فعال نیست؛ دوباره خرید را شروع کنید.')
  if volume<svc['min_gb'] or (int(svc['max_gb'] or 0)>0 and volume>int(svc['max_gb'])) or volume>10**9: return await m.answer(f"حجم باید حداقل {svc['min_gb']} گیگ باشد"+(f" و حداکثر {svc['max_gb']} گیگ." if int(svc['max_gb'] or 0)>0 else "؛ سقف ندارد (حداکثر ورودی یک میلیارد GB)."))
  discount_from=int(svc['discount_from_gb'] or 0); discount_rate=int(svc['discount_rate'] or 0)
  effective_rate=discount_rate if discount_from>0 and discount_rate>0 and volume>=discount_from else int(svc['rate'])
  amount=volume*effective_rate*svc['months']
  await state.update_data(volume_gb=volume,estimated_amount=amount)
  await state.set_state(Flow.username)
  discount_line=(f"تخفیف حجمی اعمال شد؛ از {persian_number(discount_from)} گیگابایت به بالا.\\n" if effective_rate!=int(svc['rate']) else '')
  await m.answer(f"✅ جزئیات سفارش حجمی\nحجم انتخابی: {persian_number(volume)} گیگابایت\nمدت اشتراک: {persian_number(svc['months'])} ماه\nنرخ محاسبه‌شده هر گیگ در ماه: {persian_number(format(effective_rate, ','))} تومان\n{discount_line}مبلغ نهایی: <b>{persian_number(format(amount, ','))} تومان</b>\n\nحالا نام کاربری دلخواه را وارد کنید:")
 @dp.callback_query(F.data.startswith('buy:'))
 async def buy(c:CallbackQuery,state):
  await c.answer(); code=c.data[4:]; ps=await plans(cfg.database_path); p=next((x for x in ps if x['code']==code),None)
  if not p: return await c.message.answer('پلن معتبر نیست.')
  await state.update_data(plan=code); await state.set_state(Flow.username)
  description=str(p['description'] or '').strip()
  detail=(f'\n\n📝 توضیحات: {escape(description)}' if description else '')
  await c.message.answer(f"📦 <b>جزئیات پلن {escape(protocol_display_label(p['protocol']))}</b>\nپروتکل: {escape(protocol_display_label(p['protocol']))}\nحجم: {'نامحدود' if int(p['volume_gb'])==0 else volume_display_label(p['volume_gb'])}\nمدت: {persian_number(p['months'])} ماه\nقیمت: {int(p['price']):,} تومان"+detail+'\n\nاگر مشخصات این پلن مناسب دستگاه شماست، نام کاربری دلخواه را وارد کنید (۳ تا ۳۲ کاراکتر؛ حروف انگلیسی، عدد، نقطه، خط تیره یا زیرخط):')
 @dp.message(Flow.username)
 async def username(m:Message,state):
  name=m.text.strip() if m.text else ''
  if not valid_username(name): return await m.answer('نام کاربری معتبر نیست. دوباره وارد کنید.')
  await state.update_data(username=name)
  await state.set_state(Flow.coupon)
  await m.answer('اگر کد تخفیف دارید وارد کنید؛ در غیر این صورت «بدون کد» را ارسال کنید.')

 @dp.message(Flow.coupon)
 async def coupon(m:Message,state):
  code=(m.text or '').strip()
  if code.lower() in ('بدون کد','ندارم','skip','-','/skip'): code=''
  data=await state.get_data()
  name=data.get('username','')
  rep_context=None
  rep_payment=None
  rep_crypto_methods=[]
  rep_gateway_providers=[]
  try:
   rep_context=await get_user_representative(cfg.database_path,m.from_user.id)
   rep_payment=await representative_payment_method(cfg.database_path,m.from_user.id)
   if rep_context:
    async with connect(cfg.database_path) as db:
     rep_crypto_methods=[dict(x) for x in await (await db.execute(
      "SELECT * FROM representative_crypto_methods WHERE representative_id=? AND active=1 ORDER BY id DESC",
      (int(rep_context['id']),))).fetchall()]
     rep_gateway_providers=[str(x['provider']) for x in await (await db.execute(
      "SELECT provider FROM tenant_gateway_configs WHERE owner_type='representative' AND owner_id=? AND enabled=1 ORDER BY provider",
      (int(rep_context['id']),))).fetchall()]
    if not rep_payment and not rep_crypto_methods and not rep_gateway_providers:
     raise ValueError('نماینده شما هنوز روش پرداخت فعالی ثبت نکرده است؛ سفارش فعلاً قابل ثبت نیست.')
    async with connect(cfg.database_path) as db:
     quota_row=await (await db.execute("SELECT max_actual_usage_gb FROM representatives WHERE id=?",(int(rep_context['id']),))).fetchone()
     quota_accounts=await (await db.execute("SELECT panel_id,panel_identity FROM accounts WHERE representative_id=? AND status='active'",(int(rep_context['id']),))).fetchall()
    actual_limit=quota_row['max_actual_usage_gb'] if quota_row else None
    if actual_limit is not None and int(actual_limit or 0)>0:
     from .multi_vpnui import panel_client
     semaphore=asyncio.Semaphore(5)
     async def read_rep_usage(account):
      async with semaphore:
       client=panel_client(cfg,panel_id=account['panel_id'])
       try:
        traffic=await client.get_client_traffic(account['panel_identity'])
        return max(0,int(traffic.get('up') or 0))+max(0,int(traffic.get('down') or 0))
       finally:
        await client.close()
     usage_results=await asyncio.gather(*(read_rep_usage(a) for a in quota_accounts),return_exceptions=True)
     if any(isinstance(x,BaseException) for x in usage_results):
      raise ValueError('استعلام مصرف واقعی اکانت‌های نماینده ناموفق بود؛ برای جلوگیری از عبور از سقف، سفارش جدید ثبت نشد.')
     actual_used=sum(int(x) for x in usage_results)
     if actual_used >= int(actual_limit)*1024**3:
      raise ValueError('سقف مصرف واقعی نماینده تکمیل شده است؛ ثبت سفارش جدید ممکن نیست.')

   if data.get('representative_plan_id'):
    rep_plans=await representative_catalog(cfg.database_path,m.from_user.id)
    selected=next((x for x in (rep_plans or []) if int(x['id'])==int(data['representative_plan_id'])),None)
    if not selected: raise ValueError('پلن نماینده دیگر در دسترس نیست.')
    remote=await panel.existing_usernames([int(selected['inbound_id'])])
    if name.casefold() in remote:
     return await m.answer('این نام در پنل استفاده شده؛ نام دیگری انتخاب کنید.')
    oid,plan=await add_representative_plan_order(cfg.database_path,m.from_user.id,
     int(data['representative_plan_id']),name,code or None,
     int(data['rep_volume_gb']) if data.get('rep_volume_gb') is not None else None)
   elif data.get('service_code'):
    svc=next((x for x in await dynamic_services(cfg.database_path) if x['code']==data['service_code']),None)
    if not svc: raise ValueError('سرویس پیدا نشد')
    iid=int(svc['inbound_id'] or inbound(svc['protocol'])); remote=await panel.existing_usernames([iid])
    if name.casefold() in remote: return await m.answer('این نام در پنل استفاده شده؛ نام دیگری انتخاب کنید.')
    oid,plan=await add_custom_order(cfg.database_path,m.from_user.id,data['service_code'],int(data['volume_gb']),name,iid,code or None,representative_id=representative_for_bot(cfg.database_path,m.bot.id))
   else:
    ps=await plans(cfg.database_path); p=next((x for x in ps if x['code']==data.get('plan')),None)
    if not p: await state.clear(); return await m.answer('پلن منقضی شده؛ دوباره از فروشگاه انتخاب کنید.')
    iid=int(p['inbound_id'] or inbound(p['protocol'])); remote=await panel.existing_usernames([iid])
    if name.casefold() in remote: return await m.answer('این نام در پنل استفاده شده؛ نام دیگری انتخاب کنید.')
    oid,plan=await add_order(cfg.database_path,m.from_user.id,p['code'],name,iid,code or None)
  except Exception as e:
   return await m.answer('ثبت سفارش انجام نشد: '+escape(str(e)[:250])+'\nاگر کد تخفیف اشتباه است، کد صحیح یا «بدون کد» را وارد کنید.')
  discount=int(plan.get('discount_amount') or 0)
  discount_line=(f'\nتخفیف اعمال‌شده: <b>{discount:,} تومان</b>' if discount else '')
  await state.update_data(order_id=oid)
  if rep_context:
   choices=[]
   if rep_payment:
    choices.append([('💳 کارت‌به‌کارت',f'reppay:card:{oid}')])
   for method in rep_crypto_methods:
    choices.append([(f'₿ {method["asset"]} · {method["network"]}',f'reppay:crypto:{oid}:{method["id"]}')])
   gateway_labels={'idpay':'آیدی‌پی','payping':'پی‌پینگ','nextpay':'نکست‌پی','vandar':'وند‌ار'}
   for provider in rep_gateway_providers:
    choices.append([(f'🏦 پرداخت آنلاین · {gateway_labels.get(provider,provider)}',f'reppay:gateway:{oid}:{provider}')])
   await state.set_state(Flow.payment_choice)
   return await m.answer(
    f'سفارش #{oid} ثبت شد.\nپروتکل: {protocol_display_label(plan["protocol"])}\n'
    f'حجم: {volume_display_label(plan["volume_gb"])} | مدت: {plan["months"]} ماه\n'
    f'مبلغ قابل پرداخت: <b>{plan["price"]:,} تومان</b>{discount_line}\n\n'
    'روش پرداخت را انتخاب کنید:', reply_markup=kb(choices))
  card_number=await get_setting(cfg.database_path,'card_number',cfg.card_number)
  cardholder=await get_setting(cfg.database_path,'cardholder_name',cfg.cardholder_name)
  paytext=await get_setting(cfg.database_path,'payment_instructions',cfg.payment_instructions)
  digits=''.join(ch for ch in str(card_number) if ch.isdigit())
  async with connect(cfg.database_path) as db:
   manager_gateway_providers=[str(x['provider']) for x in await (await db.execute(
    "SELECT provider FROM tenant_gateway_configs WHERE owner_type='manager' AND owner_id=0 AND enabled=1 ORDER BY provider")).fetchall()]
  choices=[]
  if len(digits)==16 and str(cardholder).strip():
   choices.append([('💳 کارت‌به‌کارت',f'paymethod:card:{oid}')])
  gateway_labels={'idpay':'آیدی‌پی','payping':'پی‌پینگ','nextpay':'نکست‌پی','vandar':'وند‌ار'}
  for provider in manager_gateway_providers:
   choices.append([(f'🏦 پرداخت آنلاین · {gateway_labels.get(provider,provider)}',f'paygateway:{oid}:{provider}')])
  if not choices:
   await state.clear()
   return await m.answer('پرداخت فعلاً آماده نیست؛ مدیر باید کارت یا حداقل یک درگاه بانکی فعال کند.')
  await state.set_state(Flow.payment_choice)
  await m.answer(f'سفارش #{oid} ثبت شد.\nپروتکل: {protocol_display_label(plan["protocol"])}\nحجم: {volume_display_label(plan["volume_gb"])} | مدت: {plan["months"]} ماه\nمبلغ قابل پرداخت: <b>{plan["price"]:,} تومان</b>{discount_line}\n\nروش پرداخت را انتخاب کنید:',reply_markup=kb(choices))

 @dp.callback_query(F.data.startswith('paymethod:'))
 async def manager_payment_method_choice(c:CallbackQuery,state):
  parts=c.data.split(':')
  try:
   if len(parts)!=3 or parts[1]!='card': return await c.answer('روش پرداخت نامعتبر است.',show_alert=True)
   oid=int(parts[2]); order=await get_order(cfg.database_path,oid)
   if not order or int(order['telegram_id'])!=int(c.from_user.id) or order['status']!='awaiting_receipt' or order['representative_id']:
    return await c.answer('این سفارش دیگر در انتظار پرداخت مدیر نیست.',show_alert=True)
   card=await get_setting(cfg.database_path,'card_number','')
   holder=await get_setting(cfg.database_path,'cardholder_name','')
   instructions=await get_setting(cfg.database_path,'payment_instructions','')
   if len(''.join(ch for ch in str(card) if ch.isdigit()))!=16 or not str(holder).strip():
    return await c.answer('کارت مدیر فعال نیست.',show_alert=True)
   await c.answer(); await state.update_data(order_id=oid); await state.set_state(Flow.receipt)
   return await c.message.answer(
    f'پرداخت سفارش #{oid}\nمبلغ: <b>{int(order["amount"]):,} تومان</b>\n'
    f'شماره کارت: <code>{escape(str(card))}</code>\nبه نام: <b>{escape(str(holder))}</b>\n'
    f'{escape(str(instructions))}\n\nپس از واریز، تصویر رسید را همین‌جا ارسال کنید.')
  except Exception as exc:
   logging.exception('manager payment method selection failed')
   return await c.answer(str(exc)[:180],show_alert=True)

 @dp.callback_query(F.data.startswith('paygateway:'))
 async def manager_gateway_payment_choice(c:CallbackQuery):
  parts=c.data.split(':')
  try:
   if len(parts)!=3: return await c.answer('درخواست پرداخت نامعتبر است.',show_alert=True)
   oid=int(parts[1]); provider=parts[2]
   order=await get_order(cfg.database_path,oid)
   if not order or int(order['telegram_id'])!=int(c.from_user.id) or order['status']!='awaiting_receipt' or order['representative_id']:
    return await c.answer('این سفارش متعلق به شما نیست یا دیگر در انتظار پرداخت نیست.',show_alert=True)
   link=await asyncio.to_thread(create_tenant_checkout_link,cfg.database_path,oid,provider,'manager',0)
   await c.answer()
   return await c.message.answer(f'برای پرداخت سفارش #{oid} روی لینک امن زیر بزنید:\n{escape(link)}')
  except Exception as exc:
   logging.exception('manager gateway checkout link failed')
   return await c.answer(str(exc)[:180],show_alert=True)

 @dp.callback_query(F.data.startswith('reppay:'))
 async def representative_payment_choice(c:CallbackQuery,state):
  parts=c.data.split(':')
  try:
   oid=int(parts[2])
   order=await get_order(cfg.database_path,oid)
   if not order or int(order['telegram_id'])!=int(c.from_user.id) or order['status']!='awaiting_receipt':
    return await c.answer('این سفارش دیگر در انتظار پرداخت نیست.',show_alert=True)
   rep=await get_user_representative(cfg.database_path,c.from_user.id)
   if not rep or int(order['representative_id'] or 0)!=int(rep['id']):
    return await c.answer('این سفارش متعلق به نمایندگی شما نیست.',show_alert=True)
   if parts[1]=='card':
    method=await representative_payment_method(cfg.database_path,c.from_user.id)
    if not method: return await c.answer('کارت فعال پیدا نشد.',show_alert=True)
    await c.answer()
    await state.update_data(order_id=oid)
    await state.set_state(Flow.receipt)
    return await c.message.answer(
     f'پرداخت سفارش #{oid}\nمبلغ: <b>{int(order["amount"]):,} تومان</b>\n'
     f'شماره کارت: <code>{escape(str(method["card_number"]))}</code>\n'
     f'به نام: <b>{escape(str(method["cardholder"]))}</b>\n{escape(str(method["instructions"]))}\n\n'
     'پس از واریز، تصویر رسید را همین‌جا ارسال کنید.')
   if parts[1]=='gateway' and len(parts)==4:
    provider=parts[3]
    link=await asyncio.to_thread(create_tenant_checkout_link,cfg.database_path,oid,provider,'representative',int(rep['id']))
    await c.answer()
    return await c.message.answer(f'برای پرداخت سفارش #{oid} از لینک امن زیر استفاده کنید:\n{escape(link)}')
   if parts[1]=='crypto' and len(parts)==4:
    method_id=int(parts[3])
    async with connect(cfg.database_path) as db:
     method=await (await db.execute(
      "SELECT * FROM representative_crypto_methods WHERE id=? AND representative_id=? AND active=1",
      (method_id,int(rep['id'])))).fetchone()
    if not method: return await c.answer('کیف پول دیگر فعال نیست.',show_alert=True)
    method=dict(method)
    expected=quote_crypto(int(order['amount']),method['toman_per_coin'],method['decimals'])
    await c.answer()
    await state.update_data(order_id=oid,crypto_method_id=method_id,crypto_expected=expected)
    await state.set_state(Flow.crypto_txid)
    return await c.message.answer(
     f'پرداخت سفارش #{oid}\nارز: <b>{method["asset"]} / {method["network"]}</b>\n'
     f'مبلغ دقیق: <code>{expected}</code> {method["asset"]}\n'
     f'آدرس مقصد:\n<code>{escape(method["wallet_address"])}</code>\n\n'
     'پس از انتقال، شناسه تراکنش (TXID) را ارسال کنید. تراکنش به‌صورت خودکار روی شبکه بررسی می‌شود؛ '
     'پس از رسیدن به تعداد تأیید لازم، نماینده یا مدیر باید پرداخت را نهایی کند.')
   return await c.answer('روش پرداخت نامعتبر است.',show_alert=True)
  except Exception as exc:
   logging.exception('representative payment choice failed')
   return await c.answer(str(exc)[:180],show_alert=True)

 @dp.message(Flow.crypto_txid)
 async def representative_crypto_txid(m:Message,state):
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear()
   return await m.answer('ثبت شناسه تراکنش لغو شد؛ سفارش همچنان در انتظار پرداخت است.')
  data=await state.get_data()
  try:
   oid=int(data.get('order_id') or 0)
   method_id=int(data.get('crypto_method_id') or 0)
   expected=str(data.get('crypto_expected') or '')
   order=await get_order(cfg.database_path,oid)
   if not order or int(order['telegram_id'])!=int(m.from_user.id) or order['status']!='awaiting_receipt':
    await state.clear()
    return await m.answer('این سفارش دیگر در انتظار پرداخت نیست.')
   async with connect(cfg.database_path) as db:
    method=await (await db.execute(
     "SELECT * FROM representative_crypto_methods WHERE id=? AND representative_id=?",
     (method_id,int(order['representative_id'] or 0)))).fetchone()
   if not method: raise ValueError('روش پرداخت نماینده پیدا نشد.')
   method=dict(method)
   raw=raw.lower()
   result=await asyncio.to_thread(verify_method_transaction,method,raw,expected)
   if not result['valid']:
    reasons={'unconfirmed':'تراکنش هنوز روی زنجیره تأیید نشده است.',
     'confirmations':'تعداد تأییدهای شبکه هنوز کافی نیست.',
     'amount_mismatch':'مبلغ دریافت‌شده با مبلغ فاکتور مطابقت ندارد.',
     'not_successful':'تراکنش موفق و نهایی نیست.'}
    return await m.answer(reasons.get(result['reason'],'تراکنش تأیید نشد.')+
     f'\nتأییدهای فعلی: {result["confirmations"]}\nپس از تکمیل شرایط، همین TXID را دوباره ارسال کنید.')
   async with connect(cfg.database_path) as db:
    await db.execute('BEGIN IMMEDIATE')
    current=await (await db.execute("SELECT status FROM orders WHERE id=? AND telegram_id=?",(oid,int(m.from_user.id)))).fetchone()
    if not current or current['status']!='awaiting_receipt':
     await db.rollback()
     await state.clear()
     return await m.answer('وضعیت سفارش تغییر کرده است؛ پرداخت دوباره ثبت نشد.')
    await db.execute("""INSERT INTO representative_crypto_payments
     (order_id,representative_id,method_id,txid,expected_amount,verified_amount,confirmations,status)
     VALUES(?,?,?,?,?,?,?,'verified')""",
     (oid,int(order['representative_id']),method_id,raw,expected,result['amount'],int(result['confirmations'])))
    await db.execute("UPDATE orders SET status='review',paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='awaiting_receipt'",(oid,))
    await db.execute("""INSERT OR IGNORE INTO payment_reconciliations
     (order_id,telegram_id,amount,method,reference,status,reconciled_by)
     VALUES(?,?,?,'representative_crypto',?,'matched','on_chain_verification')""",
     (oid,int(m.from_user.id),int(order['amount']),raw))
    await db.execute("""INSERT INTO representative_audit
     (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail)
     VALUES(?,'system','blockchain','crypto_tx_verified','order',?,?)""",
     (int(order['representative_id']),str(oid),f'{method["asset"]}/{method["network"]}; confirmations={result["confirmations"]}'))
    await db.commit()
   await state.clear()
   caption=(f'پرداخت رمزارزی تأیید زنجیره‌ای سفارش #{oid}\n'
    f'مشتری: {m.from_user.id}\nنام کاربری: {escape(order["username"])}\n'
    f'مبلغ فاکتور: {int(order["amount"]):,} تومان\n'
    f'TXID: <code>{escape(raw)}</code>\n'
    f'مقدار دریافت‌شده: {result["amount"]} {method["asset"]}\n'
    f'تأییدهای شبکه: {result["confirmations"]}\n'
    'برای تحویل اکانت، تأیید نهایی لازم است.')
   markup=kb([[('✅ تأیید و ساخت حساب',f'approve:{oid}'),('❌ رد پرداخت',f'reject:{oid}')]])
   async with connect(cfg.database_path) as db:
    rr=await (await db.execute('SELECT telegram_id FROM representatives WHERE id=? AND active=1',(int(order['representative_id']),))).fetchone()
   if rr and rr['telegram_id']:
    try: await bot.send_message(int(rr['telegram_id']),caption,reply_markup=markup)
    except Exception: logging.exception('crypto payment notification to representative failed')
   for aid in cfg.admin_ids:
    try: await bot.send_message(aid,caption+'\nنسخه نظارتی مدیر',reply_markup=markup)
    except Exception: logging.exception('crypto payment notification to admin failed')
   await m.answer('تراکنش روی شبکه بررسی شد و تأییدهای لازم را دارد. پرداخت برای تأیید نهایی به نماینده و مدیر ارسال شد.')
  except Exception as exc:
   logging.exception('representative crypto payment verification failed')
   await m.answer('بررسی تراکنش انجام نشد: '+escape(str(exc)[:220])+'\nدر صورت شلوغی API شبکه، کمی بعد دوباره TXID را ارسال کنید.')

 @dp.message(Flow.receipt,F.photo)
 async def receipt(m:Message,state):
  d=await state.get_data(); oid=d.get('order_id')
  if not oid: await state.clear(); return
  ok=await attach_receipt(cfg.database_path,oid,m.from_user.id,m.photo[-1].file_id)
  await state.clear()
  if not ok: return await m.answer('سفارش در وضعیت مناسب نیست.')
  o=await get_order(cfg.database_path,oid)
  caption=f"رسید سفارش #{oid}\nکاربر: {m.from_user.id}\nنام: {o['username']}\nنوع سفارش: {order_display_label(o)}\nمبلغ: {o['amount']:,} تومان"
  approval_label='✅ تأیید و افزایش حجم' if o['order_type']=='topup' else '✅ تأیید و ساخت حساب'
  markup=kb([[(approval_label,f'approve:{oid}'),('❌ رد رسید',f'reject:{oid}')]])
  rep_tid=None
  if o['representative_id']:
   async with connect(cfg.database_path) as db:
    rr=await (await db.execute('SELECT telegram_id FROM representatives WHERE id=? AND active=1',(o['representative_id'],))).fetchone()
    rep_tid=int(rr['telegram_id']) if rr and rr['telegram_id'] else None
  if rep_tid:
   try: await bot.send_photo(rep_tid,m.photo[-1].file_id,caption=caption+'\n\nاین سفارش متعلق به نمایندگی شماست.',reply_markup=markup)
   except Exception: logging.exception('representative receipt delivery failed')
  for aid in cfg.admin_ids:
   try: await bot.send_photo(aid,m.photo[-1].file_id,caption=caption+'\n\nنسخه نظارتی مدیر',reply_markup=markup)
   except Exception: logging.exception('admin receipt delivery failed')
  await m.answer('رسید دریافت شد و برای نماینده شما ارسال شد؛ مدیر نیز نسخه نظارتی آن را دریافت کرد.')
 @dp.message(Flow.receipt)
 async def receipt_other(m:Message): await m.answer('لطفاً تصویر رسید را به‌صورت عکس ارسال کنید.')
 @dp.callback_query(F.data.startswith('approve:'))
 async def approve(c:CallbackQuery):
  try: oid=int(c.data.split(':',1)[1])
  except (ValueError,IndexError): return await c.answer('شناسه سفارش نامعتبر است.',show_alert=True)
  if oid <= 0: return await c.answer('شناسه سفارش نامعتبر است.',show_alert=True)
  o=await get_order(cfg.database_path,oid)
  if not o: return await c.answer('سفارش پیدا نشد.',show_alert=True)
  is_admin=admin(c.from_user.id)
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,c.from_user.id) if o['representative_id'] else None
  is_owner=bool(rep and int(rep['id'])==int(o['representative_id']))
  if not (is_admin or is_owner): return await c.answer('این سفارش متعلق به نمایندگی شما نیست یا دسترسی ندارید.',show_alert=True)
  async with connect(cfg.database_path) as db:
   crypto_payment=await (await db.execute("SELECT status FROM representative_crypto_payments WHERE order_id=?",(oid,))).fetchone()
  if crypto_payment and crypto_payment['status']!='verified':
   return await c.answer('پرداخت رمزارزی هنوز تأیید زنجیره‌ای معتبر ندارد.',show_alert=True)
  await c.answer('در حال ساخت اکانت...')
  try:
   # Share the exact provisioning path with web approvals. It selects the linked
   # VPN-UI Reseller session, claims the order once, and saves only after success.
   result=await _approve_order_async(oid)
   async with connect(cfg.database_path) as db:
    await db.execute(
     "UPDATE representative_crypto_payments SET reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE order_id=? AND status='verified'",
     (str(c.from_user.id),oid)
    )
    await db.commit()
   if o['representative_id'] is not None:
    async with connect(cfg.database_path) as db:
     await db.execute(
      "INSERT INTO representative_audit(representative_id,actor_type,actor_id,action,entity_type,entity_id,detail) VALUES(?,?,?,?,?,?,?)",
      (int(o['representative_id']),'admin' if is_admin else 'representative',str(c.from_user.id),'payment_approved','order',str(oid),'تأیید و ساخت حساب از تلگرام')
     )
     await db.commit()
   await c.message.answer(result)
   try: await c.message.edit_reply_markup(reply_markup=None)
   except Exception: pass
  except Exception as exc:
   logging.exception('Telegram order approval/provisioning failed: order %s',oid)
   await c.message.answer('ساخت اکانت ناموفق بود: '+escape(str(exc)[:350]))
 @dp.callback_query(F.data.startswith('reject:'))
 async def reject(c:CallbackQuery):
  try: oid=int(c.data.split(':',1)[1])
  except (ValueError,IndexError): return await c.answer('شناسه سفارش نامعتبر است.',show_alert=True)
  if oid <= 0: return await c.answer('شناسه سفارش نامعتبر است.',show_alert=True)
  o=await get_order(cfg.database_path,oid)
  if not o: return await c.answer('سفارش پیدا نشد.',show_alert=True)
  is_admin=admin(c.from_user.id)
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,c.from_user.id) if o['representative_id'] else None
  is_owner=bool(rep and int(rep['id'])==int(o['representative_id']))
  if not (is_admin or is_owner): return await c.answer('این سفارش متعلق به نمایندگی شما نیست یا دسترسی ندارید.',show_alert=True)
  async with connect(cfg.database_path) as db:
   cur=await db.execute("UPDATE orders SET status='rejected',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='review'",(oid,))
   if cur.rowcount:
    await db.execute("UPDATE representative_crypto_payments SET status='rejected',reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE order_id=? AND status IN ('verified','submitted')",(str(c.from_user.id),oid))
    await db.execute("UPDATE promotion_redemptions SET status='released' WHERE order_id=? AND status='reserved'",(oid,))
    await db.execute("INSERT INTO representative_audit(representative_id,actor_type,actor_id,action,entity_type,entity_id,detail) VALUES(?,?,?,?,?,?,?)",
     (o['representative_id'],'admin' if is_admin else 'representative',str(c.from_user.id),'payment_rejected','order',str(oid),'رد رسید پرداخت'))
   await db.commit()
  await c.answer('رد شد' if cur.rowcount else 'قبلاً بررسی شده')
  if cur.rowcount:
   await bot.send_message(o['telegram_id'],f'رسید سفارش #{oid} رد شد. برای پیگیری با پشتیبانی تماس بگیرید.')

 @dp.callback_query(F.data=='trial')
 async def trial(c:CallbackQuery):
  await c.answer()
  iid=int(await get_setting(cfg.database_path,'trial_vless_inbound',str(cfg.vless_inbound)) or 0)
  try:
   if iid <= 0:
    candidates=[x for x in await panel.list_inbounds() if str(x.get('protocol') or '').lower()=='vless' and x.get('enable')]
    if len(candidates)==1: iid=int(candidates[0]['id'])
    else: raise VPNUIError('مدیر باید Inbound اکانت تست را از منوی مدیریت ربات انتخاب کند.')
   inbound_obj=await panel.get_inbound(iid)
   if not inbound_obj.get('enable') or str(inbound_obj.get('protocol','')).lower()!='vless':
    raise VPNUIError('Inbound تست فعال یا از نوع VLESS نیست.')
   name=f'test{c.from_user.id}'
   render_connection(cfg,'vless',inbound_obj,name,'PREFLIGHT')
   remote=await panel.existing_usernames([iid])
   if name.casefold() in remote: raise ValueError('شناسه تست از قبل در پنل وجود دارد.')
  except Exception as e:
   return await c.message.answer('آماده‌سازی اکانت تست ناموفق بود: '+escape(str(e)[:300]))
  if not await claim_test(cfg.database_path,c.from_user.id):
   return await c.message.answer('شما قبلاً یک بار حساب تست دریافت کرده‌اید؛ تست مجدد امکان‌پذیر نیست.')
  try:
   made=await create_panel_account(panel,cfg,'vless',iid,name,c.from_user.id,1,0,True,inbound_obj=inbound_obj)
   conn=render_connection(cfg,'vless',inbound_obj,name,made['credential'])
   vals=(c.from_user.id,name,'vless',iid,made['identity'],box.enc(made['credential']),made['email'],1,made['expiry_ms'],'active',None)
   async with connect(cfg.database_path) as db:
    cur=await db.execute('INSERT INTO accounts(telegram_id,username,protocol,inbound_id,panel_identity,credential_enc,email,volume_gb,expiry_ms,status,order_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)',vals)
    await db.commit(); aid=cur.lastrowid
   await set_test_account(cfg.database_path,c.from_user.id,aid)
   await c.message.answer('اکانت تست ۱ گیگابایت / ۲۴ ساعت:\n'+escape(conn))
  except Exception as e:
   logging.exception('trial provisioning failed for telegram user %s',c.from_user.id)
   await c.message.answer('سهمیه تست رزرو شد اما ساخت یا ثبت حساب کامل نشد. مدیر باید پنل و وضعیت حساب را بررسی کند: '+escape(str(e)[:250]))
 @dp.callback_query(F.data=='referral')
 async def referral_center(c:CallbackQuery):
  await c.answer()
  try:
   code=await customer_referral_code(cfg.database_path,c.from_user.id)
   stats=await customer_referral_stats(cfg.database_path,c.from_user.id)
   me=await bot.get_me()
   link=f"https://t.me/{me.username}?start=friend_{code}"
   reward=await get_setting(cfg.database_path,'referral_reward_amount','10000')
   await c.message.answer(
    f"🎁 <b>دعوت دوستان و دریافت اعتبار</b>\n\n"
    f"لینک اختصاصی شما:\n<code>{escape(link)}</code>\n\n"
    f"دعوت‌شده‌ها: {stats['total']} نفر\n"
    f"خرید موفق از طریق لینک: {stats['rewarded']} نفر\n"
    f"اعتبار کیف پول: {stats['balance']:,} تومان\n"
    f"کل پاداش کسب‌شده: {stats['earned']:,} تومان\n\n"
    f"با اولین خرید موفق دوستتان، {int(reward):,} تومان اعتبار به کیف پول شما اضافه می‌شود."
   )
  except Exception:
   logging.exception("customer referral page failed")
   await c.message.answer("نمایش بخش معرفی دوستان موقتاً ممکن نیست؛ دوباره تلاش کنید.")
 @dp.callback_query(F.data=='customerportal')
 async def customer_portal_link(c:CallbackQuery):
  await c.answer()
  from datetime import datetime, timedelta, timezone
  import hashlib, secrets
  base=(await get_setting(cfg.database_path,'brand_public_url','')).strip().rstrip('/') or os.getenv('WEB_PUBLIC_URL','').strip().rstrip('/')
  if not base.startswith('https://'):
   return await c.message.answer('لینک پنل مشتری هنوز توسط مدیر تنظیم نشده است. لطفاً از پشتیبانی پیگیری کنید.')
  raw=secrets.token_urlsafe(32)
  digest=hashlib.sha256(raw.encode()).hexdigest()
  expiry=(datetime.now(timezone.utc)+timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S')
  await save_customer_portal_token(cfg.database_path,c.from_user.id,digest,expiry)
  await c.message.answer('لینک اختصاصی پنل مشتری شما (اعتبار ۷ روز):\n'+escape(base+'/portal/'+raw)+'\nاین لینک محرمانه است و فقط در اختیار خودتان قرار دهید.',reply_markup=kb([[('🚫 لغو لینک پنل مشتری','portal:revoke')]]))
 @dp.callback_query(F.data=='portal:revoke')
 async def revoke_customer_portal(c:CallbackQuery):
  await c.answer()
  revoked=await revoke_customer_portal_tokens(cfg.database_path,c.from_user.id)
  if revoked:
   await c.message.answer('تمام لینک‌های قبلی پنل مشتری شما لغو شدند. برای ساخت لینک جدید، دوباره از گزینه «پنل مشتری من» استفاده کنید.')
  else:
   await c.message.answer('لینک فعالی برای لغو وجود ندارد.')
 @dp.callback_query(F.data=='account')
 async def account(c:CallbackQuery):
  await c.answer(); rows=await user_accounts(cfg.database_path,c.from_user.id)
  if not rows: return await c.message.answer('هنوز حسابی ندارید.')
  for a in rows:
   cred=box.dec(a['credential_enc']); exp='بدون انقضا' if not a['expiry_ms'] else __import__('datetime').datetime.fromtimestamp(a['expiry_ms']/1000).strftime('%Y-%m-%d %H:%M')
   usage='\nمصرف: نامشخص'
   topup_eligible=False
   try:
    if a['representative_id'] is not None:
     from .representative_panel import panel_for_representative
     account_panel=panel_for_representative(cfg,int(a['representative_id']))
    else:
     from .multi_vpnui import panel_client
     account_panel=panel_client(cfg,panel_id=a['panel_id'])
    try:
     tr=await account_panel.get_client_traffic(a['panel_identity'])
     up=int(tr.get('up') or 0); down=int(tr.get('down') or 0)
     used=up+down
     usage=f"\nمصرف: {used/1024**3:.2f} GB"
     topup_eligible=(int(a['volume_gb'] or 0)>0 and int(a['expiry_ms'] or 0)>int(__import__('time').time()*1000) and used>=int(a['volume_gb'])*1024**3)
     if a['volume_gb']:
      left=max(0,int(a['volume_gb'])*1024**3-used)
      usage+=f" از {volume_display_label(a['volume_gb'])} | باقی‌مانده: {left/1024**3:.2f} GB"
    finally:
     await account_panel.close()
   except Exception as e: logging.warning('traffic lookup failed for account %s: %s',a['id'],e)
   buttons=[]
   if a['status']=='active':
    buttons.append([('📥 دریافت تنظیمات اتصال',f'getconfig:{a["id"]}')])
    buttons.append([('🔄 تمدید سرویس',f'renew:{a["id"]}')])
    if topup_eligible:
     buttons.append([('➕ افزایش حجم',f'topup:{a["id"]}')])
   await c.message.answer(f"{protocol_display_label(a['protocol'])} | {a['username']}\nحجم: {'نامحدود' if int(a['volume_gb'] or 0)==0 else volume_display_label(a['volume_gb'])}{usage}\nانقضا: {exp}\nوضعیت: {a['status']}",
     reply_markup=kb(buttons) if buttons else None)
 @dp.callback_query(F.data.startswith('getconfig:'))
 async def get_account_config(c:CallbackQuery):
  await c.answer()
  try: aid=int(c.data.split(':',1)[1])
  except Exception: return await c.message.answer('شناسه حساب نامعتبر است.')
  async with connect(cfg.database_path) as db:
   a=await (await db.execute("SELECT * FROM accounts WHERE id=? AND telegram_id=? AND status='active'",(aid,c.from_user.id))).fetchone()
  if not a: return await c.message.answer('حساب فعال پیدا نشد.')
  account_panel=None
  try:
   if a['representative_id'] is not None:
    from .representative_panel import panel_for_representative
    account_panel=panel_for_representative(cfg,int(a['representative_id']))
   else:
    from .multi_vpnui import panel_client
    account_panel=panel_client(cfg,panel_id=a['panel_id'])
   inbound_obj=await account_panel.get_inbound(a['inbound_id'])
   conn,filename,content=await get_connection_details(
    account_panel,cfg,a['protocol'],inbound_obj,a['username'],box.dec(a['credential_enc']),
    a['panel_identity'],a['transport'])
   if content is not None:
    await bot.send_document(c.from_user.id,BufferedInputFile(content,filename=filename or f"{a['username']}-config.txt"),caption=f"{protocol_display_label(a['protocol'])} | {a['username']}")
   else:
    await c.message.answer(escape(conn),disable_web_page_preview=True)
  except Exception as e:
   logging.exception('connection config retrieval failed for account %s',aid)
   await c.message.answer('دریافت تنظیمات اتصال از پنل ناموفق بود: '+escape(str(e)[:250]))
  finally:
   if account_panel: await account_panel.close()

 @dp.callback_query(F.data.startswith('getovpn:'))
 async def get_openvpn_profile(c:CallbackQuery):
  await c.answer()
  try: aid=int(c.data.split(':',1)[1])
  except Exception: return await c.message.answer('شناسه حساب نامعتبر است.')
  async with connect(cfg.database_path) as db:
   a=await (await db.execute("SELECT * FROM accounts WHERE id=? AND telegram_id=? AND protocol='openvpn' AND status='active'",(aid,c.from_user.id))).fetchone()
  if not a: return await c.message.answer('حساب OpenVPN فعال پیدا نشد.')
  account_panel=None
  try:
   if a['representative_id'] is not None:
    from .representative_panel import panel_for_representative
    account_panel=panel_for_representative(cfg,int(a['representative_id']))
   else:
    from .multi_vpnui import panel_client
    account_panel=panel_client(cfg,panel_id=a['panel_id'])
   profile=await account_panel.download_openvpn_profile(a['inbound_id'],a['transport'])
   await bot.send_document(c.from_user.id,BufferedInputFile(profile,filename=f"{a['username']}-{a['transport']}.ovpn"),caption=f"OpenVPN {a['transport'].upper()}\nنام کاربری: <code>{escape(a['username'])}</code>\nرمز عبور: <code>{escape(box.dec(a['credential_enc']))}</code>")
  except Exception as e:
   logging.exception('OpenVPN profile resend failed for account %s',aid)
   await c.message.answer('دریافت فایل از پنل ناموفق بود: '+escape(str(e)[:250]))
  finally:
   if account_panel: await account_panel.close()

 @dp.callback_query(F.data.startswith('topup:'))
 async def topup_start(c:CallbackQuery,state):
  await c.answer()
  try:
   aid=int(c.data.split(':',1)[1])
   async with connect(cfg.database_path) as db:
    account=await (await db.execute(
     "SELECT * FROM accounts WHERE id=? AND telegram_id=? AND status='active'",
     (aid,int(c.from_user.id)))).fetchone()
   if not account: return await c.message.answer('اکانت فعال متعلق به شما پیدا نشد.')
   if int(account['volume_gb'] or 0)<=0:
    return await c.message.answer('افزایش حجم فقط برای اکانت‌های حجمی امکان‌پذیر است.')
   if int(account['expiry_ms'] or 0)<=int(__import__('time').time()*1000):
    return await c.message.answer('مهلت زمانی این اکانت به پایان رسیده است؛ برای استفاده مجدد باید تمدید انجام دهید.')
   if account['representative_id'] is not None:
    from .representative_panel import panel_for_representative
    account_panel=panel_for_representative(cfg,int(account['representative_id']))
   else:
    from .multi_vpnui import panel_client
    account_panel=panel_client(cfg,panel_id=account['panel_id'])
   try:
    traffic=await account_panel.get_client_traffic(account['panel_identity'])
    used=int(traffic.get('up') or 0)+int(traffic.get('down') or 0)
   finally:
    await account_panel.close()
   quota=int(account['volume_gb'])*1024**3
   if used<quota:
    remaining=(quota-used)/1024**3
    return await c.message.answer(f'حجم این اکانت هنوز تمام نشده است؛ حدود {remaining:.2f} گیگابایت باقی مانده. افزایش حجم فقط پس از اتمام حجم و در زمان باقی‌مانده اعتبار ممکن است.')
   price=await topup_price_per_gb(cfg.database_path,account['representative_id'])
   await state.update_data(topup_account_id=aid)
   await state.set_state(Flow.topup_gb)
   await c.message.answer(
    f'افزایش حجم اکانت <b>{escape(account["username"])}</b>\n'
    f'قیمت هر گیگ: <b>{price:,} تومان</b>\n'
    'حجم دلخواه را به گیگابایت وارد کنید (حداقل 1 گیگ).\nبرای لغو /cancel')
  except Exception as exc:
   await c.message.answer('امکان ثبت افزایش حجم نیست: '+escape(str(exc)[:220]))

 @dp.message(Flow.topup_gb)
 async def topup_quantity(m:Message,state):
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear()
   return await m.answer('افزایش حجم لغو شد.')
  data=await state.get_data()
  try:
   aid=int(data.get('topup_account_id') or 0)
   async with connect(cfg.database_path) as db:
    pre=await (await db.execute("SELECT * FROM accounts WHERE id=? AND telegram_id=? AND status='active'",(aid,int(m.from_user.id)))).fetchone()
   if not pre: raise ValueError('اکانت فعال متعلق به شما پیدا نشد.')
   if int(pre['volume_gb'] or 0)<=0: raise ValueError('افزایش حجم فقط برای اکانت‌های حجمی امکان‌پذیر است.')
   if int(pre['expiry_ms'] or 0)<=int(__import__('time').time()*1000): raise ValueError('مهلت اکانت به پایان رسیده است؛ ابتدا باید تمدید شود.')
   if pre['representative_id'] is not None:
    from .representative_panel import panel_for_representative
    account_panel=panel_for_representative(cfg,int(pre['representative_id']))
   else:
    from .multi_vpnui import panel_client
    account_panel=panel_client(cfg,panel_id=pre['panel_id'])
   try:
    traffic=await account_panel.get_client_traffic(pre['panel_identity'])
    used=int(traffic.get('up') or 0)+int(traffic.get('down') or 0)
   finally:
    await account_panel.close()
   if used<int(pre['volume_gb'])*1024**3: raise ValueError('حجم اکانت هنوز تمام نشده است؛ فقط پس از اتمام حجم می‌توانید حجم اضافه بخرید.')
   if pre['representative_id'] is None:
    card_check=await get_setting(cfg.database_path,'card_number',cfg.card_number)
    holder_check=await get_setting(cfg.database_path,'cardholder_name',cfg.cardholder_name)
    if len(''.join(x for x in str(card_check) if x.isdigit()))!=16 or not str(holder_check).strip(): raise ValueError('پرداخت آماده نیست؛ مدیر باید اطلاعات کارت را تنظیم کند.')
   else:
    pay_check=await representative_payment_method(cfg.database_path,m.from_user.id)
    async with connect(cfg.database_path) as db:
     crypto_check=await (await db.execute("SELECT COUNT(*) n FROM representative_crypto_methods WHERE representative_id=? AND active=1",(int(pre['representative_id']),))).fetchone()
    if not pay_check and not int(crypto_check['n'] or 0): raise ValueError('نماینده هنوز روش پرداخت فعالی ثبت نکرده است.')
   oid,info=await create_topup_order(cfg.database_path,m.from_user.id,aid,raw)
   await state.clear()
   rep_id=info['representative_id']
   if rep_id is not None:
    payment=await representative_payment_method(cfg.database_path,m.from_user.id)
    async with connect(cfg.database_path) as db:
     crypto_methods=[dict(x) for x in await (await db.execute(
      "SELECT * FROM representative_crypto_methods WHERE representative_id=? AND active=1 ORDER BY id DESC",
      (int(rep_id),))).fetchall()]
    choices=[]
    if payment: choices.append([('💳 کارت‌به‌کارت',f'reppay:card:{oid}')])
    for method in crypto_methods:
     choices.append([(f'₿ {method["asset"]} · {method["network"]}',f'reppay:crypto:{oid}:{method["id"]}')])
    if not choices: raise ValueError('نماینده هنوز روش پرداخت فعالی ثبت نکرده است.')
    await m.answer(
     f'سفارش افزایش حجم #{oid} ثبت شد.\n'
     f'حجم اضافه: <b>{info["gigabytes"]} GB</b>\n'
     f'قیمت هر گیگ: {info["price_per_gb"]:,} تومان\n'
     f'مبلغ قابل پرداخت: <b>{info["amount"]:,} تومان</b>\n'
     'روش پرداخت را انتخاب کنید:',reply_markup=kb(choices))
   else:
    card=await get_setting(cfg.database_path,'card_number',cfg.card_number)
    holder=await get_setting(cfg.database_path,'cardholder_name',cfg.cardholder_name)
    instructions=await get_setting(cfg.database_path,'payment_instructions',cfg.payment_instructions)
    if len(''.join(x for x in str(card) if x.isdigit()))!=16 or not str(holder).strip():
     raise ValueError('پرداخت آماده نیست؛ مدیر باید اطلاعات کارت را تنظیم کند.')
    await state.update_data(order_id=oid)
    await state.set_state(Flow.receipt)
    await m.answer(
     f'سفارش افزایش حجم #{oid}\nحجم اضافه: <b>{info["gigabytes"]} GB</b>\n'
     f'قیمت هر گیگ: {info["price_per_gb"]:,} تومان\n'
     f'مبلغ قابل پرداخت: <b>{info["amount"]:,} تومان</b>\n'
     f'شماره کارت: <code>{escape(str(card))}</code>\nبه نام: <b>{escape(str(holder))}</b>\n'
     f'{escape(str(instructions))}\nپس از واریز تصویر رسید را ارسال کنید.')
  except Exception as exc:
   await state.clear()
   await m.answer('ثبت سفارش افزایش حجم ناموفق بود: '+escape(str(exc)[:250]))

 @dp.message(Flow.topup_price)
 async def save_topup_price_setting(m:Message,state):
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear()
   return await m.answer('تنظیم قیمت افزایش حجم لغو شد.')
  if not raw.isdigit() or not 1<=int(raw)<=10**12:
   return await m.answer('قیمت باید عدد صحیح مثبت و حداکثر ۱٬۰۰۰٬۰۰۰٬۰۰۰٬۰۰۰ تومان باشد.')
  data=await state.get_data()
  owner=data.get('topup_price_owner')
  price=int(raw)
  try:
   if owner=='admin':
    if not admin(m.from_user.id): raise ValueError('فقط مدیر می‌تواند قیمت مشتریان مستقیم را تغییر دهد.')
    await set_setting(cfg.database_path,'traffic_topup_price_per_gb',str(price))
    message=f'قیمت افزایش حجم مشتریان مدیر ذخیره شد: هر گیگ {price:,} تومان.'
    keyboard=kb([[('⚙️ بازگشت به مدیریت ربات','admin:home')]])
   elif owner=='representative':
    rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
    if not rep or not permission_enabled(rep,'accounts.manage'):
     raise ValueError('دسترسی مدیریت افزایش حجم نمایندگی را ندارید.')
    import json
    async with connect(cfg.database_path) as db:
     row=await (await db.execute('SELECT price_rules_json FROM representatives WHERE id=? AND active=1',(int(rep['id']),))).fetchone()
     if not row: raise ValueError('نمایندگی فعال پیدا نشد.')
     try: rules=json.loads(row['price_rules_json'] or '{}')
     except (TypeError,ValueError): rules={}
     rules['topup_price_per_gb']=price
     await db.execute('UPDATE representatives SET price_rules_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(json.dumps(rules,ensure_ascii=False),int(rep['id'])))
     await db.commit()
    message=f'قیمت افزایش حجم مشتریان نمایندگی ذخیره شد: هر گیگ {price:,} تومان.'
    keyboard=kb([[('🏢 بازگشت به پنل نماینده','repbot:home')]])
   else:
    raise ValueError('درخواست تنظیم قیمت معتبر نیست؛ دوباره از منو وارد شوید.')
   await state.clear()
   return await m.answer(message,reply_markup=keyboard)
  except Exception as exc:
   return await m.answer('ذخیره قیمت ناموفق بود: '+escape(str(exc)[:220]))

 @dp.callback_query(F.data.startswith('renew:'))
 async def renew_start(c:CallbackQuery):
  await c.answer()
  try: aid=int(c.data.split(':',1)[1])
  except Exception: return await c.message.answer('شناسه حساب نامعتبر است.')
  async with connect(cfg.database_path) as db:
   a=await (await db.execute("SELECT * FROM accounts WHERE id=? AND telegram_id=? AND status='active'",(aid,c.from_user.id))).fetchone()
  if not a: return await c.message.answer('حساب فعال پیدا نشد.')
  if a['representative_id'] is not None:
   ps=[p for p in await representative_catalog(cfg.database_path,c.from_user.id) or []
       if normalize_protocol(p['protocol'])==normalize_protocol(a['protocol'])
       and int(p['inbound_id'])==int(a['inbound_id'])]
   if not ps: return await c.message.answer('نماینده برای این پروتکل و Inbound پلن تمدید فعالی ندارد.')
   buttons=[]
   for p in ps:
    vol=(f"حجم فعلی حساب · {a['volume_gb']}GB" if p['pricing_mode']=='per_gb'
         else ('نامحدود' if int(p['volume_gb'])==0 else volume_display_label(p['volume_gb'])))
    price=(f"هر گیگ/ماه {int(p['price']):,} تومان" if p['pricing_mode']=='per_gb'
           else f"{int(p['price']):,} تومان")
    buttons.append([(f"{p['name'][:24]} | {vol} | {p['months']} ماه | {price}",f"renewrepplan:{aid}:{p['id']}")])
  else:
   ps=[p for p in await plans(cfg.database_path) if p['protocol']==a['protocol'] and (not p['inbound_id'] or int(p['inbound_id'])==int(a['inbound_id']))]
   if not ps: return await c.message.answer('پلن تمدید برای این پروتکل تعریف نشده است.')
   buttons=[]
   for p in ps:
    vol='نامحدود' if p['volume_gb']==0 else volume_display_label(p['volume_gb'])
    buttons.append([(f"{vol} | {persian_number(p['months'])} ماه | {p['price']:,} تومان",f"renewplan:{aid}:{p['code']}")])
  await c.message.answer('پلن تمدید را انتخاب کنید:',reply_markup=kb(buttons))

 @dp.callback_query(F.data.startswith('renewrepplan:'))
 async def renew_representative_plan(c:CallbackQuery,state):
  await c.answer()
  try:
   _,aid_text,plan_text=c.data.split(':',2)
   aid=int(aid_text); plan_id=int(plan_text)
   rep_context=await get_user_representative(cfg.database_path,c.from_user.id)
   if not rep_context:
    return await c.message.answer('نمایندگی این حساب دیگر فعال یا متصل نیست.')
   rep_payment=await representative_payment_method(cfg.database_path,c.from_user.id)
   async with connect(cfg.database_path) as db:
    crypto_methods=[dict(x) for x in await (await db.execute(
     "SELECT * FROM representative_crypto_methods WHERE representative_id=? AND active=1 ORDER BY id DESC",
     (int(rep_context['id']),)
    )).fetchall()]
   if not rep_payment and not crypto_methods:
    return await c.message.answer('نماینده هنوز روش پرداخت فعالی ثبت نکرده است؛ سفارش تمدید ساخته نشد.')
   oid,plan=await add_representative_renewal_order(
    cfg.database_path,c.from_user.id,aid,plan_id
   )
   choices=[]
   if rep_payment:
    choices.append([('💳 کارت‌به‌کارت',f'reppay:card:{oid}')])
   for method in crypto_methods:
    choices.append([(f'₿ {method["asset"]} · {method["network"]}',f'reppay:crypto:{oid}:{method["id"]}')])
   await state.update_data(order_id=oid)
   await state.set_state(Flow.payment_choice)
   await c.message.answer(
    f'سفارش تمدید حساب قبلی #{oid} ثبت شد.\n'
    f'پلن: <b>{escape(str(plan.get("name") or ""))}</b>\n'
    f'حجم تمدید: {volume_display_label(plan["volume_gb"])} | مدت: {plan["months"]} ماه\n'
    f'مبلغ قابل پرداخت: <b>{int(plan["price"]):,} تومان</b>\n\n'
    'روش پرداخت را انتخاب کنید:',reply_markup=kb(choices)
   )
  except Exception as exc:
   await c.message.answer('ثبت تمدید نمایندگی ناموفق بود: '+escape(str(exc)[:250]))

 @dp.callback_query(F.data.startswith('renewplan:'))
 async def renew_plan(c:CallbackQuery,state):
  await c.answer()
  try:
   _,aid,code=c.data.split(':',2); oid,plan=await add_renewal_order(cfg.database_path,c.from_user.id,int(aid),code)
  except Exception as e: return await c.message.answer('ثبت سفارش تمدید ناموفق بود: '+escape(str(e)[:250]))
  card_number=await get_setting(cfg.database_path,'card_number',cfg.card_number)
  cardholder=await get_setting(cfg.database_path,'cardholder_name',cfg.cardholder_name)
  paytext=await get_setting(cfg.database_path,'payment_instructions',cfg.payment_instructions)
  digits=''.join(ch for ch in str(card_number) if ch.isdigit())
  if len(digits)!=16 or not str(cardholder).strip():
   return await c.message.answer('پرداخت فعلاً آماده نیست؛ مدیر باید شماره کارت و نام صاحب کارت را در تنظیمات پرداخت ثبت کند.')
  await state.update_data(order_id=oid)
  await state.set_state(Flow.receipt)
  await c.message.answer(f'سفارش تمدید #{oid} ثبت شد.\nحجم پلن: {volume_display_label(plan["volume_gb"])} | مدت: {plan["months"]} ماه\nمبلغ قابل پرداخت: <b>{plan["price"]:,} تومان</b>\nشماره کارت: <code>{escape(str(card_number))}</code>\nبه نام: <b>{escape(str(cardholder))}</b>\n{escape(str(paytext))}\n\nپس از واریز، تصویر رسید را همین‌جا ارسال کنید.')
 @dp.callback_query(F.data.startswith('remindorder:'))
 async def resume_payment_receipt(c:CallbackQuery,state):
  await c.answer()
  try:
   oid=int(c.data.split(':',1)[1])
   order=await get_order(cfg.database_path,oid)
   if not order or int(order['telegram_id'])!=int(c.from_user.id) or order['status']!='awaiting_receipt':
    return await c.message.answer('این سفارش دیگر در انتظار ارسال رسید نیست.')
   card_number=await get_setting(cfg.database_path,'card_number',cfg.card_number)
   cardholder=await get_setting(cfg.database_path,'cardholder_name',cfg.cardholder_name)
   paytext=await get_setting(cfg.database_path,'payment_instructions',cfg.payment_instructions)
   await state.update_data(order_id=oid)
   await state.set_state(Flow.receipt)
   await c.message.answer(f'پرداخت سفارش #{oid}\nمبلغ: <b>{int(order["amount"]):,} تومان</b>\nشماره کارت: <code>{escape(str(card_number))}</code>\nبه نام: <b>{escape(str(cardholder))}</b>\n{escape(str(paytext))}\n\nتصویر رسید را همین‌جا ارسال کنید.')
  except Exception as e:
   logging.exception('manual payment reminder failed for order %s',c.data)
   await c.message.answer('نمایش اطلاعات پرداخت ناموفق بود: '+escape(str(e)[:200]))
 @dp.callback_query(F.data.startswith('supportrate:'))
 async def support_satisfaction_rate(c:CallbackQuery):
  try:
   _,ticket_text,score_text=c.data.split(':',2)
   ticket_id=int(ticket_text); score=int(score_text)
  except Exception:
   return await c.answer('امتیاز نامعتبر است.',show_alert=True)
  ok=await record_support_satisfaction(cfg.database_path,ticket_id,c.from_user.id,score)
  if not ok:
   return await c.answer('این نظرسنجی معتبر نیست یا قبلاً ثبت شده است.',show_alert=True)
  await c.answer('امتیاز شما ثبت شد؛ سپاسگزاریم.')
  try: await c.message.edit_text(f'ممنون از ارزیابی شما برای تیکت #{ticket_id} 🌷')
  except Exception: pass

 @dp.callback_query(F.data=='myorders')
 async def myorders(c:CallbackQuery):
  await c.answer(); rows=await recent_orders(cfg.database_path,c.from_user.id)
  if not rows: return await c.message.answer('سفارشی ثبت نشده است.')
  buttons=[]
  for x in rows:
   label=f"#{x['id']} | {order_display_label(x)} | {x['amount']:,} تومان | {x['status']}"
   buttons.append([(label,f"remindorder:{x['id']}")]) if x['status']=='awaiting_receipt' else buttons.append([(label,'myorders')])
  await c.message.answer('سفارش‌های شما؛ برای سفارش‌های در انتظار، اطلاعات کارت و ارسال رسید را دوباره ببینید:',reply_markup=kb(buttons))
 @dp.callback_query(F.data=='support')
 async def support(c:CallbackQuery,state): await c.answer(); await state.set_state(Flow.support); await c.message.answer('پیام خود را ارسال کنید؛ برای خروج /cancel')
 @dp.message(Flow.support)
 async def support_msg(m:Message,state):
  if m.text=='/cancel': await state.clear(); return await m.answer('لغو شد.')
  ticket_id=await save_support(cfg.database_path,m.from_user.id,m.text or '[non-text message]'); await state.clear()
  for aid in cfg.admin_ids:
   try: await bot.send_message(aid,f'تیکت پشتیبانی #{ticket_id} از کاربر {m.from_user.id}:\n{escape(m.text or "پیام غیرمتنی")}',reply_markup=kb([[('پاسخ به تیکت',f'supportticket:{ticket_id}')]]))
   except Exception: pass
  await m.answer('پیام شما برای پشتیبانی ارسال شد.')
 @dp.callback_query(F.data.startswith('supportticket:'))
 async def support_ticket_reply_start(c:CallbackQuery,state):
  if not admin(c.from_user.id): return await c.answer('دسترسی ندارید.',show_alert=True)
  try: ticket_id=int(c.data.split(':',1)[1])
  except Exception: return await c.answer('شناسه تیکت نامعتبر است.',show_alert=True)
  ticket=await get_support_ticket(cfg.database_path,ticket_id)
  if not ticket: return await c.answer('تیکت پیدا نشد.',show_alert=True)
  await state.update_data(support_target=int(ticket['telegram_id']),support_ticket_id=ticket_id)
  await state.set_state(Flow.support_reply)
  await c.answer()
  await c.message.answer(f'پاسخ تیکت #{ticket_id} برای کاربر {ticket["telegram_id"]} را ارسال کنید. /cancel برای لغو')

 @dp.callback_query(F.data.startswith('supportreply:'))
 async def support_reply_start(c:CallbackQuery,state):
  if not admin(c.from_user.id): return await c.answer('دسترسی ندارید.',show_alert=True)
  try: target=int(c.data.split(':',1)[1])
  except Exception: return await c.answer('شناسه کاربر نامعتبر است.',show_alert=True)
  await state.update_data(support_target=target,support_ticket_id=None)
  await state.set_state(Flow.support_reply)
  await c.answer()
  await c.message.answer(f'پاسخ برای کاربر {target} را ارسال کنید. /cancel برای لغو')

 @dp.message(Flow.support_reply)
 async def support_reply_send(m:Message,state):
  if not admin(m.from_user.id): await state.clear(); return
  if (m.text or '').strip()=='/cancel': await state.clear(); return await m.answer('پاسخ لغو شد.')
  data=await state.get_data(); target=data.get('support_target'); ticket_id=data.get('support_ticket_id')
  if not target: await state.clear(); return await m.answer('کاربر مقصد مشخص نیست.')
  try:
   reply_text=m.text or '[پیام غیرمتنی]'
   await bot.send_message(int(target),'پاسخ پشتیبانی:\n'+escape(reply_text))
   if ticket_id:
    await save_support_reply(cfg.database_path,int(ticket_id),'admin',m.from_user.id,reply_text)
   await m.answer('پاسخ برای کاربر ارسال شد.')
  except Exception as e: await m.answer('ارسال پاسخ ناموفق بود: '+escape(str(e)[:200]))
  await state.clear()

 # Graphical admin panel
 def admin_home_kb():
  return kb([[('🧩 مدیریت سرویس‌ها','admin:services'),('📦 مدیریت پلن‌های ثابت','admin:plans')],
  [('🌐 مشاهده Inboundهای پنل','admin:inbounds'),('🧪 Inbound اکانت تست','admin:trialinbound')],[('💬 متن خوش‌آمدگویی','admin:welcome')],[('➕ قیمت افزایش حجم','admin:topupprice')],[('🎨 شخصی‌سازی برند','admin:branding')],[('💳 تنظیمات پرداخت','admin:payment')],[('📋 سفارش‌های در انتظار','admin:orders'),('👥 کاربران','admin:users')],[('🧾 مدیریت حساب‌های VPN','admin:accounts')],[('📊 گزارش فروش','admin:stats'),('📈 آمار کاربران','admin:userstats'),('💾 پشتیبان دیتابیس','admin:backup')],[('📢 پیام همگانی','admin:broadcast')],[('🏢 مدیریت نمایندگان','admin:representatives')],[('📑 پلن‌های قرارداد نمایندگی','admin:repcontracts')],[('💸 درخواست‌های تسویه','admin:settlements')],[('👨‍💻 اپراتورها','admin:staff')],[('👤 CRM مشتریان','tgadmin:crm'),('🎟 تخفیف‌ها','tgadmin:promotions')],[('🎧 تیکت‌های پشتیبانی','tgadmin:support:open')],[('📊 گزارش‌های مالی','tgfinance:reports'),('💰 حسابداری','tgfinance:home')],[('🖥 وضعیت سیستم','tgops:health')],[('🔁 تمدید هوشمند','tgops:renewals'),('🤖 اتوماسیون فروش','tgops:automation')]])
 @dp.callback_query(F.data.startswith('admin:'))
 async def admin_menu(c:CallbackQuery,state):
  if not admin(c.from_user.id): return await c.answer('دسترسی ندارید.',show_alert=True)
  await c.answer(); action=c.data.split(':',1)[1]
  if action=='topupprice':
   current=await get_setting(cfg.database_path,'traffic_topup_price_per_gb','')
   await state.update_data(topup_price_owner='admin')
   await state.set_state(Flow.topup_price)
   return await c.message.answer('قیمت هر گیگ افزایش حجم مشتریان مدیر را به تومان وارد کنید. قیمت فعلی: '+(f'{int(current):,}' if str(current).isdigit() else 'تنظیم نشده')+'\nبرای لغو /cancel بزنید.')
  if action=='accounts':
   rows=await all_accounts(cfg.database_path); buttons=[]
   for a in rows:
    buttons.append([(f"{a['username']} | {protocol_display_label(a['protocol'])} | {a['status']}",f"admin:acc:{a['id']}")])
   buttons.append([('⬅️ بازگشت','admin:home')])
   return await c.message.answer('مدیریت حساب‌های VPN:',reply_markup=kb(buttons))
  if action.startswith('acc:'):
   try: aid=int(action.split(':',1)[1])
   except Exception: return await c.message.answer('شناسه حساب نامعتبر است.')
   async with connect(cfg.database_path) as db:
    a=await (await db.execute('SELECT * FROM accounts WHERE id=?',(aid,))).fetchone()
   if not a: return await c.message.answer('حساب پیدا نشد.')
   buttons=[]
   if a['status']!='deleted':
    buttons.append([('⛔ غیرفعال‌سازی' if a['status']=='active' else '🟢 فعال‌سازی',f"admin:acctoggle:{aid}")])
    buttons.append([('🗑 حذف از پنل VPN',f"admin:accdelete:{aid}")])
   return await c.message.answer(f"حساب {a['username']} | {protocol_display_label(a['protocol'])}\nکاربر: {a['telegram_id']}\nوضعیت: {a['status']}\nInbound: {a['inbound_id']}",reply_markup=kb(buttons+[[('⬅️ بازگشت','admin:accounts')]]))
  if action.startswith('accdelete:'):
   try: aid=int(action.split(':',1)[1])
   except Exception: return await c.message.answer('شناسه حساب نامعتبر است.')
   return await c.message.answer('حذف حساب از پنل VPN قطعی است. ادامه می‌دهید؟',reply_markup=kb([[('بله، حذف شود',f'admin:accdeleteconfirm:{aid}'),('انصراف',f'admin:acc:{aid}')]]))
  if action.startswith('acctoggle:') or action.startswith('accdeleteconfirm:'):
   try: aid=int(action.split(':',1)[1])
   except Exception: return await c.message.answer('شناسه حساب نامعتبر است.')
   async with connect(cfg.database_path) as db:
    a=await (await db.execute('SELECT * FROM accounts WHERE id=?',(aid,))).fetchone()
   if not a: return await c.message.answer('حساب پیدا نشد.')
   try:
    if cfg.dry_run: raise VPNUIError('DRY_RUN فعال است؛ تغییر واقعی حساب انجام نشد.')
    if action.startswith('acctoggle:'):
     inbound_obj=await panel.get_inbound(a['inbound_id'])
     settings=inbound_obj.get('settings',{})
     if isinstance(settings,str): settings=__import__('json').loads(settings)
     clients=settings.get('clients',[])
     match=next((x for x in clients if str(x.get('id') if a['protocol']=='vless' else x.get('password'))==str(a['panel_identity'])),None)
     if match is None: raise VPNUIError('حساب در پنل پیدا نشد.')
     enabled=a['status']!='active'; match['enable']=enabled
     await panel.update_client(a['inbound_id'],a['panel_identity'],match)
     new_status='active' if enabled else 'disabled'
    else:
     await panel.delete_client(a['inbound_id'],a['panel_identity'])
     new_status='deleted'
    async with connect(cfg.database_path) as db:
     await db.execute('UPDATE accounts SET status=? WHERE id=?',(new_status,aid)); await db.commit()
    return await c.message.answer('وضعیت حساب در پنل و دیتابیس به‌روزرسانی شد.',reply_markup=kb([[('بازگشت به حساب','admin:acc:'+str(aid))],[('مدیریت حساب‌ها','admin:accounts')]]))
   except Exception as e:
    logging.exception('account management operation failed')
    return await c.message.answer('عملیات حساب ناموفق بود: '+escape(str(e)[:300]))
  if action=='staff':
   items=await asyncio.to_thread(staff_list,cfg.database_path); buttons=[]
   for x in items:
    status='🟢' if x['active'] else '🔴'; linked=str(x['telegram_id']) if x['telegram_id'] else 'بدون اتصال'
    buttons.append([(f"{status} {x['username']} | {linked} | {len(staff_permissions(x))} مجوز",f"admin:stafflink:{x['id']}")])
    if x['telegram_id']: buttons.append([(f"قطع اتصال تلگرام {x['username']}",f"admin:staffunlink:{x['id']}")])
   buttons.append([('⬅️ بازگشت','admin:home')])
   return await c.message.answer('اتصال اپراتورها به تلگرام؛ مجوزها از وب‌پنل خوانده می‌شوند:',reply_markup=kb(buttons))
  if action.startswith('stafflink:'):
   try: sid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه اپراتور نامعتبر است.')
   await state.update_data(staff_link_id=sid); await state.set_state(Flow.staff_link_telegram)
   return await c.message.answer('شناسه تلگرام اپراتور را ارسال کنید. اپراتور با /id شناسه خود را می‌گیرد. لغو: /cancel')
  if action.startswith('staffunlink:'):
   try: sid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه اپراتور نامعتبر است.')
   try:
    await asyncio.to_thread(unlink_staff_telegram,cfg.database_path,sid,str(c.from_user.id))
    return await c.message.answer('اتصال تلگرام اپراتور قطع شد؛ دسترسی او از این لحظه لغو است.',reply_markup=kb([[('فهرست اپراتورها','admin:staff')]]))
   except Exception as e: return await c.message.answer('قطع اتصال ناموفق بود: '+escape(str(e)[:200]))
  if action=='repcontracts':
   async with connect(cfg.database_path) as db:
    plans=await (await db.execute("SELECT * FROM representative_contract_plans ORDER BY id DESC")).fetchall()
   buttons=[]
   for p in plans:
    kind=('ماهانه نامحدود' if p['plan_type']=='monthly' else (f"هر اکانت {int(p['price_per_account']):,} تومان" if p['plan_type']=='per_account' else f"هر GB/ماه {int(p['price_per_gb_month']):,} تومان"))
    price=(f"{int(p['price']):,} تومان" if p['plan_type']=='monthly' else (f"{p['min_accounts']} تا {p['max_accounts']} اکانت" if p['plan_type']=='per_account' else f"{p['min_gb']} تا {p['max_gb'] or '∞'} GB"))
    status='🟢 فعال' if p['enabled'] else '🔴 غیرفعال'
    buttons.append([(f"{status} | {p['name']} | {kind} | {price}"[:64],f"admin:repcontractedit:{p['id']}")])
    buttons.append([('🔁 فعال/غیرفعال',f"admin:repcontracttoggle:{p['id']}")])
   buttons.extend([[('➕ ساخت پلن جدید','admin:repcontractadd')],[('⬅️ بازگشت','admin:home')]])
   return await c.message.answer('📑 مدیریت پلن‌های قرارداد نمایندگی\n\nهر پلن فعال در فرم درخواست نمایندگی کاربران نمایش داده می‌شود.',reply_markup=kb(buttons))
  if action=='repcontractadd':
   await state.clear()
   await state.update_data(rep_contract_plan_edit_id=0)
   await state.set_state(Flow.rep_contract_plan_form)
   await state.update_data(rep_contract_step='name')
   return await c.message.answer('➕ ساخت پلن قرارداد نمایندگی\n\nمرحله ۱ از ۴: نام پلن را وارد کنید.\nمثال: طلایی\nلغو: /cancel')
  if action.startswith('repcontractedit:'):
   try: pid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه پلن نامعتبر است.')
   async with connect(cfg.database_path) as db:
    p=await (await db.execute("SELECT * FROM representative_contract_plans WHERE id=?",(pid,))).fetchone()
   if not p: return await c.message.answer('پلن پیدا نشد.')
   await state.clear()
   await state.update_data(rep_contract_plan_edit_id=pid)
   await state.set_state(Flow.rep_contract_plan_form)
   await state.update_data(rep_contract_step='name')
   return await c.message.answer(f"ویرایش پلن «{escape(p['name'])}»\n\nمرحله ۱ از ۴: نام جدید پلن را وارد کنید.\nلغو: /cancel")
  if action.startswith('repcontracttoggle:'):
   try: pid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه پلن نامعتبر است.')
   async with connect(cfg.database_path) as db:
    cur=await db.execute("UPDATE representative_contract_plans SET enabled=CASE enabled WHEN 1 THEN 0 ELSE 1 END,updated_at=CURRENT_TIMESTAMP WHERE id=?",(pid,))
    await db.commit()
   if not cur.rowcount: return await c.message.answer('پلن پیدا نشد.')
   return await c.message.answer('وضعیت پلن تغییر کرد.',reply_markup=kb([[('📑 بازگشت به پلن‌های نمایندگی','admin:repcontracts')],[('⚙️ مدیریت ربات','admin:home')]]))
  if action=='representatives':
   reps=await asyncio.to_thread(representative_list,cfg.database_path); buttons=[]
   for r in reps:
    buttons.append([(f"{'🟢' if r['active'] else '🔴'} {r['display_name']} | {r['telegram_id'] or 'بدون اتصال'}",f"admin:replink:{r['id']}"),("💾 اعتبار VPN-UI",f"admin:repbalance:{r['id']}"),("🎨 برند",f"admin:repbrand:{r['id']}")])
   buttons.append([('⬅️ بازگشت','admin:home')])
   return await c.message.answer('برای مشاهده مصرف و مانده اعتبار، دکمه «اعتبار VPN-UI» مقابل نماینده را بزنید؛ برای اتصال تلگرام، نام نماینده را انتخاب کنید:',reply_markup=kb(buttons))
  if action.startswith('repbalance:'):
   if not admin(c.from_user.id): return await c.answer('فقط مدیر کل دسترسی دارد.',show_alert=True)
   try: rid=int(action.split(':',1)[1])
   except (ValueError,IndexError): return await c.message.answer('شناسه نماینده نامعتبر است.')
   async with connect(cfg.database_path) as db:
    rep_row=await (await db.execute("SELECT display_name FROM representatives WHERE id=?",(rid,))).fetchone()
   if not rep_row: return await c.message.answer('نماینده پیدا نشد.')
   await c.answer('در حال دریافت اطلاعات زنده VPN-UI...')
   try:
    from .representative_panel import representative_reseller_balance
    balance=await representative_reseller_balance(cfg,rid)
    if balance['unlimited']:
     details='اعتبار کل: نامحدود\\nمصرف‌شده: '+f"{balance['spent_gb']:.2f} GB"+'\\nمانده: نامحدود'
    else:
     details=(f"اعتبار کل: {balance['allowance_gb']:.2f} GB\\n"
      f"مصرف‌شده: {balance['spent_gb']:.2f} GB\\n"
      f"مانده قابل‌استفاده: {balance['available_gb']:.2f} GB")
    await c.message.answer(f"📊 <b>اعتبار نماینده {escape(rep_row['display_name'])}</b>\\nمنبع: VPN-UI (اطلاعات زنده)\\n{details}")
   except Exception as exc:
    await c.message.answer(f"⚠️ دریافت اعتبار نماینده {escape(rep_row['display_name'])} از VPN-UI ناموفق بود.\\nعلت: {escape(str(exc)[:220])}\\nنام کاربری/رمز اتصال Reseller و فعال بودن دسترسی را در وب‌پنل مدیر بررسی کنید.")
   return
  if action.startswith('repbrand:'):
   try: rid=int(action.split(':',1)[1])
   except (ValueError,IndexError): return await c.message.answer('شناسه نماینده نامعتبر است.')
   async with connect(cfg.database_path) as db:
    row=await (await db.execute('SELECT display_name,brand_name FROM representatives WHERE id=?',(rid,))).fetchone()
   if not row: return await c.message.answer('نماینده پیدا نشد.')
   await state.update_data(rep_brand_admin_id=rid)
   await state.set_state(Flow.rep_brand_name)
   return await c.message.answer('نام برند اختصاصی این نماینده را وارد کنید (۲ تا ۴۰ نویسه). نام فعلی: '+escape(row['brand_name'] or row['display_name'])+'\nلغو: /cancel')
  if action.startswith('replink:'):
   try: rid=int(action.split(':',1)[1])
   except (ValueError,IndexError): return await c.message.answer('شناسه نماینده نامعتبر است.')
   await state.update_data(rep_link_id=rid); await state.set_state(Flow.rep_link_telegram)
   return await c.message.answer('شناسه عددی تلگرام نماینده را ارسال کنید. نماینده با دستور /id شناسه خود را می‌گیرد. لغو: /cancel')
  if action=='settlements':
   items=await asyncio.to_thread(pending_settlements,cfg.database_path); buttons=[]
   for x in items: buttons.append([(f"#{x['id']} | {x['display_name']} | {x['amount']:,} تومان",f"admin:settlement:{x['id']}:view")])
   buttons.append([('⬅️ بازگشت','admin:home')])
   return await c.message.answer('درخواست‌های تسویه در انتظار بررسی:',reply_markup=kb(buttons))
  if action.startswith('settlement:'):
   parts=action.split(':')
   if len(parts)!=3: return await c.message.answer('درخواست نامعتبر است.')
   try: sid=int(parts[1])
   except ValueError: return await c.message.answer('شناسه نامعتبر است.')
   if parts[2]=='view':
    items=await asyncio.to_thread(pending_settlements,cfg.database_path,50); x=next((v for v in items if v['id']==sid),None)
    if not x: return await c.message.answer('درخواست پیدا نشد یا قبلاً بررسی شده است.')
    return await c.message.answer(f"تسویه #{sid}\nنماینده: {escape(x['display_name'])}\nمبلغ: {x['amount']:,} تومان\nیادداشت: {escape(x['note'] or '—')}",reply_markup=kb([[('✅ تأیید',f'admin:settlement:{sid}:approve'),('❌ رد',f'admin:settlement:{sid}:reject')],[('بازگشت','admin:settlements')]]))
   if parts[2] not in ('approve','reject'): return await c.message.answer('عملیات نامعتبر است.')
   try:
    await asyncio.to_thread(review_settlement,cfg.database_path,sid,parts[2]=='approve',str(c.from_user.id),'بررسی از ربات تلگرام')
    return await c.message.answer('درخواست تسویه بررسی شد.',reply_markup=kb([[('درخواست‌های دیگر','admin:settlements')],[('مدیریت ربات','admin:home')]]))
   except Exception as e: return await c.message.answer('خطا: '+escape(str(e)[:250]))
  if action=='stats':
   u,a,s,o=await stats(cfg.database_path)
   return await c.message.answer(f"📊 <b>گزارش فروش</b>\nکل مشتریان: {u}\nاشتراک فعال: {a}\nفروش تأییدشده: {s:,} تومان\nکل سفارش‌ها: {o}",reply_markup=kb([[('👥 آمار کاربران','admin:userstats')],[('⬅️ بازگشت','admin:home')]]))
  if action in ('users','userstats'):
   activity=await user_activity_stats(cfg.database_path)
   if action=='userstats':
    return await c.message.answer(f"👥 <b>آمار کاربران</b>\nکل کاربران: {activity['total']}\nورودی امروز: {activity['new_today']}\nورودی ۷ روز اخیر: {activity['new_7d']}\nورودی ۳۰ روز اخیر: {activity['new_30d']}\nفعال در ۲۴ ساعت: {activity['active_24h']}\nفعال در ۳۰ روز: {activity['active_30d']}",reply_markup=kb([[('👤 فهرست کاربران','admin:users')],[('⬅️ بازگشت','admin:home')]]))
   async with connect(cfg.database_path) as db:
    rows=await (await db.execute("SELECT telegram_id,username,first_name,last_name,last_seen FROM users ORDER BY first_seen DESC LIMIT 30")).fetchall()
   lines=[f"👥 <b>کاربران ثبت‌شده: {activity['total']}</b>",f"جدید امروز: {activity['new_today']} | ۷ روز: {activity['new_7d']} | ۳۰ روز: {activity['new_30d']}",f"فعال ۲۴ ساعت: {activity['active_24h']} | فعال ۳۰ روز: {activity['active_30d']}","","<b>آخرین کاربران</b>"]
   lines.extend(f"<code>{r['telegram_id']}</code> | {escape(((r['first_name'] or '')+' '+(r['last_name'] or '')).strip() or '-')} | @{escape(r['username'] or '-')} | {escape(r['last_seen'] or '-')}" for r in rows)
   return await c.message.answer('\n'.join(lines),reply_markup=kb([[('📊 آمار کاربران','admin:userstats')],[('⬅️ بازگشت','admin:home')]]))
  if action=='home': return await c.message.answer('⚙️ پنل مدیریت ربات',reply_markup=admin_home_kb())
  if action=='inbounds':
   try:
    entries=await panel.list_inbounds()
    if not entries: return await c.message.answer('در پنل هیچ Inboundای پیدا نشد.')
    lines=[]
    for x in entries:
     proto=str(x.get('protocol') or 'نامشخص').lower(); iid=x.get('id'); port=x.get('port','-'); name=x.get('remark') or x.get('tag') or 'بدون نام'; enabled='فعال' if x.get('enable') else 'غیرفعال'
     support='قابل فروش خودکار' if proto in SUPPORTED_PROTOCOLS else 'فقط نمایش؛ ساخت حساب هنوز پیاده‌سازی نشده'
     lines.append(f"#{iid} | {escape(str(name))} | {proto.upper()} | پورت {port} | {enabled}\n{support}")
    chunks=[]; current='Inboundهای موجود در پنل:\n\n'
    for line in lines:
     addition=line+'\n\n'
     if len(current)+len(addition)>3500 and current.strip():
      chunks.append(current); current=''
     current+=addition
    if current.strip(): chunks.append(current)
    if not chunks: chunks=['در پنل هیچ Inboundای پیدا نشد.']
    for chunk in chunks[:-1]: await c.message.answer(chunk)
    return await c.message.answer(chunks[-1],reply_markup=kb([[('➕ ساخت سرویس برای Inbound','admin:svcadd')],[('⬅️ بازگشت','admin:home')]]))
   except Exception as e: return await c.message.answer('دریافت Inboundها ناموفق بود: '+escape(str(e)[:300]))
  if action=='trialinbound':
   try: entries=await panel.list_inbounds()
   except Exception as e: return await c.message.answer('دریافت Inboundها ناموفق بود: '+escape(str(e)[:250]))
   buttons=[]
   for entry in entries:
    if str(entry.get('protocol') or '').lower()=='vless' and entry.get('enable'):
     buttons.append([(f"#{entry.get('id')} VLESS:{entry.get('port','-')}",f"admin:trialinboundset:{entry.get('id')}")])
   buttons.append([('⬅️ بازگشت','admin:home')])
   if len(buttons)==1: return await c.message.answer('Inbound فعال VLESS پیدا نشد.',reply_markup=kb(buttons))
   return await c.message.answer('Inbound مخصوص اکانت تست را انتخاب کنید:',reply_markup=kb(buttons))
  if action.startswith('trialinboundset:'):
   try:
    iid=int(action.split(':',1)[1]); obj=await panel.get_inbound(iid)
    if not obj.get('enable') or str(obj.get('protocol','')).lower()!='vless': raise ValueError('Inbound انتخابی فعال یا VLESS نیست.')
    await set_setting(cfg.database_path,'trial_vless_inbound',str(iid))
    return await c.message.answer(f'Inbound تست روی #{iid} ذخیره شد.',reply_markup=kb([[('⚙️ منوی مدیریت','admin:home')]]))
   except Exception as e: return await c.message.answer('ذخیره Inbound تست ناموفق بود: '+escape(str(e)[:250]))
  if action=='welcome':
   current=await get_setting(cfg.database_path,'welcome_message','سلام به فروشگاه ما خوش آمدید 🌹\n\nلطفاً پلن و حجم مورد نظر خود را انتخاب کنید.\n\nحداکثر ۱۰ دقیقه بعد از ارسال رسید، اکانت شما تحویل داده می‌شود. ✅')
   await state.set_state(Flow.welcome_text); return await c.message.answer('متن جدید خوش‌آمدگویی را ارسال کنید. برای لغو /cancel را بفرستید.\n\nمتن فعلی:\n'+escape(current))
  if action.startswith('ord:set:'):
   parts=action.split(':',3)
   if len(parts)!=4 or parts[2] not in ('p','s'):
    return await c.message.answer('درخواست مرتب‌سازی نامعتبر است.')
   await state.clear()
   await state.update_data(catalog_order_table='plans' if parts[2]=='p' else 'dynamic_services',catalog_order_item=parts[3],catalog_order_owner=None)
   await state.set_state(Flow.catalog_order)
   return await c.message.answer('شماره ترتیب نمایش را وارد کنید؛ مثلاً 1 یا 2 یا 3. لغو: /cancel')
  if action=='services':
   rows=await dynamic_services(cfg.database_path,False); buttons=[]
   for x in rows:
     cap=(f"{x['min_gb']} تا {x['max_gb']}GB" if int(x['max_gb'] or 0)>0 else f"از {x['min_gb']}GB")
     buttons.append([(f"{'🟢' if x['enabled'] else '🔴'} {protocol_display_label(x['protocol'])} | {cap} | {x['months']} ماه | {x['rate']:,}/GB",f"admin:svc:{x['code']}")])
     buttons.append([('🔢 تعیین شماره ترتیب',f"admin:ord:set:s:{x['code']}")])
   buttons.append([('➕ افزودن سرویس','admin:svcadd'),('⬅️ بازگشت','admin:home')])
   return await c.message.answer('مدیریت سرویس‌های قیمت‌گذاری حجمی:',reply_markup=kb(buttons))
  if action=='svcadd':
   try: entries=await panel.list_inbounds()
   except Exception as e: return await c.message.answer('دریافت Inboundها ناموفق بود: '+escape(str(e)[:250]))
   buttons=[]
   for x in entries:
    proto=str(x.get('protocol') or '').lower()
    if proto in SUPPORTED_PROTOCOLS and x.get('enable'):
     label=f"#{x.get('id')} {str(x.get('remark') or proto).strip()[:18]} | {proto.upper()}:{x.get('port','-')}"
     buttons.append([(label,f"admin:svcproto:{x.get('id')}:{proto}")])
   buttons.append([('لغو','admin:services')])
   return await c.message.answer('Inbound فعال موردنظر را انتخاب کنید. برای OpenVPN مدیر نوع TCP یا UDP را در مرحله بعد تعیین می‌کند.',reply_markup=kb(buttons))
  if action.startswith('svcproto:'):
   parts=action.split(':');
   if len(parts)!=3: return await c.message.answer('Inbound انتخابی نامعتبر است.')
   iid=int(parts[1]); proto=parts[2]
   try:
    obj=await panel.get_inbound(iid)
    if str(obj.get('protocol','')).lower()!=proto or not obj.get('enable'): raise ValueError('Inbound غیرفعال است یا پروتکل آن تغییر کرده است.')
   except Exception as e: return await c.message.answer('Inbound معتبر نیست: '+escape(str(e)[:250]))
   newsvc={'protocol':proto,'inbound_id':iid,'transport':'udp'}
   if proto=='openvpn':
    await state.update_data(newsvc=newsvc)
    return await c.message.answer('نوع اتصال این پلن را مدیر انتخاب می‌کند:',reply_markup=kb([[('OpenVPN UDP','admin:svctransport:udp'),('OpenVPN TCP','admin:svctransport:tcp')],[('لغو','admin:services')]]))
   await state.update_data(newsvc=newsvc); await state.set_state(Flow.svc_months); return await c.message.answer(f'Inbound #{iid} ({proto.upper()}) انتخاب شد. مدت اعتبار چند ماه باشد؟')
  if action.startswith('svctransport:'):
   transport=action.split(':',1)[1]
   if transport not in ('tcp','udp'): return await c.message.answer('نوع اتصال نامعتبر است.')
   data=await state.get_data(); x=data.get('newsvc')
   if not x or x.get('protocol')!='openvpn': return await c.message.answer('فرایند ساخت سرویس منقضی شده است.')
   x['transport']=transport; await state.update_data(newsvc=x); await state.set_state(Flow.svc_months)
   return await c.message.answer(f'OpenVPN {transport.upper()} انتخاب شد. مدت اعتبار چند ماه باشد؟')
  if action.startswith('svc:'):
   code=action.split(':',1)[1]; rows=await dynamic_services(cfg.database_path,False); x=next((z for z in rows if z['code']==code),None)
   if not x: return await c.message.answer('سرویس پیدا نشد.')
   return await c.message.answer(f"{protocol_display_label(x['protocol'])} {x['transport'].upper() if x['protocol']=='openvpn' else ''} | Inbound #{x['inbound_id']} | {x['months']} ماه\nقیمت پایه هر گیگ در ماه: {x['rate']:,}\nنرخ تخفیفی از {persian_number(x['discount_from_gb'])} گیگ: {int(x['discount_rate']):,} تومان\nمحدوده حجم: {persian_number(x['min_gb'])} تا {persian_number(x['max_gb']) if int(x['max_gb'] or 0)>0 else 'بدون سقف'} گیگابایت\nوضعیت: {'فعال' if x['enabled'] else 'غیرفعال'}\nتوضیحات: {escape(str(x['description'] or 'ثبت نشده'))}",reply_markup=kb([[('📝 ویرایش توضیحات','admin:svcedit:description:'+code)],[('🌐 تغییر Inbound','admin:svcedit:inbound:'+code),('📅 تغییر مدت','admin:svcedit:months:'+code)],[('🔀 تغییر TCP/UDP','admin:svcedit:transport:'+code)],[('💵 تغییر قیمت هر گیگ','admin:svcedit:rate:'+code)],[('⬇️ حداقل حجم','admin:svcedit:min_gb:'+code),('⬆️ حداکثر حجم','admin:svcedit:max_gb:'+code)],[('🎯 آستانه تخفیف','admin:svcedit:discount_from_gb:'+code),('💸 نرخ تخفیفی','admin:svcedit:discount_rate:'+code)],[(('🔴 غیرفعال' if x['enabled'] else '🟢 فعال'),'admin:svctoggle:'+code)],[('🗑 حذف سرویس','admin:svcdel:'+code)],[('⬅️ بازگشت','admin:services')]]))
  if action.startswith('svcrate:'):
   code=action.split(':',1)[1]; await state.update_data(edit_service=code); await state.set_state(Flow.svc_rate); return await c.message.answer('قیمت جدید هر گیگابایت برای هر ماه را به تومان وارد کنید:')
  if action.startswith('svcedit:'):
   parts=action.split(':',2)
   if len(parts)!=3: return await c.message.answer('درخواست ویرایش نامعتبر است.')
   field,code=parts[1],parts[2]
   rows=await dynamic_services(cfg.database_path,False)
   x=next((z for z in rows if z['code']==code),None)
   if not x: return await c.message.answer('سرویس پیدا نشد.')
   if field=='inbound':
    try: entries=await panel.list_inbounds()
    except Exception as e: return await c.message.answer('دریافت Inboundها ناموفق بود: '+escape(str(e)[:250]))
    buttons=[]
    for entry in entries:
     proto=str(entry.get('protocol') or '').lower()
     if proto in SUPPORTED_PROTOCOLS and entry.get('enable'):
      buttons.append([(f"#{entry.get('id')} {proto.upper()}:{entry.get('port','-')}",f"admin:svcsetinbound:{code}:{entry.get('id')}:{proto}")])
    buttons.append([('لغو','admin:svc:'+code)])
    return await c.message.answer('Inbound جدید را انتخاب کنید:',reply_markup=kb(buttons))
   if field=='transport':
    if x['protocol']!='openvpn': return await c.message.answer('این گزینه فقط برای سرویس OpenVPN است.')
    return await c.message.answer('نوع اتصال جدید را انتخاب کنید:',reply_markup=kb([[('UDP','admin:svcsettransport:'+code+':udp'),('TCP','admin:svcsettransport:'+code+':tcp')],[('لغو','admin:svc:'+code)]]))
   states={'months':Flow.svc_edit_months,'rate':Flow.svc_edit_rate,'min_gb':Flow.svc_edit_min,'max_gb':Flow.svc_edit_max,'discount_from_gb':Flow.svc_edit_discount_from,'discount_rate':Flow.svc_edit_discount_rate,'description':Flow.svc_edit_description}
   if field not in states: return await c.message.answer('فیلد ویرایش نامعتبر است.')
   await state.clear()
   await state.update_data(edit_service=code,edit_field=field)
   await state.set_state(states[field])
   prompts={'months':'مدت جدید را بین ۱ تا ۳۶ ماه وارد کنید:','rate':'قیمت جدید هر گیگ در هر ماه را به تومان وارد کنید:','min_gb':'حداقل حجم جدید را بین ۱ تا ۱۰۰۰ گیگ وارد کنید:','max_gb':'حداکثر حجم جدید را بین ۰ تا ۱۰۰۰ گیگ وارد کنید؛ صفر یعنی بدون سقف:','discount_from_gb':'آستانه تخفیف را وارد کنید؛ مثلاً ۵۰ گیگ. صفر یعنی غیرفعال:','discount_rate':'نرخ تخفیفی هر گیگ در ماه را وارد کنید؛ باید کمتر از نرخ پایه باشد:','description':'توضیحات جدید را تا ۱۰۰۰ نویسه ارسال کنید. برای پاک‌کردن توضیحات /clear را بفرستید:'}
   return await c.message.answer(prompts[field])
  if action.startswith('svcsetinbound:'):
   parts=action.split(':')
   if len(parts)!=4: return await c.message.answer('درخواست تغییر Inbound نامعتبر است.')
   code,iid_raw,proto=parts[1],parts[2],parts[3]
   try:
    iid=int(iid_raw); obj=await panel.get_inbound(iid)
    if not obj.get('enable') or str(obj.get('protocol','')).lower()!=proto: raise ValueError('Inbound انتخابی فعال نیست یا نوع آن تغییر کرده است.')
    await update_dynamic_service(cfg.database_path,code,'protocol',proto)
    await update_dynamic_service(cfg.database_path,code,'inbound_id',iid)
    return await c.message.answer(f'Inbound سرویس به #{iid} تغییر کرد.',reply_markup=kb([[('بازگشت به سرویس','admin:svc:'+code)],[('مدیریت سرویس‌ها','admin:services')]]))
   except Exception as e: return await c.message.answer('تغییر Inbound انجام نشد: '+escape(str(e)[:250]))
  if action.startswith('svcsettransport:'):
   parts=action.split(':')
   if len(parts)!=3 or parts[2] not in ('tcp','udp'): return await c.message.answer('درخواست نوع اتصال نامعتبر است.')
   code,transport=parts[1],parts[2]
   n=await update_dynamic_service(cfg.database_path,code,'transport',transport)
   return await c.message.answer('نوع اتصال سرویس ذخیره شد.' if n else 'سرویس پیدا نشد.',reply_markup=kb([[('بازگشت به سرویس','admin:svc:'+code)],[('مدیریت سرویس‌ها','admin:services')]]))
  if action.startswith('svctoggle:'):
   code=action.split(':',1)[1]; rows=await dynamic_services(cfg.database_path,False); x=next((z for z in rows if z['code']==code),None)
   if not x: return await c.message.answer('سرویس پیدا نشد.',reply_markup=kb([[('مدیریت سرویس‌ها','admin:services')]]))
   n=await update_dynamic_service(cfg.database_path,code,'enabled',0 if x['enabled'] else 1)
   return await c.message.answer('وضعیت سرویس تغییر کرد.' if n else 'تغییر وضعیت انجام نشد.',reply_markup=kb([[('مدیریت سرویس‌ها','admin:services')]]))
  if action.startswith('svcdel:'):
   code=action.split(':',1)[1]
   return await c.message.answer('حذف این سرویس تأیید شود؟',reply_markup=kb([[('تأیید حذف','admin:svcdelconfirm:'+code),('انصراف','admin:svcdelcancel:'+code)]]))
  if action.startswith('svcdelcancel:'):
   code=action.split(':',1)[1]
   return await c.message.answer('حذف لغو شد.',reply_markup=kb([[('بازگشت به سرویس','admin:svc:'+code)],[('مدیریت سرویس‌ها','admin:services')]]))
  if action.startswith('svcdelconfirm:'):
   code=action.split(':',1)[1]; n=await delete_dynamic_service(cfg.database_path,code)
   return await c.message.answer('سرویس غیرفعال شد؛ سوابق آن حفظ شدند.' if n else 'سرویس پیدا نشد.',reply_markup=kb([[('مدیریت سرویس‌ها','admin:services')]]))
  if action=='plans':
   rows=await all_plans(cfg.database_path); buttons=[]
   for p in rows:
    status='🟢' if p['enabled'] else '🔴'; buttons.append([(f"{status} {p['code']} | {p['price']:,} تومان",f"admin:plan:{p['code']}")])
    buttons.append([('🔢 تعیین شماره ترتیب',f"admin:ord:set:p:{p['code']}")])
   buttons.append([('➕ افزودن پلن ثابت','admin:staticadd')]); buttons.append([('⬅️ بازگشت','admin:home')])
   return await c.message.answer('مدیریت پلن‌ها (برای ویرایش هر پلن انتخاب کنید):',reply_markup=kb(buttons))
  if action=='staticadd':
   await state.clear()
   try: entries=await panel.list_inbounds()
   except Exception as e: return await c.message.answer('دریافت Inboundها ناموفق بود: '+escape(str(e)[:250]))
   buttons=[]
   for entry in entries:
    proto=str(entry.get('protocol') or '').lower()
    if proto in SUPPORTED_PROTOCOLS and entry.get('enable'):
     buttons.append([(f"#{entry.get('id')} {proto.upper()}:{entry.get('port','-')}",f"admin:staticproto:{entry.get('id')}:{proto}")])
   buttons.append([('لغو','admin:plans')])
   return await c.message.answer('Inbound پلن ثابت را انتخاب کنید:',reply_markup=kb(buttons))
  if action.startswith('staticproto:'):
   parts=action.split(':')
   if len(parts)!=3: return await c.message.answer('Inbound پلن نامعتبر است.')
   iid=int(parts[1]); proto=parts[2]
   try:
    obj=await panel.get_inbound(iid)
    if not obj.get('enable') or str(obj.get('protocol','')).lower()!=proto: raise ValueError('Inbound غیرفعال یا نامعتبر است.')
   except Exception as e: return await c.message.answer('Inbound پلن معتبر نیست: '+escape(str(e)[:250]))
   await state.clear()
   static_plan={'protocol':proto,'inbound_id':iid,'transport':'udp'}
   await state.update_data(static_plan=static_plan)
   if proto=='openvpn':
    return await c.message.answer('نوع اتصال این پلن را مدیر انتخاب می‌کند:',reply_markup=kb([[('OpenVPN UDP','admin:statictransport:udp'),('OpenVPN TCP','admin:statictransport:tcp')],[('لغو','admin:plans')]]))
   await state.set_state(Flow.static_plan_volume)
   return await c.message.answer(f'Inbound #{iid} انتخاب شد. حجم پلن را به گیگابایت وارد کنید؛ برای نامحدود عدد ۰ را بفرستید (حداکثر ۱۰۰۰):')
  if action.startswith('statictransport:'):
   transport=action.split(':',1)[1]
   if transport not in ('tcp','udp'): return await c.message.answer('نوع اتصال نامعتبر است.')
   data=await state.get_data(); x=data.get('static_plan')
   if not x or x.get('protocol')!='openvpn': return await c.message.answer('فرایند ساخت پلن منقضی شده است.')
   x['transport']=transport; await state.update_data(static_plan=x); await state.set_state(Flow.static_plan_volume)
   return await c.message.answer(f'OpenVPN {transport.upper()} انتخاب شد. حجم پلن را به گیگابایت وارد کنید؛ برای نامحدود عدد ۰ را بفرستید:')
  if action.startswith('planinbound:'):
   code=action.split(':',1)[1]
   try: entries=await panel.list_inbounds()
   except Exception as e: return await c.message.answer('دریافت Inboundها ناموفق بود: '+escape(str(e)[:250]))
   buttons=[]
   for entry in entries:
    proto=str(entry.get('protocol') or '').lower()
    if proto in SUPPORTED_PROTOCOLS and entry.get('enable'):
     buttons.append([(f"#{entry.get('id')} {proto.upper()}:{entry.get('port','-')}",f"admin:plansetinbound:{code}:{entry.get('id')}:{proto}")])
   buttons.append([('لغو','admin:plan:'+code)])
   return await c.message.answer('Inbound جدید پلن را انتخاب کنید:',reply_markup=kb(buttons))
  if action.startswith('plansetinbound:'):
   parts=action.split(':')
   if len(parts)!=4: return await c.message.answer('درخواست تغییر Inbound نامعتبر است.')
   code,iid_raw,proto=parts[1],parts[2],parts[3]
   try:
    iid=int(iid_raw); obj=await panel.get_inbound(iid)
    if not obj.get('enable') or str(obj.get('protocol','')).lower()!=proto: raise ValueError('Inbound انتخابی فعال یا معتبر نیست.')
    async with connect(cfg.database_path) as db:
     cur=await db.execute('UPDATE plans SET protocol=?,inbound_id=? WHERE code=?',(proto,iid,code)); await db.commit()
    if not cur.rowcount: raise ValueError('پلن پیدا نشد.')
    return await c.message.answer(f'Inbound پلن به #{iid} تغییر کرد.',reply_markup=kb([[('بازگشت به پلن','admin:plan:'+code)],[('مدیریت پلن‌ها','admin:plans')]]))
   except Exception as e: return await c.message.answer('تغییر Inbound انجام نشد: '+escape(str(e)[:250]))
  if action.startswith('plantransport:'):
   code=action.split(':',1)[1]; rows=await all_plans(cfg.database_path); p=next((z for z in rows if z['code']==code),None)
   if not p: return await c.message.answer('پلن پیدا نشد.')
   if p['protocol']!='openvpn': return await c.message.answer('این گزینه فقط برای پلن OpenVPN است.')
   return await c.message.answer('نوع اتصال پلن را انتخاب کنید:',reply_markup=kb([[('UDP',f'admin:plansettransport:{code}:udp'),('TCP',f'admin:plansettransport:{code}:tcp')],[('لغو','admin:plan:'+code)]]))
  if action.startswith('plansettransport:'):
   parts=action.split(':')
   if len(parts)!=3 or parts[2] not in ('tcp','udp'): return await c.message.answer('درخواست نامعتبر است.')
   code,transport=parts[1],parts[2]
   async with connect(cfg.database_path) as db:
    cur=await db.execute('UPDATE plans SET transport=? WHERE code=?',(transport,code)); await db.commit()
   return await c.message.answer('نوع اتصال پلن ذخیره شد.' if cur.rowcount else 'پلن پیدا نشد.',reply_markup=kb([[('بازگشت به پلن','admin:plan:'+code)],[('مدیریت پلن‌ها','admin:plans')]]))
  if action=='branding':
   name=await get_setting(cfg.database_path,'brand_name','AMIN SALES')
   tagline=await get_setting(cfg.database_path,'brand_tagline','مدیریت یکپارچه فروش ربات تلگرام و وب‌پنل')
   primary=await get_setting(cfg.database_path,'brand_primary','#37E8EF')
   secondary=await get_setting(cfg.database_path,'brand_secondary','#A879FF')
   public_url=(await get_setting(cfg.database_path,'brand_public_url','')).strip() or os.getenv('WEB_PUBLIC_URL','')
   logo=await get_setting(cfg.database_path,'brand_logo_data','')
   return await c.message.answer(
    f"🎨 <b>شخصی‌سازی برند</b>\nنام: {escape(name)}\nشعار: {escape(tagline)}\nرنگ اصلی: <code>{escape(primary)}</code>\nرنگ دوم: <code>{escape(secondary)}</code>\nدامنه عمومی: <code>{escape(public_url or 'تنظیم نشده')}</code>\nلوگو: {'ثبت شده' if logo else 'ثبت نشده'}",
    reply_markup=kb([[('✏️ نام برند','admin:brandname'),('✏️ شعار','admin:brandtagline')],[('🎨 رنگ اصلی','admin:brandprimary'),('🎨 رنگ دوم','admin:brandsecondary')],[('🌐 دامنه عمومی','admin:brandurl')],[('🖼 ارسال لوگو','admin:brandlogo'),('🗑 حذف لوگو','admin:brandclearlogo')],[('⬅️ بازگشت','admin:home')]])
   )
  if action=='brandname':
   await state.set_state(Flow.brand_name); return await c.message.answer('نام برند را وارد کنید (۲ تا ۴۰ نویسه). لغو: /cancel')
  if action=='brandtagline':
   await state.set_state(Flow.brand_tagline); return await c.message.answer('شعار کوتاه برند را وارد کنید (حداکثر ۱۲۰ نویسه). لغو: /cancel')
  if action=='brandprimary':
   await state.set_state(Flow.brand_primary); return await c.message.answer('رنگ اصلی را با HEX وارد کنید؛ مثال #37E8EF. لغو: /cancel')
  if action=='brandsecondary':
   await state.set_state(Flow.brand_secondary); return await c.message.answer('رنگ دوم را با HEX وارد کنید؛ مثال #A879FF. لغو: /cancel')
  if action=='brandurl':
   await state.set_state(Flow.brand_public_url); return await c.message.answer('دامنه عمومی HTTPS پنل مشتری را وارد کنید یا برای استفاده از WEB_PUBLIC_URL مقدار /clear را بفرستید. لغو: /cancel')
  if action=='brandlogo':
   await state.set_state(Flow.brand_logo); return await c.message.answer('لوگوی PNG، JPEG یا WebP حداکثر ۲۵۰ کیلوبایت را به‌صورت عکس ارسال کنید. لغو: /cancel')
  if action=='brandclearlogo':
   await set_setting(cfg.database_path,'brand_logo_data',''); await set_setting(cfg.database_path,'brand_logo_mime','')
   return await c.message.answer('لوگوی برند حذف شد.',reply_markup=kb([[('بازگشت به شخصی‌سازی برند','admin:branding')]]))
  if action=='payment':
   manual_enabled=await get_setting(cfg.database_path,'manual_payment_enabled','0')
   card=await get_setting(cfg.database_path,'card_number',cfg.card_number)
   holder=await get_setting(cfg.database_path,'cardholder_name',cfg.cardholder_name)
   status='🟢 فعال' if manual_enabled=='1' else '🔴 غیرفعال'
   card_hint=('•••• •••• •••• '+str(card)[-4:] if len(str(card))>=4 else 'ثبت نشده')
   return await c.message.answer(
    f"💳 <b>تنظیمات پرداخت کارت‌به‌کارت</b>\nوضعیت: <b>{status}</b>\nشماره کارت: <code>{escape(card_hint)}</code>\nصاحب کارت: {escape(str(holder) or 'ثبت نشده')}\n\nمشتری هنگام خرید در ربات شماره کارت و مبلغ را می‌بیند و تصویر رسید را همان‌جا ارسال می‌کند. رسید در تلگرام و وب‌پنل برای بررسی مدیر نمایش داده می‌شود.",
    reply_markup=kb([[('💳 تنظیم کارت‌به‌کارت','admin:cardpayment')],[('⬅️ بازگشت','admin:home')]])
   )
  if action=='cardpayment':
   manual_enabled=await get_setting(cfg.database_path,'manual_payment_enabled','0')
   card=await get_setting(cfg.database_path,'card_number','')
   holder=await get_setting(cfg.database_path,'cardholder_name','')
   instructions=await get_setting(cfg.database_path,'payment_instructions','')
   status='🟢 فعال' if manual_enabled=='1' else '🔴 غیرفعال'
   card_hint=('•••• •••• •••• '+card[-4:] if len(card)>=4 else 'ثبت نشده')
   toggle=('admin:carddisable' if manual_enabled=='1' else 'admin:cardenable')
   toggle_label=('⛔ غیرفعال‌کردن کارت‌به‌کارت' if manual_enabled=='1' else '🟢 فعال‌کردن کارت‌به‌کارت')
   return await c.message.answer(
    f"💳 <b>تنظیم کارت‌به‌کارت برای ربات و وب‌پنل</b>\nوضعیت: {status}\nشماره کارت: <code>{escape(card_hint)}</code>\nصاحب کارت: {escape(holder or 'ثبت نشده')}\nراهنما: {escape(instructions or 'ثبت نشده')}\n\nتا زمانی که مدیر رسید را بررسی و تأیید نکند، سرویسی تحویل نمی‌شود.",
    reply_markup=kb([[('✏️ ثبت/تغییر شماره کارت','admin:cardnumber')],[('✏️ نام صاحب کارت','admin:cardholder')],[('📝 راهنمای پرداخت','admin:paymenttext')],[(toggle_label,toggle)],[('⬅️ بازگشت به پرداخت‌ها','admin:payment')]])
   )
  if action in ('cardenable','carddisable'):
   if action=='cardenable':
    card=await get_setting(cfg.database_path,'card_number','')
    holder=await get_setting(cfg.database_path,'cardholder_name','')
    digits=''.join(ch for ch in card if ch.isdigit())
    if len(digits)!=16 or not holder.strip():
     return await c.message.answer('برای فعال‌سازی ابتدا شماره کارت ۱۶ رقمی و نام صاحب کارت را کامل ثبت کنید.',reply_markup=kb([[('تنظیم کارت‌به‌کارت','admin:cardpayment')]]))
    await set_setting(cfg.database_path,'manual_payment_enabled','1')
    message='کارت‌به‌کارت برای ربات و وب‌پنل فعال شد؛ رسیدها در هر دو مسیر قابل بررسی هستند.'
   else:
    await set_setting(cfg.database_path,'manual_payment_enabled','0')
    message='کارت‌به‌کارت غیرفعال شد؛ اطلاعات ذخیره‌شده حذف نشدند.'
   return await c.message.answer(message,reply_markup=kb([[('مشاهده تنظیمات کارت‌به‌کارت','admin:cardpayment')],[('بازگشت به پرداخت‌ها','admin:payment')]]))
  if action=='cardnumber':
   await state.set_state(Flow.card_number)
   return await c.message.answer('شماره کارت مقصد ۱۶ رقمی را ارسال کنید. برای لغو /cancel')
  if action=='cardholder':
   await state.set_state(Flow.cardholder)
   return await c.message.answer('نام صاحب کارت را ارسال کنید (۲ تا ۱۰۰ نویسه). برای لغو /cancel')
  if action=='paymenttext':
   await state.set_state(Flow.payment_text)
   return await c.message.answer('راهنمای پرداخت را ارسال کنید (حداکثر ۱۰۰۰ نویسه). برای لغو /cancel')
  if action=='orders':
   rows=await orders_review(cfg.database_path)
   if not rows: return await c.message.answer('سفارش در انتظار بررسی وجود ندارد.')
   for o in rows:
    text=f"سفارش #{o['id']}\nکاربر: {o['telegram_id']}\nنام: {o['username']}\nپروتکل: {order_display_label(o)}\nمبلغ: {o['amount']:,} تومان"
    if o['status']=='provisioning_unknown':
     text += "\n⚠️ وضعیت ساخت در پنل نامشخص است؛ ابتدا وجود حساب را در پنل بررسی کنید."
     markup=None
    else:
     markup=kb([[('✅ تأیید و ساخت حساب','approve:'+str(o['id'])),('❌ رد رسید','reject:'+str(o['id']))]])
    await c.message.answer(text,reply_markup=markup)
    if o['receipt_file_id']:
     try: await bot.send_photo(c.from_user.id,o['receipt_file_id'])
     except Exception: pass
   return
  if action=='users':
   rows=await recent_users(cfg.database_path); return await c.message.answer('\n'.join(f"{r['telegram_id']} @{r['username'] or '-'} | حساب‌ها: {r['account_count']}" for r in rows) or 'کاربری نیست')
  if action=='stats':
   u,a,s,o=await stats(cfg.database_path); return await c.message.answer(f'کاربران: {u}\nحساب فعال: {a}\nفروش تأییدشده: {s:,} تومان\nکل سفارش‌ها: {o}')
  if action=='backup':
   from datetime import datetime
   dest=cfg.database_path+'.backup-'+datetime.now().strftime('%Y%m%d-%H%M%S'); shutil.copy2(cfg.database_path,dest)
   return await c.message.answer_document(__import__('aiogram').types.FSInputFile(dest),caption='نسخه پشتیبان دیتابیس')
  if action=='broadcast': await state.set_state(Flow.broadcast); return await c.message.answer('متن پیام همگانی را بفرستید:')
  if action.startswith('plan:'):
   code=action[5:]; rows=await all_plans(cfg.database_path); p=next((x for x in rows if x['code']==code),None)
   if not p: return await c.message.answer('پلن پیدا نشد.')
   description=str(p['description'] or '').strip() or 'ثبت نشده'
   return await c.message.answer(f"پلن {code}\nInbound: #{p['inbound_id']}\nنوع اتصال: {p['transport'].upper() if p['protocol']=='openvpn' else '-'}\nقیمت: {p['price']:,}\nحجم: {volume_display_label(p['volume_gb'])}\nمدت: {persian_number(p['months'])} ماه\nتوضیحات: {escape(description)}\nوضعیت: {'فعال' if p['enabled'] else 'غیرفعال'}",reply_markup=kb([[('🌐 تغییر Inbound',f'admin:planinbound:{code}')],[('🔀 تغییر TCP/UDP',f'admin:plantransport:{code}')],[('📝 ویرایش توضیحات',f'admin:plandescr:{code}')],[('نمایش توضیحات: '+('روشن' if int(p['show_description'] or 0) else 'خاموش'),f'admin:planshow:{code}')],[('💵 تغییر قیمت',f'admin:price:{code}'),(('🔴 غیرفعال‌کردن' if p['enabled'] else '🟢 فعال‌کردن'),f'admin:toggle:{code}')],[('🗑 حذف پلن',f'admin:delete:{code}')],[('⬅️ بازگشت','admin:plans')]]))
  if action.startswith('planshow:'):
   code=action[len('planshow:'):]
   async with connect(cfg.database_path) as db:
    cur=await db.execute("UPDATE plans SET show_description=CASE WHEN show_description=1 THEN 0 ELSE 1 END WHERE code=?",(code,))
    await db.commit()
   if not cur.rowcount: return await c.message.answer('پلن پیدا نشد.')
   return await c.message.answer('وضعیت نمایش توضیحات تغییر کرد.',reply_markup=kb([[('بازگشت به پلن','admin:plan:'+code)],[('مدیریت پلن‌ها','admin:plans')]]))
  if action.startswith('plandescr:'):
   code=action[len('plandescr:'):]; rows=await all_plans(cfg.database_path); p=next((x for x in rows if x['code']==code),None)
   if not p: return await c.message.answer('پلن پیدا نشد.')
   await state.update_data(plan_code=code); await state.set_state(Flow.plan_description)
   return await c.message.answer('توضیحات جدید پلن را وارد کنید (حداکثر ۱۰۰۰ نویسه). برای پاک‌کردن /clear و برای لغو /cancel را بفرستید:')
  if action.startswith('price:'):
   code=action[6:]; await state.update_data(plan_code=code); await state.set_state(Flow.plan_price); return await c.message.answer('قیمت جدید را فقط به تومان و به‌صورت عدد ارسال کنید:')
  if action.startswith('toggle:'):
   code=action[7:]; rows=await all_plans(cfg.database_path); p=next((x for x in rows if x['code']==code),None)
   if not p: return await c.message.answer('پلن پیدا نشد.',reply_markup=kb([[('مدیریت پلن‌ها','admin:plans')]]))
   n=await set_plan_enabled(cfg.database_path,code,not bool(p['enabled']))
   return await c.message.answer('وضعیت پلن تغییر کرد.' if n else 'تغییر انجام نشد.',reply_markup=kb([[('مدیریت پلن‌ها','admin:plans')]]))
  if action.startswith('delete:'):
   code=action[7:]
   return await c.message.answer('حذف این پلن تأیید شود؟',reply_markup=kb([[('تأیید حذف','admin:deleteconfirm:'+code),('انصراف','admin:deletecancel:'+code)]]))
  if action.startswith('deletecancel:'):
   code=action[len('deletecancel:'):]
   return await c.message.answer('حذف لغو شد.',reply_markup=kb([[('بازگشت به پلن','admin:plan:'+code)],[('مدیریت پلن‌ها','admin:plans')]]))
  if action.startswith('deleteconfirm:'):
   code=action[len('deleteconfirm:'):]; n=await delete_plan(cfg.database_path,code)
   msg='پلن از فهرست به‌طور کامل حذف شد؛ سوابق سفارش‌های قبلی حفظ شدند.' if n else 'پلن پیدا نشد یا قبلاً حذف شده است.'
   return await c.message.answer(msg,reply_markup=kb([[('مدیریت پلن‌ها','admin:plans')]]))
 @dp.message(Flow.static_plan_volume)
 async def static_plan_volume(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  t=(m.text or '').strip()
  if not t.isdigit() or not 0 <= int(t) <= 1000:
   return await m.answer('حجم باید عددی بین ۰ تا ۱۰۰۰ باشد؛ صفر یعنی نامحدود.')
  d=await state.get_data(); x=d.get('static_plan',{})
  x['volume_gb']=int(t); await state.update_data(static_plan=x)
  await state.set_state(Flow.static_plan_months)
  await m.answer('مدت اعتبار را به ماه وارد کنید (۱ تا ۳۶):')

 @dp.message(Flow.static_plan_months)
 async def static_plan_months(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  t=(m.text or '').strip()
  if not t.isdigit() or not 1 <= int(t) <= 36:
   return await m.answer('مدت باید بین ۱ تا ۳۶ ماه باشد.')
  d=await state.get_data(); x=d.get('static_plan',{})
  x['months']=int(t); await state.update_data(static_plan=x)
  await state.set_state(Flow.static_plan_price)
  await m.answer('قیمت نهایی پلن را به تومان وارد کنید:')

 @dp.message(Flow.static_plan_price)
 async def static_plan_price(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  t=(m.text or '').strip()
  if not t.isdigit() or not 0 <= int(t) <= 1000000000000:
   return await m.answer('قیمت باید عددی بین صفر تا یک تریلیون تومان باشد.')
  d=await state.get_data(); x=d.get('static_plan',{})
  x['price']=int(t); await state.update_data(static_plan=x); await state.set_state(Flow.static_plan_description)
  return await m.answer('توضیحات پلن را وارد کنید (حداکثر ۱۰۰۰ نویسه). برای بدون توضیح بودن - را بفرستید:')

 @dp.message(Flow.static_plan_description)
 async def static_plan_description(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('ساخت پلن لغو شد.')
  description='' if raw in ('-','/skip') else raw
  if len(description)>1000: return await m.answer('توضیحات حداکثر ۱۰۰۰ نویسه باشد.')
  d=await state.get_data(); x=d.get('static_plan',{})
  if not all(k in x for k in ('protocol','inbound_id','volume_gb','months','price')):
   await state.clear(); return await m.answer('اطلاعات ساخت پلن ناقص است؛ دوباره شروع کنید.')
  import secrets
  code='plan'+secrets.token_hex(4)
  async with connect(cfg.database_path) as db:
   await db.execute('INSERT INTO plans(code,protocol,inbound_id,volume_gb,months,price,enabled,transport,description) VALUES(?,?,?,?,?,?,1,?,?)',(code,x['protocol'],x['inbound_id'],x['volume_gb'],x['months'],x['price'],x.get('transport','udp'),description))
   await db.commit()
  await state.clear()
  volume='نامحدود' if x['volume_gb']==0 else f"{volume_display_label(x['volume_gb'])}"
  await m.answer(f"پلن ثابت ساخته شد.\nکد: {code}\nInbound: #{x['inbound_id']}\nپروتکل: {protocol_display_label(x['protocol'])}{(' '+x.get('transport','udp').upper()) if x['protocol']=='openvpn' else ''}\nحجم: {volume}\nمدت: {x['months']} ماه\nقیمت: {int(x['price']):,} تومان\nتوضیحات: {escape(description) if description else 'ثبت نشده'}",reply_markup=kb([[('📦 مدیریت پلن‌های ثابت','admin:plans')],[('⚙️ منوی مدیریت','admin:home')]]))

 @dp.message(Flow.svc_months)
 async def svc_months(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  t=(m.text or '').strip()
  if not t.isdigit() or int(t)<1 or int(t)>36: return await m.answer('مدت را بین ۱ تا ۳۶ ماه وارد کنید.')
  d=await state.get_data(); x=d.get('newsvc',{}); x['months']=int(t); await state.update_data(newsvc=x); await state.set_state(Flow.svc_rate); await m.answer('قیمت هر گیگابایت برای هر ماه را به تومان وارد کنید؛ مثال ۷۰۰۰:')
 @dp.message(Flow.svc_rate)
 async def svc_rate(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  t=(m.text or '').strip()
  if not t.isdigit() or not 1 <= int(t) <= 10000000: return await m.answer('قیمت باید بین ۱ تا ۱۰ میلیون تومان باشد.')
  d=await state.get_data()
  if d.get('newsvc'):
   x=d['newsvc']; x['rate']=int(t); await state.update_data(newsvc=x); await state.set_state(Flow.svc_min); await m.answer('حداقل حجم مجاز به گیگابایت را وارد کنید؛ مثال ۱:')
  else:
   code=d.get('edit_service'); n=await update_dynamic_service(cfg.database_path,code,'rate',int(t)); await state.clear(); await m.answer('قیمت هر گیگ ذخیره شد.' if n else 'سرویس پیدا نشد.',reply_markup=kb([[('↩️ بازگشت به سرویس','admin:svc:'+code)],[('مدیریت سرویس‌ها','admin:services')]]))
 @dp.message(Flow.svc_min)
 async def svc_min(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  t=(m.text or '').strip()
  if not t.isdigit() or not 1 <= int(t) <= 1000: return await m.answer('حداقل حجم باید بین ۱ تا ۱۰۰۰ گیگ باشد.')
  d=await state.get_data(); x=d['newsvc']; x['min_gb']=int(t); await state.update_data(newsvc=x); await state.set_state(Flow.svc_max); await m.answer('حداکثر حجم مجاز به گیگابایت را وارد کنید؛ مثال ۱۰۰۰:')
 @dp.message(Flow.svc_max)
 async def svc_max(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  t=(m.text or '').strip()
  if not t.isdigit() or not 0 <= int(t) <= 1000: return await m.answer('حداکثر حجم باید بین ۰ تا ۱۰۰۰ گیگ باشد؛ صفر یعنی بدون سقف.')
  d=await state.get_data(); x=d['newsvc']; x['max_gb']=int(t)
  if x['max_gb'] and x['max_gb']<x['min_gb']: return await m.answer('حداکثر حجم باید صفر یا برابر/بزرگ‌تر از حداقل باشد.')
  await state.update_data(newsvc=x); await state.set_state(Flow.svc_description)
  return await m.answer('توضیحات سرویس را ارسال کنید (حداکثر ۱۰۰۰ نویسه). برای بدون توضیح بودن، فقط - را بفرستید:')
 @dp.message(Flow.svc_description)
 async def svc_description(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('ساخت سرویس لغو شد.')
  description='' if raw=='-' else raw
  if len(description)>1000: return await m.answer('توضیحات حداکثر ۱۰۰۰ نویسه باشد.')
  d=await state.get_data(); x=d.get('newsvc') or {}
  import secrets
  code='svc'+secrets.token_hex(4)
  await add_dynamic_service(cfg.database_path,code,x['protocol'],x['months'],x['rate'],x['min_gb'],x['max_gb'],x.get('inbound_id',0),x.get('transport','udp'),description,50 if int(x['rate'])>7500 else 0,7500 if int(x['rate'])>7500 else 0); await state.clear()
  await m.answer(f"سرویس ساخته شد.\nInbound: #{x.get('inbound_id',0)}\nپروتکل: {protocol_display_label(x['protocol'])}{(' '+x.get('transport','udp').upper()) if x['protocol']=='openvpn' else ''}\nمدت: {x['months']} ماه\nهر گیگ در ماه: {x['rate']:,} تومان\nمحدوده حجم: {persian_number(x['min_gb'])} تا {persian_number(x['max_gb']) if int(x['max_gb'] or 0)>0 else 'بدون سقف'} گیگابایت",reply_markup=kb([[('📦 مدیریت سرویس‌ها','admin:services')],[('⚙️ منوی مدیریت','admin:home')]]))

 @dp.message(Flow.svc_edit_description)
 async def save_service_description(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  raw=(m.text or '').strip(); data=await state.get_data(); code=data.get('edit_service')
  if raw=='/cancel': await state.clear(); return await m.answer('ویرایش توضیحات لغو شد.')
  description='' if raw=='/clear' else raw
  if len(description)>1000: return await m.answer('توضیحات حداکثر ۱۰۰۰ نویسه باشد.')
  n=await update_dynamic_service(cfg.database_path,code,'description',description)
  await state.clear()
  return await m.answer('توضیحات سرویس ذخیره شد.' if n else 'سرویس پیدا نشد.',reply_markup=kb([[('↩️ بازگشت به سرویس','admin:svc:'+str(code))],[('مدیریت سرویس‌ها','admin:services')]]))

 async def save_service_edit(m:Message,state,field):
  if not admin(m.from_user.id):
   await state.clear()
   return await m.answer('دسترسی ندارید.')
  raw=(m.text or '').strip()
  if not raw.isdigit():
   return await m.answer('لطفاً فقط عدد ارسال کنید.')
  value=int(raw)
  limits={'months':(1,36),'rate':(1,10000000),'min_gb':(1,1000),'max_gb':(0,1000),'discount_from_gb':(0,10000),'discount_rate':(0,10000000)}
  low,high=limits[field]
  if not low <= value <= high:
   return await m.answer(f'مقدار باید بین {low} و {high} باشد.')
  data=await state.get_data()
  code=data.get('edit_service')
  rows=await dynamic_services(cfg.database_path,False)
  x=next((z for z in rows if z['code']==code),None)
  if not x:
   await state.clear()
   return await m.answer('سرویس پیدا نشد.')
  if field=='min_gb' and int(x['max_gb'] or 0)>0 and value>int(x['max_gb']):
   return await m.answer('حداقل حجم نمی‌تواند از حداکثر حجم بیشتر باشد.')
  if field=='max_gb' and value!=0 and value<x['min_gb']:
   return await m.answer('حداکثر حجم نمی‌تواند از حداقل حجم کمتر باشد.')
  if field=='discount_rate' and value and value>=int(x['rate']):
   return await m.answer('نرخ تخفیفی باید از نرخ پایه کمتر باشد.')
  if field=='discount_from_gb' and value>0 and not (0<int(x['discount_rate'] or 0)<int(x['rate'])):
   return await m.answer('ابتدا نرخ تخفیفی معتبر را تنظیم کنید.')
  if field=='discount_from_gb' and value==0:
   await update_dynamic_service(cfg.database_path,code,'discount_rate',0)
  n=await update_dynamic_service(cfg.database_path,code,field,value)
  await state.clear()
  if not n:
   return await m.answer('تغییر ذخیره نشد؛ سرویس پیدا نشد.')
  return await m.answer('تغییر با موفقیت ذخیره شد.',reply_markup=kb([[('↩️ بازگشت به سرویس','admin:svc:'+code)],[('مدیریت سرویس‌ها','admin:services')]]))

 @dp.message(Flow.svc_edit_months)
 async def save_edit_months(m:Message,state):
  await save_service_edit(m,state,'months')

 @dp.message(Flow.svc_edit_rate)
 async def save_edit_rate(m:Message,state):
  await save_service_edit(m,state,'rate')

 @dp.message(Flow.svc_edit_min)
 async def save_edit_min(m:Message,state):
  await save_service_edit(m,state,'min_gb')

 @dp.message(Flow.svc_edit_max)
 async def save_edit_max(m:Message,state):
  await save_service_edit(m,state,'max_gb')

 @dp.message(Flow.svc_edit_discount_from)
 async def save_edit_discount_from(m:Message,state):
  await save_service_edit(m,state,'discount_from_gb')

 @dp.message(Flow.svc_edit_discount_rate)
 async def save_edit_discount_rate(m:Message,state):
  await save_service_edit(m,state,'discount_rate')

 @dp.message(Flow.welcome_text)
 async def save_welcome_text(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  value=(m.text or '').strip()
  if value=='/cancel':
   await state.clear(); return await m.answer('ویرایش متن خوش‌آمدگویی لغو شد.')
  if not value or len(value)>3500: return await m.answer('متن باید بین ۱ تا ۳۵۰۰ کاراکتر باشد.')
  await set_setting(cfg.database_path,'welcome_message',value)
  await state.clear()
  return await m.answer('متن خوش‌آمدگویی ذخیره شد. از این پس در /start نمایش داده می‌شود.',reply_markup=kb([[('⚙️ منوی مدیریت','admin:home')]]))

 @dp.message(Flow.rep_brand_name)
 async def save_representative_brand_name(m:Message,state):
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear()
   return await m.answer('تنظیم نام برند لغو شد.')
  try:
   value=validate_brand_name(raw)
  except ValueError as exc:
   return await m.answer(str(exc))
  data=await state.get_data()
  admin_rep_id=data.get('rep_brand_admin_id')
  if admin_rep_id is not None:
   if not admin(m.from_user.id):
    await state.clear()
    return await m.answer('دسترسی ندارید.')
   rid=int(admin_rep_id)
  else:
   rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
   if not rep:
    await state.clear()
    return await m.answer('حساب نمایندگی معتبر پیدا نشد.')
   rid=int(rep['id'])
  async with connect(cfg.database_path) as db:
   cur=await db.execute("UPDATE representatives SET brand_name=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",(value,rid))
   await db.commit()
  await state.clear()
  if not cur.rowcount:
   return await m.answer('نماینده پیدا نشد.')
  await m.answer('نام برند اختصاصی ذخیره شد. از این پس مشتریان لینک شما این نام را در فروشگاه می‌بینند.',reply_markup=kb([[('🏢 پنل نماینده','repbot:home')],[('⚙️ مدیریت نمایندگان','admin:representatives')]] if admin(m.from_user.id) else [[('🏢 پنل نماینده','repbot:home')]]))

 @dp.message(Flow.brand_name)
 async def save_brand_name(m:Message,state):
  if not admin(m.from_user.id): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('تغییر نام برند لغو شد.')
  try: value=validate_brand_name(raw)
  except ValueError as e: return await m.answer(str(e))
  await set_setting(cfg.database_path,'brand_name',value); await state.clear()
  await m.answer('نام برند ذخیره شد.',reply_markup=kb([[('شخصی‌سازی برند','admin:branding')]]))

 @dp.message(Flow.brand_tagline)
 async def save_brand_tagline(m:Message,state):
  if not admin(m.from_user.id): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('تغییر شعار لغو شد.')
  try: value=validate_brand_tagline(raw)
  except ValueError as e: return await m.answer(str(e))
  await set_setting(cfg.database_path,'brand_tagline',value); await state.clear()
  await m.answer('شعار برند ذخیره شد.',reply_markup=kb([[('شخصی‌سازی برند','admin:branding')]]))

 @dp.message(Flow.brand_primary)
 async def save_brand_primary(m:Message,state):
  if not admin(m.from_user.id): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('تغییر رنگ اصلی لغو شد.')
  try: value=validate_hex_color(raw)
  except ValueError as e: return await m.answer(str(e))
  await set_setting(cfg.database_path,'brand_primary',value); await state.clear()
  await m.answer('رنگ اصلی ذخیره شد.',reply_markup=kb([[('شخصی‌سازی برند','admin:branding')]]))

 @dp.message(Flow.brand_secondary)
 async def save_brand_secondary(m:Message,state):
  if not admin(m.from_user.id): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('تغییر رنگ دوم لغو شد.')
  try: value=validate_hex_color(raw)
  except ValueError as e: return await m.answer(str(e))
  await set_setting(cfg.database_path,'brand_secondary',value); await state.clear()
  await m.answer('رنگ دوم ذخیره شد.',reply_markup=kb([[('شخصی‌سازی برند','admin:branding')]]))

 @dp.message(Flow.brand_public_url)
 async def save_brand_public_url(m:Message,state):
  if not admin(m.from_user.id): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('تغییر دامنه لغو شد.')
  if raw=='/clear': value=''
  else:
   try: value=validate_public_url(raw)
   except ValueError as e: return await m.answer(str(e))
  await set_setting(cfg.database_path,'brand_public_url',value); await state.clear()
  await m.answer('دامنه عمومی ذخیره شد. برای کارکرد لینک مشتری، DNS و HTTPS سرور باید از قبل آماده باشند.',reply_markup=kb([[('شخصی‌سازی برند','admin:branding')]]))

 @dp.message(Flow.brand_logo,F.photo)
 async def save_brand_logo(m:Message,state):
  if not admin(m.from_user.id): await state.clear(); return
  try:
   info=await bot.get_file(m.photo[-1].file_id)
   stream=await bot.download_file(info.file_path)
   stream.seek(0); mime,encoded=encode_brand_logo(stream.read(250*1024+1))
   await set_setting(cfg.database_path,'brand_logo_mime',mime)
   await set_setting(cfg.database_path,'brand_logo_data',encoded)
   await state.clear()
   await m.answer('لوگوی برند ذخیره شد.',reply_markup=kb([[('شخصی‌سازی برند','admin:branding')]]))
  except Exception as e:
   await m.answer('ذخیره لوگو ناموفق بود: '+escape(str(e)[:200]))

 @dp.message(Flow.brand_logo)
 async def save_brand_logo_other(m:Message,state):
  if (m.text or '').strip()=='/cancel':
   await state.clear(); return await m.answer('بارگذاری لوگو لغو شد.')
  await m.answer('لطفاً فایل لوگو را به‌صورت عکس PNG، JPEG یا WebP ارسال کنید.')

 @dp.message(Flow.card_number)
 async def save_card_number(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear(); return await m.answer('ثبت شماره کارت لغو شد.',reply_markup=kb([[('تنظیمات کارت‌به‌کارت','admin:cardpayment')]]))
  value=raw.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
  value=''.join(ch for ch in value if ch.isdigit())
  if len(value)!=16: return await m.answer('شماره کارت باید دقیقاً ۱۶ رقم باشد. دوباره ارسال کنید یا /cancel بزنید.')
  await set_setting(cfg.database_path,'card_number',value)
  await state.clear()
  await m.answer('شماره کارت ذخیره شد.',reply_markup=kb([[('ادامه تنظیم کارت‌به‌کارت','admin:cardpayment')]]))
 @dp.message(Flow.cardholder)
 async def save_cardholder(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return
  value=' '.join((m.text or '').strip().split())
  if value=='/cancel':
   await state.clear(); return await m.answer('ثبت نام صاحب کارت لغو شد.',reply_markup=kb([[('تنظیمات کارت‌به‌کارت','admin:cardpayment')]]))
  if not 2<=len(value)<=100: return await m.answer('نام صاحب کارت باید بین ۲ تا ۱۰۰ نویسه باشد. دوباره ارسال کنید یا /cancel بزنید.')
  await set_setting(cfg.database_path,'cardholder_name',value)
  await state.clear()
  await m.answer('نام صاحب کارت ذخیره شد.',reply_markup=kb([[('ادامه تنظیم کارت‌به‌کارت','admin:cardpayment')]]))
 @dp.message(Flow.payment_text)
 async def save_payment_text(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return
  value=(m.text or '').strip()
  if value=='/cancel':
   await state.clear(); return await m.answer('ثبت راهنمای پرداخت لغو شد.',reply_markup=kb([[('تنظیمات کارت‌به‌کارت','admin:cardpayment')]]))
  if value=='/clear': value=''
  if len(value)>1000: return await m.answer('راهنما حداکثر ۱۰۰۰ نویسه باشد. کوتاه‌تر ارسال کنید یا /cancel بزنید.')
  await set_setting(cfg.database_path,'payment_instructions',value)
  await state.clear()
  await m.answer('راهنمای پرداخت ذخیره شد.',reply_markup=kb([[('ادامه تنظیم کارت‌به‌کارت','admin:cardpayment')]]))
 @dp.message(Flow.plan_description)
 async def plan_description(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  raw=(m.text or '').strip(); data=await state.get_data(); code=data.get('plan_code')
  if raw=='/cancel': await state.clear(); return await m.answer('ویرایش توضیحات لغو شد.')
  description='' if raw=='/clear' else raw
  if len(description)>1000: return await m.answer('توضیحات حداکثر ۱۰۰۰ نویسه باشد.')
  async with connect(cfg.database_path) as db:
   cur=await db.execute('UPDATE plans SET description=? WHERE code=?',(description,code)); await db.commit()
  await state.clear()
  return await m.answer('توضیحات پلن ذخیره شد.' if cur.rowcount else 'پلن پیدا نشد.',reply_markup=kb([[('↩️ بازگشت به پلن','admin:plan:'+str(code))],[('مدیریت پلن‌ها','admin:plans')]]))

 @dp.message(Flow.plan_price)
 async def save_plan_price(m:Message,state):
  if not admin(m.from_user.id): return
  value=(m.text or '').strip(); data=await state.get_data()
  if not value.isdigit() or int(value)<0: return await m.answer('قیمت باید عدد صفر یا بیشتر باشد.')
  n=await set_price(cfg.database_path,data['plan_code'],int(value)); await state.clear(); await m.answer('قیمت پلن ذخیره شد.' if n else 'پلن پیدا نشد.')

 @dp.message(Command('id'))
 async def telegram_id_command(m:Message):
  await m.answer(f'شناسه تلگرام شما: <code>{m.from_user.id}</code>')

 @dp.message(Command('staff'))
 async def staff_command(m:Message):
  staff=await asyncio.to_thread(staff_for_telegram,cfg.database_path,m.from_user.id)
  if not staff: return await m.answer('حساب اپراتوری فعال و متصل به تلگرام پیدا نشد.')
  await m.answer('👨‍💻 پنل اپراتور',reply_markup=kb([[('باز کردن پنل اپراتور','tgstaff:home')]]))

 @dp.callback_query(F.data=='tgstaff:home')
 async def staff_home(c:CallbackQuery):
  await c.answer()
  staff=await asyncio.to_thread(staff_for_telegram,cfg.database_path,c.from_user.id)
  if not staff: return await c.message.answer('حساب اپراتوری فعال و متصل پیدا نشد.')
  perms=staff_permissions(staff); rows=[]
  if 'customers.view' in perms: rows.append([('👤 CRM مشتریان','tgadmin:crm')])
  if 'promotions.manage' in perms: rows.append([('🎟 تخفیف‌ها','tgadmin:promotions')])
  if 'support.manage' in perms: rows.append([('🎧 پشتیبانی','tgadmin:support:open')])
  if 'finance.view' in perms: rows.append([('📊 گزارش مالی','tgfinance:reports')])
  if 'finance.manage' in perms: rows.append([('💰 حسابداری','tgfinance:home')])
  if 'system.view' in perms: rows.append([('🖥 وضعیت سیستم','tgops:health')])
  if 'settings.manage' in perms: rows.append([('🔁 تمدید هوشمند','tgops:renewals'),('🤖 اتوماسیون فروش','tgops:automation')])
  rows.append([('🔄 بروزرسانی دسترسی‌ها','tgstaff:home')])
  if len(rows)==1: return await c.message.answer('برای حساب شما هیچ مجوز تلگرامی فعالی تعریف نشده است.')
  return await c.message.answer(f"👨‍💻 اپراتور: <b>{escape(staff['username'])}</b>\nدسترسی‌ها از حساب وب‌پنل خوانده می‌شوند.",reply_markup=kb(rows))

 @dp.message(Command('rep'))
 async def representative_command(m:Message):
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
  if not rep: return await m.answer('حساب نمایندگی فعالی به تلگرام شما متصل نیست. با مدیر فروشگاه تماس بگیرید.')
  await m.answer('🏢 پنل نماینده',reply_markup=kb([[('📊 داشبورد','repbot:home')],[('🎨 برند فروشگاه من','repbot:branding')],[('📦 سفارش‌ها','repbot:orders'),('👥 مشتریان','repbot:customers')],[('🧾 اشتراک‌ها','repbot:accounts'),('💳 کیف پول','repbot:finance')],[('📈 عملکرد','repbot:performance'),('🏷 قیمت‌نامه','repbot:prices')],[('➕ قیمت افزایش حجم','repbot:topupprice')],[('🧩 پلن‌های من','repbot:plans')],[('🔗 لینک اختصاصی','repbot:link')]]))

 @dp.callback_query(F.data.startswith('repbot:'))
 async def representative_bot_menu(c:CallbackQuery,state):
  await c.answer()
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,c.from_user.id)
  if not rep: return await c.message.answer('حساب نمایندگی فعال و متصل به تلگرام پیدا نشد.')
  rid=int(rep['id']); action=c.data.split(':',1)[1]
  if action=='plans':
   if not permission_enabled(rep,'sales'): return await c.message.answer('دسترسی مدیریت پلن‌ها فعال نیست.')
   async with connect(cfg.database_path) as db:
    rows=await (await db.execute('SELECT id,name,protocol,volume_gb,min_gb,max_gb,months,pricing_mode,price,enabled,show_description,sort_order FROM representative_plans WHERE representative_id=? ORDER BY sort_order,id',(rid,))).fetchall()
   lines=[]; buttons=[[('➕ ساخت پلن جدید','repplan:create')]]
   for p in rows:
    volume=(f"انتخاب حجم {p['min_gb']} تا {p['max_gb']}GB" if p['pricing_mode']=='per_gb' else ('نامحدود' if int(p['volume_gb'])==0 else f"{p['volume_gb']}GB"))
    price=(f"هر گیگ/ماه {int(p['price']):,}" if p['pricing_mode']=='per_gb' else f"{int(p['price']):,} تومان")
    lines.append(f"#{p['id']} · {escape(p['name'])} · {protocol_display_label(p['protocol'])} · {volume} · {p['months']} ماه · {price} · {'فعال' if p['enabled'] else 'غیرفعال'}")
    buttons.append([(f"{'⛔ غیرفعال‌کردن' if p['enabled'] else '✅ فعال‌کردن'} · {p['name'][:24]}",f"repplan:toggle:{p['id']}"),("نمایش توضیحات: روشن" if p['show_description'] else "نمایش توضیحات: خاموش",f"repplan:show:{p['id']}"),("🗑 حذف",f"repplan:delete:{p['id']}")])
    buttons.append([('🔢 تعیین شماره ترتیب',f"repplan:order:{p['id']}")])
   buttons.append([('بازگشت','repbot:home')])
   return await c.message.answer('<b>پلن‌های اختصاصی من</b>\n'+('\n'.join(lines) if lines else 'هنوز پلنی نساخته‌اید.')+'\n\nپلن‌ها در فروشگاه مشتریان شما نمایش داده می‌شوند.',reply_markup=kb(buttons))
  if action=='topupprice':
   if not permission_enabled(rep,'accounts.manage'): return await c.message.answer('دسترسی مدیریت افزایش حجم فعال نیست.')
   await state.update_data(topup_price_owner='representative')
   await state.set_state(Flow.topup_price)
   prices=await asyncio.to_thread(representative_prices,cfg.database_path,rid)
   current=int((prices or {}).get('defaults',{}).get('topup_price_per_gb') or 0)
   return await c.message.answer(f'قیمت فعلی هر گیگ افزایش حجم: {current:,} تومان\nقیمت جدید را به تومان ارسال کنید. برای لغو /cancel')
  if action=='branding':
   await state.update_data(rep_brand_admin_id=None)
   await state.set_state(Flow.rep_brand_name)
   return await c.message.answer('نام برند فروشگاه خود را وارد کنید (۲ تا ۴۰ نویسه). نام فعلی: '+escape(str(rep.get('brand_name') or rep.get('display_name') or ''))+'\nلغو: /cancel')
  if action=='home':
   x=await asyncio.to_thread(representative_dashboard,cfg.database_path,rid)
   if not x: return await c.message.answer('حساب نمایندگی غیرفعال است.')
   msg=(f"🏢 <b>{escape(rep['display_name'])}</b>\nمشتریان: {x['customers']} | سفارش‌ها: {x['orders']}\n"
    f"اشتراک فعال: {x['active_accounts']}\nفروش قطعی: {x['sales']:,} تومان\nکمیسیون: {x['commission']:,} تومان\n"
    f"کیف پول: {x['wallet']:,} | قابل تسویه: {x['available']:,} تومان")
   rb=x.get('reseller_balance')
   if rb:
    if rb['unlimited']:
     msg += "\nاعتبار حجم VPN-UI: نامحدود"
    else:
     msg += (f"\nاعتبار کل VPN-UI: {rb['allowance_gb']:,.2f} GB"
      f"\nحجم تخصیص‌یافته: {rb['spent_gb']:,.2f} GB"
      f"\nمانده قابل تخصیص: {rb['available_gb']:,.2f} GB")
   else:
    msg += "\n⚠️ همگام‌سازی اعتبار VPN-UI ناموفق است؛ مانده فعلی قابل تأیید نیست."
   msg += "\nاین عدد حجم تخصیص‌یافته از اعتبار است، نه مصرف ترافیک کاربران."
   return await c.message.answer(msg,reply_markup=kb([[('📦 سفارش‌ها','repbot:orders'),('👥 مشتریان','repbot:customers')],[('🧾 اشتراک‌ها','repbot:accounts'),('💳 کیف پول','repbot:finance')],[('📈 عملکرد','repbot:performance'),('🏷 قیمت‌نامه','repbot:prices')],[('➕ قیمت افزایش حجم','repbot:topupprice')],[('🧩 پلن‌های من','repbot:plans')],[('🎨 برند فروشگاه من','repbot:branding')],[('🔗 لینک اختصاصی','repbot:link')]]))
  if action=='orders':
   if not permission_enabled(rep,'orders.view'): return await c.message.answer('دسترسی سفارش‌ها فعال نیست.')
   items=await asyncio.to_thread(representative_orders,cfg.database_path,rid,20)
   lines=[]; buttons=[]
   for x in items:
    lines.append(f"#{x['id']} {escape(x['username'])} | {order_display_label(x)} | {x['amount']:,} تومان | {escape(x['status'])}")
    if x['receipt_file_id']: buttons.append([(f"🧾 رسید #{x['id']}",f"repbot:receipt:{x['id']}")])
   buttons.append([('بازگشت','repbot:home')])
   return await c.message.answer('<b>سفارش‌های نمایندگی</b>\n'+('\n'.join(lines) if lines else 'سفارشی وجود ندارد.'),reply_markup=kb(buttons))
  if action.startswith('receipt:'):
   if not permission_enabled(rep,'orders.view'): return await c.message.answer('دسترسی ندارید.')
   try: oid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه سفارش نامعتبر است.')
   x=await asyncio.to_thread(representative_order_receipt,cfg.database_path,rid,oid)
   if not x or not x['receipt_file_id']: return await c.message.answer('رسید پیدا نشد یا متعلق به شما نیست.')
   return await bot.send_photo(c.from_user.id,x['receipt_file_id'],caption=f"رسید سفارش #{oid} | {escape(x['username'])} | {x['amount']:,} تومان")
  if action=='customers':
   if not permission_enabled(rep,'customers.view'): return await c.message.answer('دسترسی مشتریان فعال نیست.')
   items=await asyncio.to_thread(representative_customers,cfg.database_path,rid,30)
   lines=[f"<code>{x['telegram_id']}</code> @{escape(x['username'] or '-')} | سفارش {x['order_count']} | فعال {x['active_accounts']}" for x in items]
   return await c.message.answer('<b>مشتریان</b>\n'+('\n'.join(lines) if lines else 'مشتری‌ای ثبت نشده است.'),reply_markup=kb([[('بازگشت','repbot:home')]]))
  if action.startswith('account:') or action.startswith('accounttoggle:') or action.startswith('accountdelete:') or action.startswith('accountdeleteconfirm:'):
   if not permission_enabled(rep,'accounts.manage'): return await c.message.answer('دسترسی مدیریت اشتراک‌ها فعال نیست.')
   try: aid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه اشتراک نامعتبر است.')
   async with connect(cfg.database_path) as db:
    account=await (await db.execute('SELECT * FROM accounts WHERE id=? AND representative_id=?',(aid,rid))).fetchone()
   if not account: return await c.message.answer('اشتراک متعلق به نمایندگی شما پیدا نشد.')
   if action.startswith('accountdelete:'):
    return await c.message.answer('حذف این اشتراک از پنل VPN قطعی است. ادامه می‌دهید؟',reply_markup=kb([[('بله، حذف شود',f'repbot:accountdeleteconfirm:{aid}'),('انصراف',f'repbot:account:{aid}')]]))
   if action.startswith('accountdeleteconfirm:'):
    operation='delete'
   elif action.startswith('accounttoggle:'):
    operation='disable' if account['status']=='active' else 'enable'
   else:
    expiry=__import__('datetime').datetime.fromtimestamp(account['expiry_ms']/1000).strftime('%Y-%m-%d %H:%M') if account['expiry_ms'] else 'بدون انقضا'
    buttons=[]
    if account['status']!='deleted':
     buttons.append([('⛔ غیرفعال‌سازی' if account['status']=='active' else '🟢 فعال‌سازی',f'repbot:accounttoggle:{aid}')])
     buttons.append([('🗑 حذف از پنل VPN',f'repbot:accountdelete:{aid}')])
    buttons.append([('↩️ بازگشت به اشتراک‌ها','repbot:accounts')])
    return await c.message.answer(f"اشتراک #{aid}\nکاربر: {account['telegram_id']}\nنام کاربری: {escape(account['username'])}\nپروتکل: {protocol_display_label(account['protocol'])}\nInbound: #{account['inbound_id']}\nحجم: {volume_display_label(account['volume_gb'])}\nانقضا: {expiry}\nوضعیت: {escape(account['status'])}",reply_markup=kb(buttons))
   try:
    from .web_ops import run_account_action
    result=await asyncio.to_thread(run_account_action,aid,operation)
    return await c.message.answer(result,reply_markup=kb([[('بازگشت به اشتراک','repbot:account:'+str(aid))],[('فهرست اشتراک‌ها','repbot:accounts')]]))
   except Exception as exc:
    logging.exception('representative Telegram account operation failed')
    return await c.message.answer('عملیات اشتراک ناموفق بود: '+escape(str(exc)[:250]))
  if action=='accounts':
   if not permission_enabled(rep,'accounts.view'): return await c.message.answer('دسترسی اشتراک‌ها فعال نیست.')
   from datetime import datetime
   items=await asyncio.to_thread(representative_accounts,cfg.database_path,rid,30)
   lines=[]; buttons=[]
   for x in items:
    expiry=datetime.fromtimestamp(x['expiry_ms']/1000).strftime('%Y-%m-%d') if x['expiry_ms'] else 'بدون انقضا'
    lines.append(f"#{x['id']} {escape(x['username'])} | {escape(protocol_display_label(x['protocol']))} | {volume_display_label(x['volume_gb'])} | {expiry} | {escape(x['status'])}")
    if permission_enabled(rep,'accounts.manage'):
     buttons.append([(f"مدیریت #{x['id']} · {x['username'][:20]}",f"repbot:account:{x['id']}")])
   if permission_enabled(rep,'accounts.manage'):
    buttons.append([('📥 راهنمای واردکردن اکانت قدیمی','repbot:accountimporthelp'),('🔗 راهنمای اتصال اکانت','repbot:accountlinkhelp')])
   buttons.append([('بازگشت','repbot:home')])
   return await c.message.answer('<b>اشتراک‌ها</b>\n'+('\n'.join(lines) if lines else 'اشتراکی ثبت نشده است.'),reply_markup=kb(buttons))
  if action=='accountimporthelp':
   if not permission_enabled(rep,'accounts.manage'): return await c.message.answer('دسترسی مدیریت اشتراک‌ها فعال نیست.')
   return await c.message.answer('برای واردکردن اکانت قدیمی از پنل VPN-UI نمایندگی، دستور زیر را با اطلاعات واقعی ارسال کنید:\n<code>/importaccount INBOUND_ID EMAIL TELEGRAM_ID</code>\nابتدا مشتری باید ربات را Start کرده باشد.',reply_markup=kb([[('بازگشت به اشتراک‌ها','repbot:accounts')]]))
  if action=='accountlinkhelp':
   if not permission_enabled(rep,'accounts.manage'): return await c.message.answer('دسترسی مدیریت اشتراک‌ها فعال نیست.')
   return await c.message.answer('برای اتصال یک اکانت ثبت‌شده به مشتری، دستور زیر را ارسال کنید:\n<code>/linkaccount ACCOUNT_ID TELEGRAM_ID</code>\nاگر مشتری هنوز ربات را Start نکرده باشد، درخواست اتصال معلق می‌ماند.',reply_markup=kb([[('بازگشت به اشتراک‌ها','repbot:accounts')]]))
  if action=='finance':
   if not permission_enabled(rep,'finance.view'): return await c.message.answer('دسترسی مالی فعال نیست.')
   x=await asyncio.to_thread(representative_finances,cfg.database_path,rid)
   lines=[f"{v['created_at']} | {escape(v['entry_type'])} | {v['amount']:+,} | {escape(v['description'])}" for v in x['ledger']]
   buttons=[]
   if permission_enabled(rep,'finance.request'): buttons.append([('💸 درخواست تسویه','repbot:settlement')])
   buttons.append([('بازگشت','repbot:home')])
   return await c.message.answer(f"💳 کیف پول: <b>{x['wallet']:,} تومان</b>\nقابل تسویه: <b>{x['available']:,} تومان</b>\n\n"+('\n'.join(lines) if lines else 'گردش مالی ثبت نشده است.'),reply_markup=kb(buttons))
  if action=='settlement':
   if not permission_enabled(rep,'finance.request'): return await c.message.answer('اجازه درخواست تسویه ندارید.')
   await state.set_state(Flow.rep_settlement_amount)
   return await c.message.answer('مبلغ درخواستی را به تومان و فقط عددی ارسال کنید. لغو: /cancel')
  if action=='performance':
   if not permission_enabled(rep,'performance.view'): return await c.message.answer('دسترسی گزارش فعال نیست.')
   x=await asyncio.to_thread(representative_performance,cfg.database_path,rid)
   daily='\n'.join(f"{v['day']} | {v['orders']} سفارش | {v['sales']:,} تومان" for v in x['daily'])
   return await c.message.answer(f"📈 فروش: {x['sales']:,} تومان\nسفارش موفق: {x['successful_orders']}\nسفارش باز: {x['open_orders']}\nکمیسیون: {x['commission']:,} تومان\n\n{daily or 'گزارش روزانه موجود نیست.'}",reply_markup=kb([[('بازگشت','repbot:home')]]))
  if action=='prices':
   if not permission_enabled(rep,'sales'): return await c.message.answer('دسترسی قیمت‌نامه فعال نیست.')
   x=await asyncio.to_thread(representative_prices,cfg.database_path,rid)
   defaults=x['defaults']; lines=[f"افزایش عمومی: {defaults.get('markup_percent',0)}٪ | تخفیف عمومی: {defaults.get('discount_percent',0)}٪"]
   lines += [f"{v['scope_type']} / {escape(v['scope_key'])}: {v['price']:,} تومان" for v in x['rules']]
   buttons=[[('➕ تعیین افزایش/تخفیف عمومی','repbot:markup')],[('💰 ثبت قیمت اختصاصی پلن/پروتکل','repbot:rule')],[('➕ تعیین قیمت افزایش حجم','repbot:topupprice')],[('بازگشت','repbot:home')]]
   return await c.message.answer('<b>قیمت‌نامه اختصاصی</b>\n'+'\n'.join(lines)+'\n\nبرای تغییر قیمت، یکی از گزینه‌های زیر را بزنید.',reply_markup=kb(buttons))
  if action=='markup':
   if not permission_enabled(rep,'sales'): return await c.message.answer('دسترسی قیمت‌گذاری فعال نیست.')
   await state.set_state(Flow.rep_price_markup)
   return await c.message.answer('درصد افزایش یا تخفیف عمومی را وارد کنید. مثال: 15 برای ۱۵٪ افزایش یا -10 برای ۱۰٪ تخفیف. محدوده مجاز: 100- تا 500. لغو: /cancel')
  if action=='rule':
   if not permission_enabled(rep,'sales'): return await c.message.answer('دسترسی قیمت‌گذاری فعال نیست.')
   await state.set_state(Flow.rep_price_rule)
   return await c.message.answer('قیمت اختصاصی را در یک خط بفرستید:\nplan | کدپلن | قیمت\nیا protocol | vless | قیمت\nیا inbound | شناسه | قیمت\nمثال: protocol | l2tp | 250000\nقیمت به تومان و فقط عدد انگلیسی باشد. لغو: /cancel')
  if action=='link':
   link=await representative_referral_link(rep_bot_map,rid,c.bot,rep['referral_code'])
   return await c.message.answer(f"🔗 لینک اختصاصی شما:\n<code>{link}</code>",reply_markup=kb([[('بازگشت','repbot:home')]]))

 @dp.callback_query(F.data.startswith('repplan:'))
 async def representative_plan_actions(c:CallbackQuery,state):
  await c.answer()
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,c.from_user.id)
  if not rep or not permission_enabled(rep,'sales'): return await c.message.answer('دسترسی مدیریت پلن‌ها فعال نیست.')
  action=c.data.split(':')
  if len(action)==3 and action[1]=='order':
   try: plan_id=int(action[2])
   except ValueError: return await c.message.answer('شناسه پلن نامعتبر است.')
   await state.clear()
   await state.update_data(catalog_order_table='representative_plans',catalog_order_item=plan_id,catalog_order_owner=int(rep['id']))
   await state.set_state(Flow.catalog_order)
   return await c.message.answer('شماره ترتیب نمایش پلن را وارد کنید؛ مثلاً 1 یا 2 یا 3. لغو: /cancel')
  if len(action)>=2 and action[1]=='create':
   await state.clear(); await state.set_state(Flow.rep_plan_name)
   return await c.message.answer('نام پلن را وارد کنید.\nمثال: V2Ray 50GB\nلغو: /cancel')
  if len(action)==3 and action[1]=='show':
   try: plan_id=int(action[2])
   except ValueError: return await c.message.answer('شناسه پلن نامعتبر است.')
   async with connect(cfg.database_path) as db:
    cur=await db.execute('UPDATE representative_plans SET show_description=CASE WHEN show_description=1 THEN 0 ELSE 1 END,updated_at=CURRENT_TIMESTAMP WHERE id=? AND representative_id=?',(plan_id,int(rep['id'])))
    await db.commit()
   if not cur.rowcount: return await c.message.answer('پلن پیدا نشد.')
   return await c.message.answer('وضعیت نمایش توضیحات تغییر کرد.',reply_markup=kb([[('🧩 بازگشت به پلن‌های من','repbot:plans')]]))
  if len(action)==3 and action[1]=='toggle':
   try: plan_id=int(action[2])
   except ValueError: return await c.message.answer('شناسه پلن نامعتبر است.')
   async with connect(cfg.database_path) as db:
    row=await (await db.execute('SELECT enabled,name FROM representative_plans WHERE id=? AND representative_id=?',(plan_id,int(rep['id'])))).fetchone()
    if not row: return await c.message.answer('پلن پیدا نشد.')
    enabled=0 if row['enabled'] else 1
    await db.execute('UPDATE representative_plans SET enabled=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND representative_id=?',(enabled,plan_id,int(rep['id'])))
    await db.execute("INSERT INTO representative_audit (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail) VALUES(?,'representative',?,?, 'representative_plan',?,?)",(int(rep['id']),str(rep['id']),'plan_enabled' if enabled else 'plan_disabled',str(plan_id),row['name']))
    await db.commit()
   return await c.message.answer('وضعیت پلن تغییر کرد.',reply_markup=kb([[('🧩 بازگشت به پلن‌های من','repbot:plans')]]))
  if len(action)==3 and action[1]=='delete':
   try: plan_id=int(action[2])
   except ValueError: return await c.message.answer('شناسه پلن نامعتبر است.')
   async with connect(cfg.database_path) as db:
    row=await (await db.execute('SELECT name FROM representative_plans WHERE id=? AND representative_id=?',(plan_id,int(rep['id'])))).fetchone()
   if not row: return await c.message.answer('پلن پیدا نشد یا متعلق به شما نیست.')
   return await c.message.answer(
    f"⚠️ حذف کامل پلن «{escape(row['name'])}»؟\nاین کار قابل بازگشت نیست. سفارش‌ها و سوابق قبلی حذف نمی‌شوند.",
    reply_markup=kb([[('🗑 بله، حذف کامل',f'repplan:deleteconfirm:{plan_id}'),('انصراف','repbot:plans')]])
   )
  if len(action)==3 and action[1]=='deleteconfirm':
   try: plan_id=int(action[2])
   except ValueError: return await c.message.answer('شناسه پلن نامعتبر است.')
   async with connect(cfg.database_path) as db:
    row=await (await db.execute('SELECT name FROM representative_plans WHERE id=? AND representative_id=?',(plan_id,int(rep['id'])))).fetchone()
    if not row: return await c.message.answer('پلن پیدا نشد یا قبلاً حذف شده است.')
    await db.execute('DELETE FROM representative_plans WHERE id=? AND representative_id=?',(plan_id,int(rep['id'])))
    await db.execute("INSERT INTO representative_audit (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail) VALUES(?,'representative',?,'plan_deleted','representative_plan',?,?)",(int(rep['id']),str(rep['id']),str(plan_id),row['name']))
    await db.commit()
   return await c.message.answer('پلن به‌طور کامل حذف شد؛ سفارش‌ها و سوابق قبلی حفظ شدند.',reply_markup=kb([[('🧩 بازگشت به پلن‌های من','repbot:plans')]]))
  if len(action)==3 and action[1]=='proto':
   protocol=normalize_protocol(action[2])
   if protocol not in SUPPORTED_PROTOCOLS: return await c.message.answer('ساخت پلن برای این پروتکل هنوز پشتیبانی نمی‌شود.')
   try: live=await list_representative_inbounds(cfg,int(rep['id']))
   except Exception as exc: return await c.message.answer('دریافت Inboundهای پنل‌های متصل ناموفق بود: '+escape(str(exc)[:180]))
   buttons=[]
   for item in live or []:
    try: iid=int(item.get('id'))
    except (TypeError,ValueError): continue
    proto=normalize_protocol(item.get('protocol'))
    if iid>0 and proto==protocol:
     status='فعال' if item.get('enable') else 'غیرفعال'
     label=f"#{iid} · {protocol_display_label(proto)} · {int(item.get('port') or 0)} · {status} · {str(item.get('remark') or item.get('tag') or '')[:20]}"
     buttons.append([(label[:60],f'repplan:inbound:{iid}')])
   if not buttons: return await c.message.answer('برای این پروتکل هیچ Inboundی در حساب VPN-UI شما وجود ندارد. پنل متصل و دسترسی نمایندگی را بررسی کنید.')
   await state.update_data(rep_plan_protocol=protocol)
   return await c.message.answer('Inbound واقعی پنل را انتخاب کنید:',reply_markup=kb(buttons))
  if len(action)==3 and action[1]=='inbound':
   try: inbound_id=int(action[2])
   except ValueError: return await c.message.answer('شناسه Inbound نامعتبر است.')
   data=await state.get_data()
   protocol=normalize_protocol(data.get('rep_plan_protocol'))
   try: live=await list_representative_inbounds(cfg,int(rep['id']))
   except Exception as exc: return await c.message.answer('بررسی Inbound ناموفق بود: '+escape(str(exc)[:180]))
   selected=next((x for x in live if int(x.get('id') or 0)==inbound_id),None)
   if not selected or not selected.get('enable') or normalize_protocol(selected.get('protocol'))!=protocol:
    return await c.message.answer('Inbound انتخاب‌شده در حساب شما فعال نیست؛ برای ساخت پلن فقط Inbound فعال را انتخاب کنید.')
   await state.update_data(rep_plan_inbound=inbound_id)
   return await c.message.answer('نوع پلن را انتخاب کنید:',reply_markup=kb([[('پلن ثابت','repplan:type:fixed'),('پلن حجمی','repplan:type:per_gb')]]))
  if len(action)==3 and action[1]=='type':
   mode=action[2]
   if mode not in ('fixed','per_gb'): return await c.message.answer('نوع پلن نامعتبر است.')
   await state.update_data(rep_plan_mode=mode)
   if mode=='fixed':
    await state.set_state(Flow.rep_plan_fixed_volume)
    return await c.message.answer('حجم ثابت پلن را به GB وارد کنید؛ برای نامحدود عدد 0.')
   await state.set_state(Flow.rep_plan_min)
   return await c.message.answer('حداقل حجم قابل انتخاب مشتری را به GB وارد کنید. مثال: 10')
  return await c.message.answer('درخواست نامعتبر است.')

 @dp.message(Flow.catalog_order)
 async def catalog_order_input(m:Message,state):
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear()
   return await m.answer('تنظیم ترتیب لغو شد.')
  try: position=int(raw)
  except ValueError: return await m.answer('فقط عدد صحیح وارد کنید؛ مثال: 1')
  data=await state.get_data()
  table=data.get('catalog_order_table'); item=data.get('catalog_order_item'); owner=data.get('catalog_order_owner')
  if table not in ('plans','dynamic_services','representative_plans'):
   await state.clear()
   return await m.answer('درخواست مرتب‌سازی نامعتبر است.')
  is_rep=table=='representative_plans'
  if is_rep:
   current_rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
   if not current_rep or int(current_rep['id'])!=int(owner or 0) or not permission_enabled(current_rep,'sales'):
    await state.clear()
    return await m.answer('دسترسی نمایندگی برای این عملیات معتبر نیست.')
  elif not admin(m.from_user.id):
   await state.clear()
   return await m.answer('فقط مدیر می‌تواند ترتیب کاتالوگ اصلی را تغییر دهد.')
  import sqlite3
  def save_order():
   conn=sqlite3.connect(cfg.database_path,timeout=10)
   try:
    conn.execute('BEGIN IMMEDIATE')
    from .catalog_order import ensure_catalog_order_schema
    ensure_catalog_order_schema(conn)
    return set_catalog_item_order(conn,table,item,position,int(owner) if is_rep else None)
   finally: conn.close()
  try:
   saved=await asyncio.to_thread(save_order)
   if not saved: return await m.answer('آیتم پیدا نشد یا متعلق به این حساب نیست. شماره دیگری وارد کنید.')
  except ValueError as exc:
   return await m.answer(escape(str(exc))+'؛ شماره معتبر را دوباره وارد کنید.')
  await state.clear()
  back='repbot:plans' if is_rep else ('admin:plans' if table=='plans' else 'admin:services')
  return await m.answer('✅ شماره ترتیب نمایش ذخیره شد.',reply_markup=kb([[('↩️ بازگشت به فهرست',back)]]))

 @dp.message(Flow.rep_plan_name)
 async def representative_plan_name_input(m:Message,state):
  name=' '.join((m.text or '').split())
  if name=='/cancel': await state.clear(); return await m.answer('ساخت پلن لغو شد.')
  if not 2<=len(name)<=80: return await m.answer('نام پلن باید بین ۲ تا ۸۰ کاراکتر باشد.')
  await state.update_data(rep_plan_name=name)
  import json
  async with connect(cfg.database_path) as db:
   row=await (await db.execute('SELECT id,allowed_protocols_json,allowed_inbounds_json FROM representatives WHERE telegram_id=? AND active=1',(m.from_user.id,))).fetchone()
  try: live=await list_representative_inbounds(cfg,int(row['id']))
  except Exception as exc: return await m.answer('دریافت Inboundهای پنل ناموفق بود: '+escape(str(exc)[:180]))
  options=sorted({normalize_protocol(x.get('protocol')) for x in live if int(x.get('id') or 0)>0})
  buttons=[[(protocol_display_label(x),f'repplan:proto:{x}')] for x in options]
  if not buttons: return await m.answer('هیچ Inboundی در حساب VPN-UI متصل شما پیدا نشد.')
  await m.answer('پروتکل را از بین Inboundهای واقعی پنل انتخاب کنید:',reply_markup=kb(buttons))

 @dp.message(Flow.rep_plan_fixed_volume)
 async def representative_plan_volume_input(m:Message,state):
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('ساخت پلن لغو شد.')
  try: volume=int(raw)
  except ValueError: return await m.answer('حجم را فقط به‌صورت عدد وارد کنید؛ برای نامحدود 0.')
  if not 0<=volume<=10000: return await m.answer('حجم باید بین 0 تا 10000 گیگابایت باشد.')
  await state.update_data(rep_plan_volume=volume)
  await state.set_state(Flow.rep_plan_months)
  return await m.answer('مدت اعتبار را به ماه وارد کنید. مثال: 1')

 @dp.message(Flow.rep_plan_min)
 async def representative_plan_min_input(m:Message,state):
  try: value=int((m.text or '').strip())
  except ValueError: return await m.answer('حداقل حجم را به عدد GB وارد کنید.')
  if not 1<=value<=10000: return await m.answer('حداقل حجم باید بین 1 تا 10000 باشد.')
  await state.update_data(rep_plan_min_gb=value)
  await state.set_state(Flow.rep_plan_max)
  return await m.answer('حداکثر حجم قابل انتخاب مشتری را به GB وارد کنید؛ برای بدون سقف عدد ۰ را بفرستید.')

 @dp.message(Flow.rep_plan_max)
 async def representative_plan_max_input(m:Message,state):
  try: value=int((m.text or '').strip())
  except ValueError: return await m.answer('حداکثر حجم را به عدد GB وارد کنید.')
  data=await state.get_data(); minimum=int(data.get('rep_plan_min_gb',1))
  if value<0 or value>10000 or (value and value<minimum): return await m.answer(f'حداکثر حجم باید صفر یا بین {minimum} تا 10000 باشد.')
  await state.update_data(rep_plan_max_gb=value,rep_plan_volume=value)
  await state.set_state(Flow.rep_plan_months)
  return await m.answer('مدت اعتبار پلن را به ماه وارد کنید. مثال: 1')

 @dp.message(Flow.rep_plan_months)
 async def representative_plan_months_input(m:Message,state):
  try: value=int((m.text or '').strip())
  except ValueError: return await m.answer('مدت را فقط به عدد ماه وارد کنید.')
  if not 1<=value<=120: return await m.answer('مدت باید بین 1 تا 120 ماه باشد.')
  await state.update_data(rep_plan_months=value)
  await state.set_state(Flow.rep_plan_price)
  data=await state.get_data()
  return await m.answer('قیمت را به تومان و فقط عدد وارد کنید.' if data.get('rep_plan_mode')=='fixed' else 'قیمت هر گیگابایت برای هر ماه را به تومان وارد کنید.')

 @dp.message(Flow.rep_plan_price)
 async def representative_plan_price_input(m:Message,state):
  try: value=int((m.text or '').replace(',','').strip())
  except ValueError: return await m.answer('قیمت را فقط به عدد تومان وارد کنید.')
  if not 1<=value<=10**12: return await m.answer('قیمت باید بیشتر از صفر باشد.')
  await state.update_data(rep_plan_price=value)
  await state.set_state(Flow.rep_plan_description)
  return await m.answer('توضیحات پلن را وارد کنید؛ اگر توضیحی نداری /skip بفرست. مثال: مخصوص اندروید و روتر')

 @dp.message(Flow.rep_plan_description)
 async def representative_plan_description_input(m:Message,state):
  description='' if (m.text or '').strip()=='/skip' else (m.text or '').strip()
  if len(description)>500: return await m.answer('توضیحات حداکثر ۵۰۰ کاراکتر باشد.')
  data=await state.get_data()
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
  if not rep or not permission_enabled(rep,'sales'): await state.clear(); return await m.answer('دسترسی نمایندگی فعال نیست.')
  import json
  async with connect(cfg.database_path) as db:
   permissions=await (await db.execute('SELECT allowed_protocols_json,allowed_inbounds_json FROM representatives WHERE id=? AND active=1',(int(rep['id']),))).fetchone()
  try: allowed_protocols=json.loads(permissions['allowed_protocols_json'] or '[]') if permissions else []
  except (TypeError,ValueError): allowed_protocols=[]
  try: allowed_inbounds={int(x) for x in json.loads(permissions['allowed_inbounds_json'] or '[]')} if permissions else set()
  except (TypeError,ValueError): allowed_inbounds=set()
  protocol=str(data.get('rep_plan_protocol') or '').lower(); inbound_id=int(data.get('rep_plan_inbound',0))
  if allowed_protocols and protocol not in [str(x).lower() for x in allowed_protocols]:
   await state.clear(); return await m.answer('این پروتکل دیگر در قرارداد نمایندگی شما مجاز نیست.')
  if protocol=='openvpn':
   if inbound_id!=0: await state.clear(); return await m.answer('شناسه Inbound برای OpenVPN باید صفر باشد.')
  else:
   if inbound_id<=0 or (allowed_inbounds and inbound_id not in allowed_inbounds):
    await state.clear(); return await m.answer('سرور انتخابی در دسترسی نمایندگی شما نیست.')
   try: live=await panel.list_inbounds()
   except Exception as exc:
    await state.clear(); return await m.answer('بررسی سرور ناموفق بود: '+escape(str(exc)[:160]))
   if not any(int(x.get('id') or 0)==inbound_id and str(x.get('protocol') or '').lower()==protocol for x in (live or []) if str(x.get('id') or '').isdigit()):
    await state.clear(); return await m.answer('سرور انتخابی دیگر فعال یا معتبر نیست.')
  mode=data.get('rep_plan_mode','fixed'); volume=int(data.get('rep_plan_volume',0)); minimum=int(data.get('rep_plan_min_gb',max(1,volume))); maximum=int(data.get('rep_plan_max_gb',max(1,volume)))
  if mode=='fixed': minimum=maximum=max(1,volume)
  try:
   async with connect(cfg.database_path) as db:
    cur=await db.execute('''INSERT INTO representative_plans (representative_id,name,description,protocol,inbound_id,volume_gb,min_gb,max_gb,months,pricing_mode,price) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',(int(rep['id']),data['rep_plan_name'],description,data['rep_plan_protocol'],int(data['rep_plan_inbound']),volume,minimum,maximum,int(data['rep_plan_months']),mode,int(data['rep_plan_price'])))
    plan_id=int(cur.lastrowid)
    await db.execute("INSERT INTO representative_audit (representative_id,actor_type,actor_id,action,entity_type,entity_id,detail) VALUES(?,'representative',?,'plan_created','representative_plan',?,?)",(int(rep['id']),str(rep['id']),str(plan_id),data['rep_plan_name']))
    await db.commit()
   await state.clear()
   vol=(f'{minimum} تا {maximum}GB انتخابی' if mode=='per_gb' else ('نامحدود' if volume==0 else f'{volume}GB'))
   price=(f"{int(data['rep_plan_price']):,} تومان / هر گیگ / ماه" if mode=='per_gb' else f"{int(data['rep_plan_price']):,} تومان")
   return await m.answer(f"✅ پلن با موفقیت ساخته شد.\nنام: {escape(data['rep_plan_name'])}\nپروتکل: {protocol_display_label(data['rep_plan_protocol'])}\nحجم: {vol}\nمدت: {data['rep_plan_months']} ماه\nقیمت: {price}\n\nاین پلن در وب‌پنل و فروشگاه مشتریان شما قابل مشاهده است.",reply_markup=kb([[('🧩 مشاهده پلن‌های من','repbot:plans')],[('➕ ساخت پلن دیگر','repplan:create')],[('بازگشت','repbot:home')]]))
  except Exception as exc:
   await state.clear()
   return await m.answer('ساخت پلن انجام نشد: '+escape(str(exc)[:220]))

 @dp.message(Flow.rep_price_markup)
 async def representative_price_markup_input(m:Message,state):
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
  if not rep or not permission_enabled(rep,'sales'):
   await state.clear(); return await m.answer('دسترسی قیمت‌گذاری نمایندگی فعال نیست.')
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear(); return await m.answer('تغییر قیمت لغو شد.')
  try:
   value=float(raw.replace(',','').replace('٪','').replace('%','').strip())
   if not -100 <= value <= 500: raise ValueError('افزایش حداکثر ۵۰۰٪ و تخفیف حداکثر ۱۰۰٪ است.')
   await asyncio.to_thread(set_representative_markup,cfg.database_path,m.from_user.id,value)
   await state.clear()
   return await m.answer(f'✅ درصد قیمت عمومی روی {value:g}٪ تنظیم شد. قیمت پایه پنل تغییر نمی‌کند و این قانون فقط برای مشتریان شما اعمال می‌شود.',reply_markup=kb([[('🏷 مشاهده قیمت‌نامه','repbot:prices')],[('بازگشت','repbot:home')]]))
  except Exception as exc:
   return await m.answer('مقدار معتبر نیست: '+escape(str(exc)[:180])+'\nیک عدد بین ۱۰۰- تا ۵۰۰ بفرستید یا /cancel.')

 @dp.message(Flow.rep_price_rule)
 async def representative_price_rule_input(m:Message,state):
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
  if not rep or not permission_enabled(rep,'sales'):
   await state.clear(); return await m.answer('دسترسی قیمت‌گذاری نمایندگی فعال نیست.')
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear(); return await m.answer('ثبت قیمت اختصاصی لغو شد.')
  parts=[x.strip() for x in raw.split('|')]
  if len(parts)!=3: return await m.answer('قالب صحیح: plan | کدپلن | قیمت یا protocol | vless | قیمت یا inbound | شناسه | قیمت')
  try:
   await asyncio.to_thread(set_representative_price_rule,cfg.database_path,m.from_user.id,parts[0],parts[1],int(parts[2].replace(',','')))
   await state.clear()
   return await m.answer('✅ قیمت اختصاصی ذخیره شد و فقط برای فروش‌های زیرمجموعه شما اعمال می‌شود.',reply_markup=kb([[('🏷 مشاهده قیمت‌نامه','repbot:prices')],[('بازگشت','repbot:home')]]))
  except Exception as exc:
   return await m.answer('ثبت قیمت انجام نشد: '+escape(str(exc)[:220])+'\nاطلاعات را اصلاح کنید یا /cancel بزنید.')
 @dp.message(Flow.rep_settlement_amount)
 async def representative_settlement_amount(m:Message,state):
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
  if not rep or not permission_enabled(rep,'finance.request'):
   await state.clear(); return await m.answer('دسترسی نمایندگی یا تسویه فعال نیست.')
  raw=(m.text or '').strip().replace(',','')
  if raw=='/cancel':
   await state.clear(); return await m.answer('درخواست تسویه لغو شد.')
  if not raw.isdigit() or not 1<=int(raw)<=10**12: return await m.answer('مبلغ باید عددی مثبت و معتبر باشد.')
  try:
   sid=await asyncio.to_thread(create_settlement_request,cfg.database_path,m.from_user.id,int(raw),'درخواست از ربات تلگرام')
   await state.clear(); await m.answer(f'درخواست تسویه #{sid} به مبلغ {int(raw):,} تومان ثبت شد.')
   for aid in cfg.admin_ids:
    try: await bot.send_message(aid,f"درخواست تسویه #{sid}\nنماینده: {escape(rep['display_name'])}\nمبلغ: {int(raw):,} تومان",reply_markup=kb([[('بررسی تسویه','admin:settlements')]]))
    except Exception: logging.exception('settlement notification failed')
  except Exception as e:
   await state.clear(); await m.answer('ثبت درخواست ناموفق بود: '+escape(str(e)[:250]))

 @dp.message(Flow.staff_link_telegram)
 async def admin_link_staff_telegram(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  raw=(m.text or '').strip(); data=await state.get_data()
  if raw=='/cancel':
   await state.clear(); return await m.answer('اتصال اپراتور لغو شد.')
  if not raw.isdigit() or not 1<=int(raw)<=2**63-1: return await m.answer('شناسه تلگرام باید عدد مثبت باشد.')
  try:
   await asyncio.to_thread(link_staff_telegram,cfg.database_path,int(data.get('staff_link_id',0)),int(raw),str(m.from_user.id))
   await state.clear(); await m.answer('شناسه تلگرام اپراتور متصل شد. مجوزهای وب‌پنل در ربات اعمال می‌شوند.',reply_markup=kb([[('مدیریت اپراتورها','admin:staff')]]))
  except Exception as e:
   await state.clear(); await m.answer('اتصال ناموفق بود: '+escape(str(e)[:250]))

 @dp.message(Flow.rep_link_telegram)
 async def admin_link_representative_telegram(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear(); return await m.answer('دسترسی ندارید.')
  raw=(m.text or '').strip(); data=await state.get_data()
  if raw=='/cancel':
   await state.clear(); return await m.answer('اتصال لغو شد.')
  if not raw.isdigit() or not 1<=int(raw)<=2**63-1: return await m.answer('شناسه تلگرام باید عدد مثبت باشد.')
  try:
   await asyncio.to_thread(link_representative_telegram,cfg.database_path,int(data.get('rep_link_id',0)),int(raw),str(m.from_user.id))
   await state.clear(); await m.answer('شناسه تلگرام به نماینده متصل شد.',reply_markup=kb([[('مدیریت نمایندگان','admin:representatives')],[('مدیریت ربات','admin:home')]]))
  except Exception as e:
   await state.clear(); await m.answer('اتصال ناموفق بود: '+escape(str(e)[:250]))

 @dp.message(Flow.rep_contract_plan_form)
 async def representative_contract_plan_form(m:Message,state):
  if not admin(m.from_user.id):
   await state.clear()
   return await m.answer('دسترسی ندارید.')
  raw=(m.text or '').strip()
  if raw=='/cancel':
   await state.clear()
   return await m.answer('عملیات لغو شد.',reply_markup=kb([[('📑 پلن‌های قرارداد نمایندگی','admin:repcontracts')]]))
  data=await state.get_data()
  step=data.get('rep_contract_step','name')
  try:
   if step=='name':
    if not 2<=len(raw)<=80: raise ValueError('نام پلن باید بین ۲ تا ۸۰ نویسه باشد.')
    await state.update_data(rep_contract_name=raw,rep_contract_step='description')
    return await m.answer('مرحله ۲ از ۴: توضیحات پلن را وارد کنید.\nحداکثر ۵۰۰ نویسه؛ اگر توضیحی ندارید یک خط تیره - بفرستید.')
   if step=='description':
    if len(raw)>500: raise ValueError('توضیحات حداکثر ۵۰۰ نویسه باشد.')
    await state.update_data(rep_contract_description='' if raw=='-' else raw,rep_contract_step='type')
    return await m.answer('مرحله ۳ از ۴: نوع قرارداد را انتخاب کنید.\n۱) ماهانه نامحدود\n۲) بر اساس تعداد اکانت\n۳) حجمی (GB × ماه)\nعدد ۱، ۲ یا ۳ را بفرستید.')
   if step=='type':
    kind={'1':'monthly','monthly':'monthly','ماهانه':'monthly','ماهانه نامحدود':'monthly','2':'per_account','per_account':'per_account','تعدادی':'per_account','بر اساس تعداد اکانت':'per_account','3':'volume','volume':'volume','حجمی':'volume'}.get(raw.lower())
    if not kind: raise ValueError('نوع قرارداد را با عدد ۱، ۲ یا ۳ انتخاب کنید.')
    await state.update_data(rep_contract_type=kind,rep_contract_step='duration')
    return await m.answer('مدت قرارداد را به ماه وارد کنید.\nمثال: ۱')
   if step=='duration':
    duration=int(raw)
    if not 1<=duration<=120: raise ValueError('مدت قرارداد باید بین ۱ تا ۱۲۰ ماه باشد.')
    await state.update_data(rep_contract_duration=duration,rep_contract_step=('price' if data.get('rep_contract_type')=='monthly' else ('rate' if data.get('rep_contract_type')=='per_account' else 'gb_rate')))
    if data.get('rep_contract_type')=='monthly':
     return await m.answer('مبلغ کل قرارداد برای این مدت را به تومان وارد کنید.\nمثال: ۳۰۰۰۰۰۰')
    if data.get('rep_contract_type')=='per_account':
     return await m.answer('قیمت هر اکانت را برای کل مدت قرارداد به تومان وارد کنید.\nمثال: ۱۵۰۰۰۰')
    return await m.answer('نرخ هر گیگابایت در هر ماه را به تومان وارد کنید.\nمثال: ۱۰۰۰۰')
   if step=='price':
    price=int(raw)
    if not 1<=price<=10**12: raise ValueError('قیمت کل باید عددی مثبت باشد.')
    await state.update_data(rep_contract_price=price,rep_contract_rate=0,rep_contract_min=1,rep_contract_max=1,rep_contract_step='confirm')
   elif step=='rate':
    rate=int(raw)
    if not 1<=rate<=10**12: raise ValueError('قیمت هر اکانت باید عددی مثبت باشد.')
    await state.update_data(rep_contract_rate=rate,rep_contract_step='minimum')
    return await m.answer('حداقل تعداد اکانت در قرارداد را وارد کنید.\nمثال: ۵')
   elif step=='gb_rate':
    rate=int(raw)
    if not 1<=rate<=10**12: raise ValueError('نرخ هر گیگابایت در ماه باید مثبت باشد.')
    await state.update_data(rep_contract_gb_rate=rate,rep_contract_step='min_gb')
    return await m.answer('حداقل حجم مجاز قرارداد را به GB وارد کنید.\nمثال: ۱۰۰۰')
   elif step=='min_gb':
    minimum=int(raw)
    if not 1<=minimum<=10**9: raise ValueError('حداقل حجم باید بین ۱ تا یک میلیارد GB باشد.')
    await state.update_data(rep_contract_min_gb=minimum,rep_contract_step='max_gb')
    return await m.answer('حداکثر حجم مجاز را به GB وارد کنید؛ برای بدون سقف عدد ۰ را بفرستید.')
   elif step=='max_gb':
    maximum=int(raw)
    latest=await state.get_data()
    minimum=int(latest.get('rep_contract_min_gb',0))
    if maximum<0 or maximum>10**9 or (maximum and maximum<minimum): raise ValueError('حداکثر حجم باید صفر یا برابر/بزرگ‌تر از حداقل باشد.')
    await state.update_data(rep_contract_max_gb=maximum,rep_contract_price=0,rep_contract_rate=0,rep_contract_min=1,rep_contract_max=1,rep_contract_step='confirm')
   elif step=='minimum':
    minimum=int(raw)
    if not 1<=minimum<=100000: raise ValueError('حداقل تعداد باید بین ۱ تا ۱۰۰۰۰۰ باشد.')
    await state.update_data(rep_contract_min=minimum,rep_contract_step='maximum')
    return await m.answer('حداکثر تعداد اکانت در قرارداد را وارد کنید؛ برای بدون سقف عدد ۰ را بفرستید.\nمثال: ۵۰')
   elif step=='maximum':
    maximum=int(raw)
    latest=await state.get_data()
    minimum=int(latest.get('rep_contract_min',0))
    if maximum<0 or maximum>100000 or (maximum and maximum<minimum): raise ValueError('حداکثر باید صفر یا برابر/بزرگ‌تر از حداقل و حداکثر ۱۰۰۰۰۰ باشد.')
    await state.update_data(rep_contract_max=maximum,rep_contract_price=0,rep_contract_step='confirm')
   elif step!='confirm':
    raise ValueError('مرحله ورود اطلاعات نامعتبر است؛ عملیات را لغو و دوباره شروع کنید.')
   latest=await state.get_data()
   if latest.get('rep_contract_step')!='confirm':
    return
   if latest.get('rep_contract_type')=='monthly':
    detail=f"ماهانه نامحدود\nمبلغ کل: {int(latest['rep_contract_price']):,} تومان"
   elif latest.get('rep_contract_type')=='per_account':
    detail=(f"بر اساس تعداد اکانت\nقیمت هر اکانت: {int(latest['rep_contract_rate']):,} تومان\n"
     f"حداقل: {latest['rep_contract_min']} اکانت\nحداکثر: {latest['rep_contract_max']} اکانت")
   else:
    cap=f"حداکثر: {latest['rep_contract_max_gb']} GB" if int(latest.get('rep_contract_max_gb',0) or 0) else "حداکثر: بدون سقف"
    detail=(f"پلن حجمی\nنرخ: {int(latest['rep_contract_gb_rate']):,} تومان / GB / ماه\n"
     f"حداقل: {latest['rep_contract_min_gb']} GB\n{cap}")
   summary=(f"📋 بررسی نهایی پلن\nنام: {escape(latest['rep_contract_name'])}\n"
    f"توضیحات: {escape(latest.get('rep_contract_description') or '—')}\nنوع: {detail}\n"
    f"مدت: {latest['rep_contract_duration']} ماه\n\nبرای ذخیره، تأیید را بزنید.")
   return await m.answer(summary,reply_markup=kb([[('✅ تأیید و ذخیره','repcontractplansave:yes'),('❌ لغو','repcontractplansave:no')]]))
  except (ValueError,TypeError) as exc:
   return await m.answer('ورودی معتبر نیست: '+escape(str(exc))+'\nلطفاً همین مرحله را دوباره وارد کنید. لغو: /cancel')

 @dp.callback_query(F.data.startswith('repcontractplansave:'))
 async def representative_contract_plan_save(c:CallbackQuery,state):
  if not admin(c.from_user.id):
   return await c.answer('دسترسی ندارید.',show_alert=True)
  decision=c.data.rsplit(':',1)[-1]
  if decision!='yes':
   await state.clear()
   await c.answer('لغو شد.')
   return await c.message.answer('ذخیره پلن لغو شد.',reply_markup=kb([[('📑 مدیریت پلن‌های نمایندگی','admin:repcontracts')]]))
  data=await state.get_data()
  if data.get('rep_contract_step')!='confirm':
   return await c.answer('اطلاعات پلن کامل نیست؛ دوباره شروع کنید.',show_alert=True)
  try:
   pid=int(data.get('rep_contract_plan_edit_id',0))
   values=(data['rep_contract_name'],data.get('rep_contract_description',''),data['rep_contract_type'],
    int(data['rep_contract_duration']),int(data.get('rep_contract_price',0)),int(data.get('rep_contract_rate',0)),
    int(data.get('rep_contract_min',1)),int(data.get('rep_contract_max',1)),
    int(data.get('rep_contract_gb_rate',0)),int(data.get('rep_contract_min_gb',1)),
    int(data.get('rep_contract_max_gb',0)))
   async with connect(cfg.database_path) as db:
    if pid:
     cur=await db.execute("UPDATE representative_contract_plans SET name=?,description=?,plan_type=?,duration_months=?,price=?,price_per_account=?,min_accounts=?,max_accounts=?,price_per_gb_month=?,min_gb=?,max_gb=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",(*values,pid))
     if not cur.rowcount: raise ValueError('پلن موردنظر پیدا نشد.')
    else:
     await db.execute("INSERT INTO representative_contract_plans(name,description,plan_type,duration_months,price,price_per_account,min_accounts,max_accounts,price_per_gb_month,min_gb,max_gb) VALUES(?,?,?,?,?,?,?,?,?,?,?)",values)
    await db.commit()
   await state.clear()
   await c.answer('پلن ذخیره شد.')
   return await c.message.answer('✅ پلن قرارداد نمایندگی ذخیره شد و در فهرست درخواست نمایندگی قابل انتخاب است.',
    reply_markup=kb([[('📑 مدیریت پلن‌های نمایندگی','admin:repcontracts')],[('⚙️ مدیریت ربات','admin:home')]]))
  except Exception as exc:
   return await c.answer('ذخیره ناموفق بود: '+str(exc)[:150],show_alert=True)

 @dp.callback_query(F.data.startswith('tgadmin:'))
 async def telegram_admin_tools(c:CallbackQuery,state):
  action=c.data.split(':',1)[1]
  if action.startswith(('note:','tags:','tagremove:')): required='customers.manage'
  elif action.startswith(('promotions','promotoggle:','promoadd','reward')): required='promotions.manage'
  elif action.startswith(('support:','ticket:','ticketstatus:','ticketreply:')): required='support.manage'
  else: required='customers.view'
  if not await bot_permission(c.from_user.id,required): return await c.answer('مجوز لازم برای این عملیات را ندارید.',show_alert=True)
  await c.answer()
  if action=='crm':
   await state.set_state(Flow.crm_search)
   return await c.message.answer('شناسه تلگرام یا بخشی از نام کاربری مشتری را ارسال کنید. لغو: /cancel')
  if action.startswith('customer:'):
   try: uid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه مشتری نامعتبر است.')
   x=await asyncio.to_thread(customer_profile,cfg.database_path,uid)
   if not x: return await c.message.answer('مشتری پیدا نشد.')
   u=x['user']; tags=', '.join(v['name'] for v in x['tags']) or 'بدون برچسب'
   orders='\n'.join(f"#{v['id']} | {order_display_label(v)} | {v['amount']:,} | {escape(v['status'])}" for v in x['orders']) or 'بدون سفارش'
   notes='\n'.join(f"{escape(v['created_at'])} | {escape(v['note'])}" for v in x['notes']) or 'بدون یادداشت'
   buttons=[[('➕ یادداشت داخلی','tgadmin:note:'+str(uid)),('🏷 افزودن برچسب','tgadmin:tags:'+str(uid))]]
   for tag in x['tags']: buttons.append([(f"حذف برچسب: {tag['name']}",f"tgadmin:tagremove:{uid}:{tag['id']}")])
   buttons.append([('⬅️ جست‌وجوی مشتری','tgadmin:crm')])
   full_name=((u.get('first_name') or '')+' '+(u.get('last_name') or '')).strip() or '-'
   return await c.message.answer(f"👤 <b>پرونده مشتری</b>\nشناسه: <code>{uid}</code>\nنام: {escape(full_name)}\nنام کاربری: @{escape(u['username'] or '-')}\nاولین ورود: {escape(u.get('first_seen') or '-')}\nآخرین فعالیت: {escape(u.get('last_seen') or '-')}\nسفارش: {len(x['orders'])} | اشتراک: {len(x['accounts'])}\nبرچسب‌ها: {escape(tags)}\n\n<b>سفارش‌های اخیر</b>\n{orders}\n\n<b>یادداشت‌های داخلی</b>\n{notes}",reply_markup=kb(buttons))
  if action.startswith('note:') or action.startswith('tags:'):
   try: uid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه مشتری نامعتبر است.')
   if not await asyncio.to_thread(customer_profile,cfg.database_path,uid): return await c.message.answer('مشتری پیدا نشد.')
   await state.update_data(crm_customer_id=uid)
   await state.set_state(Flow.crm_note if action.startswith('note:') else Flow.crm_tags)
   return await c.message.answer('متن یادداشت داخلی را ارسال کنید.' if action.startswith('note:') else 'برچسب‌ها را با کاما جدا کنید؛ مثال: VIP, تمدید نزدیک. لغو: /cancel')
  if action.startswith('tagremove:'):
   try: _,uid,tag_id=action.split(':',2); uid=int(uid); tag_id=int(tag_id)
   except ValueError: return await c.message.answer('شناسه برچسب نامعتبر است.')
   ok=await asyncio.to_thread(customer_remove_tag,cfg.database_path,uid,tag_id)
   return await c.message.answer('برچسب حذف شد.' if ok else 'این برچسب در پرونده مشتری نبود.',reply_markup=kb([[('بازگشت به پرونده','tgadmin:customer:'+str(uid))]]))
  if action=='promotions':
   items=await asyncio.to_thread(promotions_list,cfg.database_path); buttons=[]
   for x in items:
    val=f"{x['discount_value']}٪" if x['discount_type']=='percent' else f"{x['discount_value']:,} تومان"
    buttons.append([(f"{'🟢' if x['enabled'] else '🔴'} {x['code']} | {val} | {x['uses']} استفاده",f"tgadmin:promotoggle:{x['code']}")])
   buttons.append([('➕ ساخت کد تخفیف','tgadmin:promoadd'),('🎁 تنظیم پاداش معرفی','tgadmin:reward')])
   buttons.append([('⬅️ مدیریت ربات','admin:home')])
   return await c.message.answer('مدیریت کدهای تخفیف:',reply_markup=kb(buttons))
  if action.startswith('promotoggle:'):
   code=action.split(':',1)[1]
   try:
    enabled=await asyncio.to_thread(promotion_toggle,cfg.database_path,code)
    return await c.message.answer(f"وضعیت کد {escape(code)}: {'فعال' if enabled else 'غیرفعال'}",reply_markup=kb([[('بازگشت به تخفیف‌ها','tgadmin:promotions')]]))
   except Exception as e: return await c.message.answer('تغییر وضعیت ناموفق بود: '+escape(str(e)[:200]))
  if action=='promoadd':
   await state.set_state(Flow.promotion_create)
   return await c.message.answer('کد را با این قالب ارسال کنید:\nCODE percent|fixed VALUE MAX_USES\nمثال: SPRING25 percent 25 100\nبرای استفاده نامحدود به‌جای MAX_USES عدد 0 بگذارید.')
  if action=='reward':
   await state.set_state(Flow.referral_reward)
   return await c.message.answer('مبلغ پاداش معرفی دوستان را به تومان وارد کنید (۰ تا ۱۰۰٬۰۰۰٬۰۰۰).')
  if action.startswith('support:'):
   status=action.split(':',1)[1]
   try: items=await asyncio.to_thread(support_list,cfg.database_path,status,20)
   except Exception as e: return await c.message.answer('دریافت تیکت‌ها ناموفق بود: '+escape(str(e)[:200]))
   buttons=[]
   for x in items: buttons.append([(f"#{x['id']} | {x['telegram_id']} | {x['priority']} | {x['message'][:24]}",f"tgadmin:ticket:{x['id']}")])
   buttons.append([('باز','tgadmin:support:open'),('در حال پیگیری','tgadmin:support:in_progress')])
   buttons.append([('پاسخ‌داده‌شده','tgadmin:support:answered'),('بسته','tgadmin:support:closed')])
   buttons.append([('همه','tgadmin:support:all'),('مدیریت ربات','admin:home')])
   return await c.message.answer(f"تیکت‌های پشتیبانی ({status}):",reply_markup=kb(buttons))
  if action.startswith('ticket:'):
   try: mid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه تیکت نامعتبر است.')
   x=await asyncio.to_thread(support_detail,cfg.database_path,mid)
   if not x: return await c.message.answer('تیکت پیدا نشد.')
   buttons=[[('✉️ پاسخ به مشتری',f'tgadmin:ticketreply:{mid}')],[('⏳ در حال پیگیری',f'tgadmin:ticketstatus:{mid}:in_progress'),('✅ پاسخ‌داده‌شده',f'tgadmin:ticketstatus:{mid}:answered')],[('🔒 بستن تیکت',f'tgadmin:ticketstatus:{mid}:closed'),('بازگشایی',f'tgadmin:ticketstatus:{mid}:open')],[('⬅️ فهرست تیکت‌ها','tgadmin:support:open')]]
   return await c.message.answer(f"🎧 <b>تیکت #{mid}</b>\nکاربر: <code>{x['telegram_id']}</code>\nوضعیت: {escape(x.get('status') or 'open')} | اولویت: {escape(x.get('priority') or 'normal')}\nدسته: {escape(x.get('category') or 'general')}\n\n{escape(x['message'])}\n\nپاسخ قبلی: {escape(x.get('admin_reply') or 'ندارد')}",reply_markup=kb(buttons))
  if action.startswith('ticketstatus:'):
   try: _,mid,status=action.split(':',2); mid=int(mid)
   except ValueError: return await c.message.answer('اطلاعات تیکت نامعتبر است.')
   x=await asyncio.to_thread(support_detail,cfg.database_path,mid)
   if not x: return await c.message.answer('تیکت پیدا نشد.')
   try:
    await asyncio.to_thread(support_update,cfg.database_path,mid,status,x.get('priority') or 'normal',x.get('category') or 'general',x.get('assigned_to') or '')
    return await c.message.answer('وضعیت تیکت ذخیره شد.',reply_markup=kb([[('مشاهده تیکت','tgadmin:ticket:'+str(mid))],[('فهرست تیکت‌ها','tgadmin:support:open')]]))
   except Exception as e: return await c.message.answer('ذخیره وضعیت ناموفق بود: '+escape(str(e)[:200]))
  if action.startswith('ticketreply:'):
   try: mid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه تیکت نامعتبر است.')
   x=await asyncio.to_thread(support_detail,cfg.database_path,mid)
   if not x: return await c.message.answer('تیکت پیدا نشد.')
   await state.update_data(support_message_id=mid,support_target=int(x['telegram_id']))
   await state.set_state(Flow.support_reply_admin)
   return await c.message.answer(f"پاسخ برای تیکت #{mid} را ارسال کنید. لغو: /cancel")

 @dp.message(Flow.crm_search)
 async def telegram_crm_search(m:Message,state):
  if not await bot_permission(m.from_user.id,'customers.view'): await state.clear(); return
  query=(m.text or '').strip()
  if query=='/cancel': await state.clear(); return await m.answer('جست‌وجو لغو شد.')
  items=await asyncio.to_thread(customer_search,cfg.database_path,query,10)
  await state.clear()
  buttons=[]
  for x in items: buttons.append([(f"{x['telegram_id']} | {((x.get('first_name') or '')+' '+(x.get('last_name') or '')).strip() or '-'} | @{x['username'] or '-'}",f"tgadmin:customer:{x['telegram_id']}")])
  buttons.append([('جست‌وجوی دوباره','tgadmin:crm')])
  return await m.answer('مشتری‌های پیدا‌شده:' if items else 'مشتری‌ای پیدا نشد.',reply_markup=kb(buttons))

 @dp.message(Flow.crm_note)
 async def telegram_crm_note(m:Message,state):
  if not await bot_permission(m.from_user.id,'customers.manage'): await state.clear(); return
  raw=(m.text or '').strip(); data=await state.get_data()
  if raw=='/cancel': await state.clear(); return await m.answer('ثبت یادداشت لغو شد.')
  try:
   await asyncio.to_thread(customer_add_note,cfg.database_path,int(data.get('crm_customer_id',0)),raw,str(m.from_user.id))
   uid=int(data['crm_customer_id']); await state.clear()
   return await m.answer('یادداشت داخلی ثبت شد.',reply_markup=kb([[('بازگشت به پرونده','tgadmin:customer:'+str(uid))]]))
  except Exception as e: await state.clear(); return await m.answer('ثبت یادداشت ناموفق بود: '+escape(str(e)[:200]))

 @dp.message(Flow.crm_tags)
 async def telegram_crm_tags(m:Message,state):
  if not await bot_permission(m.from_user.id,'customers.manage'): await state.clear(); return
  raw=(m.text or '').strip(); data=await state.get_data()
  if raw=='/cancel': await state.clear(); return await m.answer('افزودن برچسب لغو شد.')
  try:
   uid=int(data.get('crm_customer_id',0)); await asyncio.to_thread(customer_add_tags,cfg.database_path,uid,raw,str(m.from_user.id))
   await state.clear(); return await m.answer('برچسب‌ها ذخیره شدند.',reply_markup=kb([[('بازگشت به پرونده','tgadmin:customer:'+str(uid))]]))
  except Exception as e: await state.clear(); return await m.answer('ذخیره برچسب ناموفق بود: '+escape(str(e)[:200]))

 @dp.message(Flow.promotion_create)
 async def telegram_promotion_create(m:Message,state):
  if not await bot_permission(m.from_user.id,'promotions.manage'): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('ساخت کد تخفیف لغو شد.')
  parts=raw.split()
  if len(parts)!=4 or not parts[3].isdigit():
   return await m.answer('قالب صحیح: CODE percent|fixed VALUE MAX_USES')
  try:
   max_uses=None if parts[3]=='0' else int(parts[3])
   code=await asyncio.to_thread(promotion_create,cfg.database_path,parts[0],parts[1].lower(),int(parts[2]),max_uses)
   await state.clear()
   return await m.answer(f'کد تخفیف {code} ساخته شد.',reply_markup=kb([[('مدیریت تخفیف‌ها','tgadmin:promotions')]]))
  except Exception as e: return await m.answer('ساخت کد ناموفق بود: '+escape(str(e)[:250]))

 @dp.message(Flow.referral_reward)
 async def telegram_referral_reward(m:Message,state):
  if not await bot_permission(m.from_user.id,'promotions.manage'): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('تغییر پاداش لغو شد.')
  if not raw.isdigit() or not 0<=int(raw)<=100000000: return await m.answer('مبلغ باید بین صفر تا ۱۰۰ میلیون تومان باشد.')
  await set_setting(cfg.database_path,'referral_reward_amount',str(int(raw)))
  await state.clear(); return await m.answer('مبلغ پاداش معرفی دوستان ذخیره شد.')

 @dp.message(Flow.support_reply_admin)
 async def telegram_admin_support_reply(m:Message,state):
  if not await bot_permission(m.from_user.id,'support.manage'): await state.clear(); return
  raw=(m.text or '').strip(); data=await state.get_data()
  if raw=='/cancel': await state.clear(); return await m.answer('پاسخ لغو شد.')
  mid=int(data.get('support_message_id',0)); target=int(data.get('support_target',0))
  if not mid or not target: await state.clear(); return await m.answer('تیکت مقصد مشخص نیست.')
  try:
   await bot.send_message(target,'پاسخ پشتیبانی:\n'+escape(raw))
   await asyncio.to_thread(support_save_reply,cfg.database_path,mid,raw)
   await state.clear()
   return await m.answer('پاسخ برای مشتری ارسال و در تیکت ثبت شد.',reply_markup=kb([[('مشاهده تیکت','tgadmin:ticket:'+str(mid))],[('فهرست تیکت‌ها','tgadmin:support:open')]]))
  except Exception as e:
   await state.clear(); return await m.answer('ارسال یا ثبت پاسخ ناموفق بود: '+escape(str(e)[:250]))



 @dp.callback_query(F.data.startswith('tgfinance:'))
 async def telegram_finance_tools(c:CallbackQuery,state):
  action=c.data.split(':',1)[1]
  required='finance.view' if (action=='reports' or action.startswith('summary:') or action=='reconciliations' or action.startswith('receipt:')) else 'finance.manage'
  if not await bot_permission(c.from_user.id,required): return await c.answer('مجوز مالی لازم را ندارید.',show_alert=True)
  await c.answer()
  if action=='reports':
   return await c.message.answer('بازه گزارش را انتخاب کنید:',reply_markup=kb([[('امروز','tgfinance:summary:today'),('۷ روز اخیر','tgfinance:summary:week')],[('ماه جاری','tgfinance:summary:month')],[('⬅️ مدیریت ربات','admin:home')]]))
  if action=='home':
   return await c.message.answer('حسابداری و تطبیق مالی:',reply_markup=kb([[('📊 خلاصه ماه جاری','tgfinance:summary:month')],[('➕ ثبت هزینه','tgfinance:expense'),('↔️ درآمد/برگشت وجه','tgfinance:adjustment')],[('🧾 رسیدهای نیازمند بررسی','tgfinance:reconciliations')],[('⬅️ مدیریت ربات','admin:home')]]))
  if action.startswith('summary:'):
   from datetime import date,timedelta
   period=action.split(':',1)[1]; today=date.today()
   if period=='today': start=end=today
   elif period=='week': start=today-timedelta(days=6); end=today
   elif period=='month': start=today.replace(day=1); end=today
   else: return await c.message.answer('بازه گزارش نامعتبر است.')
   x=await asyncio.to_thread(finance_summary,cfg.database_path,start.isoformat(),end.isoformat())
   daily='\n'.join(f"{v['day']} | {v['orders']} سفارش | {v['revenue']:,} تومان" for v in x['daily'])
   text=(f"📊 <b>گزارش مالی</b>\nاز {x['start']} تا {x['end']}\n\n"
    f"فروش قطعی: <b>{x['revenue']:,} تومان</b> ({x['orders']} سفارش)\n"
    f"هزینه‌ها: <b>{x['expenses']:,} تومان</b> ({x['expense_count']} مورد)\n"
    f"سود عملیاتی: <b>{x['gross_profit']:,} تومان</b>\nکمیسیون نمایندگان: <b>{x['commissions']:,} تومان</b>\n"
    f"سود پس از کمیسیون: <b>{x['after_commission']:,} تومان</b>\nدرآمد متفرقه: {x['other_income']:,} تومان\n"
    f"برگشت وجه: {x['refunds']:,} تومان\nتسویه نمایندگان: {x['payouts']:,} تومان\n"
    f"خالص جریان نقدی: <b>{x['net_cash']:,} تومان</b>\nرسیدهای نیازمند بررسی/دارای مغایرت: {x['unmatched']}\n\n"
    f"<b>فروش روزانه</b>\n{daily or 'فروشی در این بازه ثبت نشده است.'}")
   return await c.message.answer(text,reply_markup=kb([[('بازه دیگر','tgfinance:reports')],[('حسابداری','tgfinance:home')]]))
  if action=='expense':
   await state.set_state(Flow.finance_expense)
   return await c.message.answer('هزینه را با قالب زیر ارسال کنید:\nدسته|مبلغ|تاریخ YYYY-MM-DD|فروشنده|توضیحات\nمثال: سرور|250000|2026-12-07|Provider|هزینه ماهانه')
  if action=='adjustment':
   await state.set_state(Flow.finance_adjustment)
   return await c.message.answer('گردش را با قالب زیر ارسال کنید:\nincome یا refund|دسته|مبلغ|مرجع|توضیحات\nمثال: income|درآمد متفرقه|50000|R-1|توضیح')
  if action=='reconciliations':
   items=await asyncio.to_thread(reconciliation_list,cfg.database_path,30); buttons=[]
   for x in items:
    buttons.append([(f"#{x['id']} سفارش {x['order_id']} | {x['amount']:,} | {x['status']}",f"tgfinance:reconcile:{x['id']}:matched")])
    if x['receipt_file_id']: buttons.append([(f"📎 رسید سفارش #{x['order_id']}",f"tgfinance:receipt:{x['id']}")])
   buttons.append([('⬅️ حسابداری','tgfinance:home')])
   return await c.message.answer('رسیدهای نیازمند بررسی یا دارای مغایرت:',reply_markup=kb(buttons))
  if action.startswith('receipt:'):
   try: rid=int(action.split(':',1)[1])
   except ValueError: return await c.message.answer('شناسه رسید نامعتبر است.')
   x=await asyncio.to_thread(reconciliation_receipt,cfg.database_path,rid)
   if not x or not x['receipt_file_id']: return await c.message.answer('فایل رسید برای این سفارش موجود نیست.')
   return await bot.send_photo(c.from_user.id,x['receipt_file_id'],caption=f"رسید سفارش #{x['order_id']} | {escape(x['username'])} | {x['amount']:,} تومان")
  if action.startswith('reconcile:'):
   if not await bot_permission(c.from_user.id,'finance.manage'): return await c.message.answer('مجوز مدیریت تطبیق پرداخت را ندارید.')
   try: _,rid,status=action.split(':',2); rid=int(rid)
   except ValueError: return await c.message.answer('شناسه تطبیق نامعتبر است.')
   if status not in ('matched','disputed','needs_review'): return await c.message.answer('وضعیت نامعتبر است.')
   items=await asyncio.to_thread(reconciliation_list,cfg.database_path,50); x=next((v for v in items if v['id']==rid),None)
   if not x: return await c.message.answer('رکورد تطبیق پیدا نشد یا قبلاً از فهرست بررسی خارج شده است.')
   try:
    await asyncio.to_thread(reconciliation_update,cfg.database_path,rid,status,x['reference'],x['note'],str(c.from_user.id))
    return await c.message.answer('وضعیت تطبیق ذخیره شد.',reply_markup=kb([[('فهرست مغایرت‌ها','tgfinance:reconciliations')],[('حسابداری','tgfinance:home')]]))
   except Exception as e: return await c.message.answer('ذخیره تطبیق ناموفق بود: '+escape(str(e)[:250]))

 @dp.message(Flow.finance_expense)
 async def telegram_finance_expense(m:Message,state):
  if not await bot_permission(m.from_user.id,'finance.manage'): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('ثبت هزینه لغو شد.')
  parts=raw.split('|')
  if len(parts)!=5: return await m.answer('قالب صحیح: دسته|مبلغ|YYYY-MM-DD|فروشنده|توضیحات')
  try:
   await asyncio.to_thread(finance_add_expense,cfg.database_path,parts[0],int(parts[1]),parts[2],parts[3],parts[4],str(m.from_user.id))
   await state.clear()
   return await m.answer('هزینه ثبت شد.',reply_markup=kb([[('گزارش ماه جاری','tgfinance:summary:month')],[('حسابداری','tgfinance:home')]]))
  except Exception as e: return await m.answer('ثبت هزینه ناموفق بود: '+escape(str(e)[:250]))

 @dp.message(Flow.finance_adjustment)
 async def telegram_finance_adjustment(m:Message,state):
  if not await bot_permission(m.from_user.id,'finance.manage'): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('ثبت گردش مالی لغو شد.')
  parts=raw.split('|')
  if len(parts)!=5: return await m.answer('قالب صحیح: income یا refund|دسته|مبلغ|مرجع|توضیحات')
  kind={'income':'other_income','refund':'refund'}.get(parts[0].strip().lower())
  if not kind: return await m.answer('نوع باید income یا refund باشد.')
  try:
   await asyncio.to_thread(finance_add_adjustment,cfg.database_path,kind,parts[1],int(parts[2]),parts[3],parts[4],str(m.from_user.id))
   await state.clear()
   return await m.answer('گردش مالی ثبت شد.',reply_markup=kb([[('گزارش ماه جاری','tgfinance:summary:month')],[('حسابداری','tgfinance:home')]]))
  except Exception as e: return await m.answer('ثبت گردش مالی ناموفق بود: '+escape(str(e)[:250]))


 @dp.callback_query(F.data.startswith('tgops:'))
 async def telegram_ops_tools(c:CallbackQuery,state):
  action=c.data.split(':',1)[1]
  required='system.view' if action=='health' else 'settings.manage'
  if not await bot_permission(c.from_user.id,required): return await c.answer('مجوز مشاهده سیستم یا تنظیمات لازم را ندارید.',show_alert=True)
  await c.answer()
  if action=='health':
   try:
    x=await asyncio.to_thread(get_host_metrics)
    panel_state='نامشخص'; inbound_count=0
    try:
     inbounds=await panel.list_inbounds(); inbound_count=len(inbounds); panel_state='متصل' if inbounds is not None else 'نامشخص'
    except Exception as e:
     panel_state='خطا: '+str(e)[:100]
    ram=x['ram']; disk=x['disk']; uptime=int(x['uptime_seconds']); days,rem=divmod(uptime,86400); hours,rem=divmod(rem,3600); minutes=rem//60
    cpu='نامشخص' if x['cpu_percent'] is None else f"{x['cpu_percent']}٪"
    report=await asyncio.to_thread(collect_system_health,cfg.database_path,panel_ok=(panel_state=='متصل'),inbound_count=inbound_count)
    service_text=' | '.join(f"{name}: {status}" for name,status in report['services'].items())
    backup_age='ثبت نشده' if report['latest_backup']['age_hours'] is None else f"{report['latest_backup']['age_hours']} ساعت قبل"
    issue_text='؛ '.join(report['issues'][:4]) if report['issues'] else 'موردی شناسایی نشد'
    return await c.message.answer(
     f"🖥 <b>وضعیت میزبان ربات</b>\nنام میزبان: <code>{escape(x['hostname'])}</code>\nIP عمومی: <code>{escape(x['public_ip'])}</code>\n"
     f"CPU: {cpu} ({x['cpu_cores']} هسته)\nRAM: {ram['used']//1024**2:,}/{ram['total']//1024**2:,} MB ({ram['percent']}٪)\n"
     f"دیسک: {disk['used']//1024**3:,}/{disk['total']//1024**3:,} GB ({disk['percent']}٪)\n"
     f"فضای آزاد: {disk['free']//1024**3:,} GB\nآپ‌تایم میزبان: {days} روز و {hours} ساعت و {minutes} دقیقه\n"
     f"اتصال API پنل VPN-UI: {escape(panel_state)}\nتعداد Inbound قابل‌خواندن: {inbound_count}\n"
     f"وضعیت سرویس‌ها: {escape(service_text)}\nسلامت دیتابیس: {escape(report['database_integrity'])}\n"
     f"آخرین بکاپ: {escape(backup_age)}\nوضعیت کلی: {'سالم' if report['ok'] else 'نیازمند بررسی'}\n"
     f"هشدارها: {escape(issue_text)}",
     reply_markup=kb([[('🔄 بروزرسانی','tgops:health')],[('مدیریت ربات','admin:home')]]))
   except Exception as e: return await c.message.answer('خواندن وضعیت میزبان ناموفق بود: '+escape(str(e)[:200]))
  if action=='renewals':
   enabled=await get_setting(cfg.database_path,'renewal_reminders_enabled','1')
   days=await get_setting(cfg.database_path,'renewal_reminder_days','3,1')
   return await c.message.answer(f"🔁 <b>یادآوری تمدید هوشمند</b>\nوضعیت: {'فعال' if enabled=='1' else 'غیرفعال'}\nروزهای یادآوری: <code>{escape(days)}</code>",reply_markup=kb([[('فعال‌سازی','tgops:renewals:enable'),('غیرفعال‌سازی','tgops:renewals:disable')],[('✏️ تغییر روزها','tgops:renewals:days')],[('مدیریت ربات','admin:home')]]))
  if action.startswith('renewals:'):
   parts=action.split(':')
   if len(parts)!=2: return await c.message.answer('عملیات تمدید نامعتبر است.')
   if parts[1] in ('enable','disable'):
    await set_setting(cfg.database_path,'renewal_reminders_enabled','1' if parts[1]=='enable' else '0')
    return await c.message.answer('تنظیمات یادآوری تمدید ذخیره شد.',reply_markup=kb([[('بازگشت','tgops:renewals')]]))
   if parts[1]=='days':
    await state.set_state(Flow.renewal_days)
    return await c.message.answer('روزهای یادآوری را با کاما وارد کنید (۱ تا ۳۰، حداکثر ۵ مورد). مثال: 7,3,1')
  if action=='automation':
   enabled=await get_setting(cfg.database_path,'sales_reminders_enabled','1')
   hours=await get_setting(cfg.database_path,'sales_reminder_hours','2,24')
   from .sales_automation import DEFAULT_TEMPLATE
   template=await get_setting(cfg.database_path,'sales_reminder_template',DEFAULT_TEMPLATE)
   return await c.message.answer(f"🤖 <b>پیگیری خودکار سفارش‌های بدون رسید</b>\nوضعیت: {'فعال' if enabled=='1' else 'غیرفعال'}\nساعت‌ها: <code>{escape(hours)}</code>\nمتن: {escape(template[:700])}",reply_markup=kb([[('فعال‌سازی','tgops:automation:enable'),('غیرفعال‌سازی','tgops:automation:disable')],[('✏️ تغییر ساعت‌ها','tgops:automation:hours'),('✏️ تغییر متن','tgops:automation:template')],[('مدیریت ربات','admin:home')]]))
  if action.startswith('automation:'):
   parts=action.split(':')
   if len(parts)!=2: return await c.message.answer('عملیات اتوماسیون نامعتبر است.')
   if parts[1] in ('enable','disable'):
    await set_setting(cfg.database_path,'sales_reminders_enabled','1' if parts[1]=='enable' else '0')
    return await c.message.answer('تنظیمات اتوماسیون فروش ذخیره شد.',reply_markup=kb([[('بازگشت','tgops:automation')]]))
   if parts[1]=='hours':
    await state.set_state(Flow.automation_hours)
    return await c.message.answer('ساعت‌های پیگیری را با کاما وارد کنید (۱ تا ۱۶۸ ساعت، حداکثر ۵ مقدار). مثال: 2,24')
   if parts[1]=='template':
    await state.set_state(Flow.automation_template)
    return await c.message.answer('متن پیام را ارسال کنید. متغیرهای مجاز: {order_id} ، {username} ، {amount}')
 
 @dp.message(Flow.renewal_days)
 async def telegram_set_renewal_days(m:Message,state):
  if not await bot_permission(m.from_user.id,'settings.manage'): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('تغییر روزهای تمدید لغو شد.')
  try:
   days=parse_renewal_days(raw)
   await set_setting(cfg.database_path,'renewal_reminder_days',days)
   await state.clear()
   return await m.answer('روزهای یادآوری تمدید ذخیره شد: '+days,reply_markup=kb([[('تنظیمات تمدید','tgops:renewals')]]))
  except Exception as e: return await m.answer('مقدار نامعتبر است: '+escape(str(e)[:200]))

 @dp.message(Flow.automation_hours)
 async def telegram_set_automation_hours(m:Message,state):
  if not await bot_permission(m.from_user.id,'settings.manage'): await state.clear(); return
  raw=(m.text or '').strip()
  if raw=='/cancel': await state.clear(); return await m.answer('تغییر ساعت‌های اتوماسیون لغو شد.')
  try:
   hours=parse_sales_reminder_hours(raw)
   await set_setting(cfg.database_path,'sales_reminder_hours',hours)
   await state.clear()
   return await m.answer('ساعت‌های پیگیری ذخیره شد: '+hours,reply_markup=kb([[('اتوماسیون فروش','tgops:automation')]]))
  except Exception as e: return await m.answer('مقدار نامعتبر است: '+escape(str(e)[:200]))

 @dp.message(Flow.automation_template)
 async def telegram_set_automation_template(m:Message,state):
  if not await bot_permission(m.from_user.id,'settings.manage'): await state.clear(); return
  raw=m.text or ''
  if raw.strip()=='/cancel': await state.clear(); return await m.answer('تغییر متن اتوماسیون لغو شد.')
  try:
   template=validate_sales_reminder_template(raw)
   await set_setting(cfg.database_path,'sales_reminder_template',template)
   await state.clear()
   return await m.answer('متن یادآوری ذخیره شد.',reply_markup=kb([[('اتوماسیون فروش','tgops:automation')]]))
  except Exception as e: return await m.answer('متن نامعتبر است: '+escape(str(e)[:200]))

 @dp.message(Command('gateways'))
 async def telegram_gateway_list(m:Message):
  if getattr(m.chat,'type','private')!='private':
   return await m.answer('برای امنیت کلیدها، مدیریت درگاه فقط در گفتگوی خصوصی ربات انجام می‌شود.')
  owner_type='manager'; owner_id=0
  if not admin(m.from_user.id):
   rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
   if not rep: return await m.answer('فقط مدیر یا نماینده فعال می‌تواند تنظیمات درگاه را مدیریت کند.')
   owner_type='representative'; owner_id=int(rep['id'])
  def read_rows():
   import sqlite3
   conn=sqlite3.connect(cfg.database_path); conn.row_factory=sqlite3.Row
   try: return list_tenant_gateway_configs(conn,owner_type,owner_id)
   finally: conn.close()
  rows=await asyncio.to_thread(read_rows)
  labels={'idpay':'آیدی‌پی','payping':'پی‌پینگ','nextpay':'نکست‌پی','vandar':'وند‌ار'}
  states={x['provider']:x for x in rows}
  lines=['🏦 <b>درگاه‌های بانکی شما</b>']
  for provider in ('idpay','payping','nextpay','vandar'):
   row=states.get(provider)
   status='🟢 فعال' if row and row['enabled'] else ('⚪ ثبت‌شده و غیرفعال' if row else '🔴 تنظیم‌نشده')
   mode='آزمایشی' if row and row['sandbox'] else 'واقعی'
   lines.append(f'{labels[provider]}: {status}'+(f' · {mode}' if row else ''))
  lines.append('\nثبت یا تغییر کلید: /gateway PROVIDER API_KEY sandbox')
  lines.append('فعال‌سازی واقعی: /gateway PROVIDER API_KEY live')
  lines.append('غیرفعال‌سازی: /gateway PROVIDER off')
  return await m.answer('\n'.join(lines))

 @dp.message(Command('gateway'))
 async def telegram_gateway_configure(m:Message):
  if getattr(m.chat,'type','private')!='private':
   return await m.answer('برای امنیت کلید پذیرنده، این دستور را فقط در گفتگوی خصوصی ربات اجرا کنید.')
  parts=(m.text or '').split()
  if len(parts) not in (3,4):
   return await m.answer('قالب:\n/gateway idpay API_KEY sandbox\n/gateway payping API_KEY live\n/gateway nextpay API_KEY sandbox\n/gateway vandar off')
  provider=parts[1].strip().lower()
  if provider not in ('idpay','payping','nextpay','vandar'):
   return await m.answer('درگاه باید یکی از idpay، payping، nextpay یا vandar باشد.')
  owner_type='manager'; owner_id=0
  if not admin(m.from_user.id):
   rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
   if not rep: return await m.answer('فقط مدیر یا نماینده فعال می‌تواند درگاه ثبت کند.')
   owner_type='representative'; owner_id=int(rep['id'])
  raw_secret=parts[2].strip()
  sandbox=True
  if len(parts)==4:
   mode=parts[3].strip().lower()
   if mode not in ('sandbox','live'):
    return await m.answer('حالت باید sandbox یا live باشد.')
   sandbox=(mode=='sandbox')
  try:
   if raw_secret.lower()=='off':
    def disable():
     import sqlite3
     conn=sqlite3.connect(cfg.database_path); conn.row_factory=sqlite3.Row
     try:
      old=get_tenant_gateway_config(conn,owner_type,owner_id,provider)
      if not old: raise ValueError('برای این درگاه کلیدی ثبت نشده است.')
      save_tenant_gateway_config(conn,owner_type,owner_id,provider,old['secret'],False,old['sandbox'])
      conn.commit()
     finally: conn.close()
    await asyncio.to_thread(disable)
    return await m.answer('درگاه غیرفعال شد؛ کلید ذخیره‌شده حذف نشد.')
   if len(raw_secret)<8 or len(raw_secret)>2000:
    return await m.answer('کلید پذیرنده از نظر طول معتبر نیست.')
   try: await m.delete()
   except Exception: logging.warning('could not delete Telegram message containing gateway credential')
   def save():
    import sqlite3
    conn=sqlite3.connect(cfg.database_path)
    try:
     save_tenant_gateway_config(conn,owner_type,owner_id,provider,raw_secret,True,sandbox)
     conn.commit()
    finally: conn.close()
   await asyncio.to_thread(save)
   return await m.answer('کلید درگاه به‌صورت رمز‌شده ذخیره و درگاه فعال شد. ابتدا پرداخت آزمایشی را بررسی کنید.')
  except Exception as exc:
   return await m.answer('ذخیره تنظیمات ناموفق بود: '+escape(str(exc)[:180]))

 # Admin tools
 @dp.message(Command('orders'))
 async def admin_orders(m:Message):
  if not admin(m.from_user.id): return
  rows=await orders_review(cfg.database_path)
  await m.answer('\n'.join(f"#{x['id']} {x['username']} | {order_display_label(x)} | {x['amount']} تومان" for x in rows) or 'سفارش در انتظار بررسی وجود ندارد.')
 @dp.message(Command('stats'))
 async def admin_stats(m:Message):
  if not admin(m.from_user.id): return
  u,a,s,o=await stats(cfg.database_path); activity=await user_activity_stats(cfg.database_path)
  await m.answer(f'👥 آمار کاربران\nکل کاربران: {activity["total"]}\nورودی امروز: {activity["new_today"]}\nورودی ۷ روز اخیر: {activity["new_7d"]}\nورودی ۳۰ روز اخیر: {activity["new_30d"]}\nفعال در ۲۴ ساعت: {activity["active_24h"]}\nفعال در ۳۰ روز: {activity["active_30d"]}\n\nاشتراک فعال: {a}\nفروش تأییدشده: {s:,} تومان\nکل سفارش‌ها: {o}')
 @dp.message(Command('plans'))
 async def admin_plans(m:Message):
  if not admin(m.from_user.id): return
  ps=await plans(cfg.database_path); await m.answer('\n'.join(f"{p['code']} | {protocol_display_label(p['protocol'])} | {volume_display_label(p['volume_gb'])} | {persian_number(p['months'])} ماه | {p['price']} تومان" for p in ps) or 'بدون پلن')
 @dp.message(Command('topupprice'))
 async def set_traffic_topup_price(m:Message):
  parts=(m.text or '').split()
  if len(parts)!=2 or not parts[1].isdigit():
   return await m.answer('فرمت: /topupprice AMOUNT\nقیمت هر گیگ افزایش حجم به تومان.')
  price=int(parts[1])
  if not 1<=price<=10**12:
   return await m.answer('قیمت باید عددی مثبت و معتبر باشد.')
  if admin(m.from_user.id):
   await set_setting(cfg.database_path,'traffic_topup_price_per_gb',str(price))
   return await m.answer(f'قیمت افزایش حجم مشتریان مدیر ذخیره شد: هر گیگ {price:,} تومان')
  rep=await asyncio.to_thread(representative_for_telegram,cfg.database_path,m.from_user.id)
  if not rep or not permission_enabled(rep,'accounts.manage'):
   return await m.answer('برای تنظیم قیمت افزایش حجم، دسترسی مدیریت اشتراک‌ها لازم است.')
  import json
  async with connect(cfg.database_path) as db:
   row=await (await db.execute('SELECT price_rules_json FROM representatives WHERE id=? AND active=1',(int(rep['id']),))).fetchone()
   if not row: return await m.answer('نمایندگی فعال پیدا نشد.')
   try: rules=json.loads(row['price_rules_json'] or '{}')
   except (TypeError,ValueError): rules={}
   rules['topup_price_per_gb']=price
   await db.execute('UPDATE representatives SET price_rules_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(json.dumps(rules,ensure_ascii=False),int(rep['id'])))
   await db.commit()
  await m.answer(f'قیمت افزایش حجم مشتریان نمایندگی شما ذخیره شد: هر گیگ {price:,} تومان')

 @dp.message(Command('setprice'))
 async def admin_price(m:Message):
  if not admin(m.from_user.id): return
  x=(m.text or '').split()
  if len(x)!=3 or not x[2].isdigit(): return await m.answer('فرمت: /setprice CODE AMOUNT')
  n=await set_price(cfg.database_path,x[1],int(x[2])); await m.answer('قیمت به‌روزرسانی شد.' if n else 'کد پلن پیدا نشد.')
 @dp.message(Command('addplan'))
 async def admin_addplan_removed(m:Message):
  if admin(m.from_user.id): await m.answer('افزودن سرویس فقط از منوی ⚙️ مدیریت ربات انجام می‌شود.')
 @dp.message(Command('setcard'))
 async def admin_card(m:Message):
  if not admin(m.from_user.id): return
  await m.answer('تنظیمات کارت‌به‌کارت از منوی مدیریت ربات انجام می‌شود.',reply_markup=kb([[('💳 بازکردن تنظیمات کارت‌به‌کارت','admin:cardpayment')]]))
 @dp.message(Command('users'))
 async def admin_users(m:Message):
  if not admin(m.from_user.id): return
  async with connect(cfg.database_path) as db: rows=await (await db.execute('SELECT telegram_id,username,first_name,last_name,first_seen,last_seen FROM users ORDER BY first_seen DESC LIMIT 50')).fetchall()
  await m.answer('\n'.join(f"{r['telegram_id']} | {((r['first_name'] or '')+' '+(r['last_name'] or '')).strip() or '-'} | @{r['username'] or '-'} | آخرین فعالیت: {r['last_seen'] or '-'}" for r in rows) or 'کاربری ثبت نشده')
 @dp.message(Command('backup'))
 async def admin_backup(m:Message):
  if not admin(m.from_user.id): return
  from datetime import datetime
  dest=cfg.database_path+'.backup-'+datetime.now().strftime('%Y%m%d-%H%M%S')
  shutil.copy2(cfg.database_path,dest); await m.answer_document(__import__('aiogram').types.FSInputFile(dest),caption='نسخه پشتیبان دیتابیس')
 @dp.message(Command('broadcast'))
 async def admin_broadcast(m:Message,state):
  if not admin(m.from_user.id): return
  await state.set_state(Flow.broadcast); await m.answer('متن پیام همگانی را بفرستید.')
 @dp.message(Flow.broadcast)
 async def broadcast(m:Message,state):
  if not admin(m.from_user.id): return
  await state.clear()
  async with connect(cfg.database_path) as db: rows=await (await db.execute('SELECT telegram_id FROM users')).fetchall()
  sent=0
  for r in rows:
   try: await bot.send_message(r['telegram_id'],m.text or ''); sent+=1
   except Exception: pass
  await m.answer(f'ارسال شد: {sent}')
 @dp.message(Command('cancel'))
 async def cancel(m:Message,state): await state.clear(); await m.answer('لغو شد.')
 async def renewal_reminder_worker():
  while True:
   try:
    enabled=await get_setting(cfg.database_path,'renewal_reminders_enabled','1')
    if enabled!='0':
     raw_days=await get_setting(cfg.database_path,'renewal_reminder_days','3,1')
     days=[]
     for value in raw_days.split(','):
      value=value.strip()
      if value.isdigit() and 1<=int(value)<=30:
       days.append(int(value))
     async def send_reminder(uid,text,account_id):
      await bot.send_message(
       uid,text,
       reply_markup=kb([[('🔄 تمدید همین سرویس',f'renew:{account_id}')]])
      )
     result=await run_renewal_reminder_cycle(
      cfg.database_path,send_reminder,days=days or (3,1)
     )
     if result['sent'] or result['failed']:
      logging.info('renewal reminders: %s',result)
   except asyncio.CancelledError:
    raise
   except Exception:
    logging.exception('renewal reminder cycle failed')
   await asyncio.sleep(6*60*60)

 async def sales_automation_worker():
  while True:
   try:
    async def send_payment_reminder(uid,message,order_id):
     await bot.send_message(
      uid,escape(message),
      reply_markup=kb([[('💳 نمایش کارت و ارسال رسید',f'remindorder:{order_id}')]])
     )
    result=await run_sales_reminder_cycle(
     cfg.database_path,send_payment_reminder
    )
    if result.get('sent') or result.get('failed'):
     logging.info('sales automation reminders: %s',result)
   except asyncio.CancelledError:
    raise
   except Exception:
    logging.exception('sales automation reminder cycle failed')
   await asyncio.sleep(15*60)

 async def quota_alert_worker():
  while True:
   try:
    raw=await get_setting(cfg.database_path,'quota_alert_thresholds','80,95,100')
    thresholds=[]
    for value in raw.split(','):
     value=value.strip()
     if value.isdigit() and 1<=int(value)<=100:
      thresholds.append(int(value))
    from .multi_vpnui import panel_client
    from .representative_panel import panel_for_representative
    def quota_panel(account):
     if account['representative_id'] is not None:
      return panel_for_representative(cfg,int(account['representative_id']))
     return panel_client(cfg,panel_id=account['panel_id'])
    async def send_quota_alert(uid,message,account_id,threshold):
     await bot.send_message(uid,escape(message),reply_markup=kb([[('🔄 تمدید',f'renew:{account_id}'),('➕ افزایش حجم',f'topup:{account_id}')]]))
    result=await run_quota_alert_cycle(
     cfg.database_path,quota_panel,
     send_quota_alert,thresholds=thresholds or (80,95,100)
    )
    if result.get('sent') or result.get('failed'):
     logging.info('quota alert cycle: %s',result)
   except asyncio.CancelledError:
    raise
   except Exception:
    logging.exception('quota alert cycle failed')
   await asyncio.sleep(6*60*60)

 async def system_health_worker():
  while True:
   try:
    await asyncio.to_thread(create_automatic_backup,cfg.database_path)
    panel_ok=None; inbound_count=None
    try:
     inbounds=await panel.list_inbounds()
     panel_ok=inbounds is not None
     inbound_count=len(inbounds or [])
    except Exception:
     panel_ok=False
    report=await asyncio.to_thread(collect_system_health,cfg.database_path,panel_ok,inbound_count)
    codes=[]
    for service,status in report['services'].items():
     if status not in ('active','unknown'): codes.append('service:'+service)
    if report['database_integrity']!='ok': codes.append('database')
    metrics=report['metrics']
    if metrics['disk']['percent']>=90: codes.append('disk')
    if metrics['ram']['percent']>=90: codes.append('ram')
    if metrics['cpu_percent'] is not None and metrics['cpu_percent']>=95: codes.append('cpu')
    backup_age=report['latest_backup']['age_hours']
    if backup_age is None or backup_age>=48: codes.append('backup')
    if panel_ok is False: codes.append('vpnui')
    signature='|'.join(sorted(codes))
    previous=await get_setting(cfg.database_path,'health_alert_signature','')
    if signature!=previous:
     if signature:
      message='🚨 هشدار سلامت AMIN SALES\n'+'\n'.join('• '+escape(issue) for issue in report['issues'][:8])
     elif previous:
      message='✅ وضعیت سلامت AMIN SALES به حالت عادی بازگشت.'
     else:
      message=''
     if message:
      delivered=False
      for aid in cfg.admin_ids:
       try:
        await bot.send_message(aid,message)
        delivered=True
       except Exception:
        logging.exception('system health alert delivery failed for admin %s',aid)
      if delivered:
       await set_setting(cfg.database_path,'health_alert_signature',signature)
   except asyncio.CancelledError:
    raise
   except Exception:
    logging.exception('system health monitor cycle failed')
   await asyncio.sleep(5*60)

 reminder_task=asyncio.create_task(renewal_reminder_worker())
 sales_task=asyncio.create_task(sales_automation_worker())
 health_task=asyncio.create_task(system_health_worker())
 quota_task=asyncio.create_task(quota_alert_worker())
 try:
  # Match the polling startup used by the previously working 22-Nov release.
  await dp.start_polling(main_bot,*rep_bots)
 finally:
  reminder_task.cancel()
  sales_task.cancel()
  health_task.cancel()
  quota_task.cancel()
  for task in (reminder_task,sales_task,health_task,quota_task):
   try:
    await task
   except asyncio.CancelledError:
    pass
  await panel.close()
  await main_bot.session.close()
  for representative_bot in rep_bots:
   await representative_bot.session.close()
if __name__=='__main__': asyncio.run(main())
