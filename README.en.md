# AMIN SALES — VPN Subscription Sales and Management Bot

A Telegram sales and account-management bot for a single VPN-UI panel instance. It connects to the panel HTTP API and stores local application data in SQLite.

## Overview and features

AMIN SALES combines a Telegram sales bot and a web administration panel, connected to one VPN-UI instance. This document describes the `main` branch; see the [payment integration guide](docs/PAYMENTS.md) for provider setup and limitations.

- Persian customer menu and graphical Telegram admin menu.
- Fixed plans and volume-priced services (volume × price per GB per month × months).
- Customer-selected usernames with duplicate checks in the bot and panel.
- Shared bot/web card-to-card checkout: show destination card and exact amount, accept a receipt photo in the bot, and let admins review from Telegram or the web orders page.
- VLESS and L2TP account provisioning. The L2TP/IPsec PSK is read from the selected inbound settings.
- OpenVPN TCP/UDP profile delivery when the connected panel build provides the supported endpoint.
- One-time 1 GB / 24-hour VLESS trial, configured by an administrator.
- Account listing, renewal, traffic lookup, account enable/disable/delete, support messages, broadcasts, and database backup.
- Representative-to-VPN-UI Reseller linking: validate and securely store each representative's Reseller credentials, then provision new representative orders through that Reseller account.
- Fernet encryption for stored account credentials.

The bot manages compatible inbounds on one connected VPN-UI instance; it is not a multi-panel manager. WireGuard and OpenConnect provisioning are not implemented in this release.

### Payment methods and operational limits

| Method | Current behavior | Requirements |
|---|---|---|
| ZarinPal / Zibal | Hosted web checkout and server-side verification | Merchant credentials, public HTTPS URL, provider-side testing |
| Coino Live | Hosted crypto checkout, signed webhook and server-side status verification | API key, webhook secret and configured webhook URL |
| Direct crypto wallet | Invoice amount and TXID submission; administrator manually verifies on-chain details | Wallet address and administrator-maintained exchange rate; no automatic blockchain monitoring |
| Card-to-card | Bot and web checkout show the same destination card and exact order amount; customer uploads the receipt in the bot; admins review it in Telegram or the web orders page | Shared card settings and administrator review |
| Custom REST gateway | Server-side create-payment and status-query contract | Compatible HTTPS API and provider credentials; otherwise a dedicated adapter is required |

The default customer purchase and renewal flow uses card-to-card in the bot and web panel. The bot stores the receipt on the shared order; administrators receive the photo in Telegram and can also preview it in the web orders page. Approval from either surface uses the same idempotent provisioning path. A configured gateway is not production-ready until valid merchant credentials, callbacks/webhooks and a real test transaction have been verified. See [docs/PAYMENTS.md](docs/PAYMENTS.md) for the full setup and security details.

## Requirements

- Ubuntu 22.04 or 24.04
- Python 3.10+
- Telegram bot token and numeric Telegram administrator ID(s)
- Reachable VPN-UI panel account with permission to manage inbounds and clients
- Public VPN hostname or IP reachable by customers

## Installation

```bash
git clone https://github.com/amiinnoriizade-lang/aminui-sales-bot.git
cd aminui-sales-bot
sudo bash install.sh
```

The installer asks for the Telegram token, administrator IDs, and VPN-UI connection details. Secrets are entered without being displayed and stored in `.env` with restricted permissions. The encryption key is generated once. Keep a secure backup; never replace it after credentials have been stored.

The installer defaults to `/opt/aminui-sales-bot`, creates the `aminui-sales-bot.service` systemd unit, and starts it automatically. If startup fails, installation stops and prints the service logs. The application directory can be changed with `APP_DIR`.

Start and inspect the service:

```bash
sudo systemctl start aminui-sales-bot
sudo systemctl status aminui-sales-bot --no-pager
sudo journalctl -u aminui-sales-bot -f
```

## First setup in Telegram

1. Send `/start` from an administrator account.
2. Open **مدیریت ربات** (Bot Management).
3. Check the panel connection and review available inbounds.
4. Select an active VLESS inbound for the free trial.
5. Create fixed plans or volume-priced services and select the inbound for each.
6. Configure the card number, cardholder name, and payment instructions.
7. Run `/paneltest` to check panel API read access.

Provisioning creates real clients on the connected panel. Validate your exact VPN-UI build and selected inbound with a controlled test account before offering the service to customers.

## Updating

Run the repository's `update.sh` from the installed application directory as root. The updater is designed to back up application data and settings before updating; review the script and keep an independent backup before production updates.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Security

- Never commit `.env`, environment backups, SQLite databases, or panel credentials.
- Back up `.env` and the SQLite database together, securely and separately from GitHub.
- Keep `APP_ENCRYPTION_KEY`; without it, encrypted credentials cannot be decrypted.
- TLS certificate verification is mandatory.
- Run only one polling instance per Telegram bot token to avoid polling conflicts.


## Project support wallets

**TRON (TRX / TRC20)**
`TUqbpFe8XmL2qcEdQ77SybMU8YW5vf2qGn`

**Bitcoin (BTC)**
`17F1gSMENRr5tAmTnPEoduvtSGGY3KMVzB`

**Polygon**
`0x88B8841E9f47B57f7fd1bBb6375FcA6CB786EE28`

**USDT (TRC20)**
`TFUvPCaon7eBk1Xaoce3geZPjnks3kEaqW`

**BNB**
`0x88B8841E9f47B57f7fd1bBb6375FcA6CB786EE28`

**Ethereum (ETH)**
`0x88B8841E9f47B57f7fd1bBb6375FcA6CB786EE28`

Always select the exact currency and network. Transfers on the wrong network may result in permanent loss.

## Full installation and setup

Run on the server:

```bash
git clone https://github.com/amiinnoriizade-lang/aminui-sales-bot.git
cd aminui-sales-bot
sudo bash install.sh
```

The installer asks for the Telegram bot token, numeric administrator ID(s), VPN-UI panel URL (including port and base path), panel username and password, and optionally the public VPN host/IP. Secrets are not echoed and are stored in `.env` with restricted permissions. The encryption key is generated once; back it up securely and never replace it after account credentials have been stored.

Default installation path: `/opt/aminui-sales-bot`. systemd service: `aminui-sales-bot.service`. Set `APP_DIR` to use a different application directory.

Start and inspect:

```bash
sudo systemctl start aminui-sales-bot
sudo systemctl status aminui-sales-bot --no-pager
sudo journalctl -u aminui-sales-bot -f
```

## First Telegram setup

1. Send `/start` from an administrator account.
2. Open **مدیریت ربات** (Bot Management).
3. Review panel inbounds and confirm the connection.
4. Select an active VLESS inbound for the free trial.
5. Create fixed or volume-priced plans and assign an inbound to each.
6. Configure the card number, cardholder name, and payment instructions.
7. Run `/paneltest` to check panel API read access.

Account creation writes real clients to the connected panel. Test the exact panel build and inbound with a controlled account before selling access.

## Updating

As root, from the installed application directory:

```bash
cd /opt/aminui-sales-bot
sudo bash update.sh
```

The updater backs up source, `.env`, and the default SQLite database; installs dependencies; compiles the code; and runs unit tests. It restarts the service only if it was active before the update. If your installation uses another path, enter that directory before running the script.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Additional security notes

Back up `.env` and SQLite together. Keep `APP_ENCRYPTION_KEY`. TLS verification is mandatory. Never publish secrets or databases to GitHub. Run only one polling instance per Telegram bot token.

## Sales web admin

After installing the bot, run `sudo bash install-web.sh`. The web admin uses the same SQLite database and provides dashboard, orders, customers, accounts, fixed plans, and volume-service management.

**Live inbound inventory:** The Plans and Volume Services pages fetch the current inbound list directly from the configured VPN-UI API. Every inbound returned by the panel is displayed with its real ID, protocol, port, remark, and enabled/disabled state. The list is refreshed on each page load; no fake or hard-coded inbound entries are added. If the panel API cannot be reached, the page reports the error instead of showing a fabricated list.

**Provisioning boundary:** Seeing an inbound does not mean account creation is supported for it. The current sales engine provisions and renews VLESS, L2TP, and OpenVPN accounts only. Other real inbounds remain visible for inventory but are not selectable for sales until their provisioning and delivery flows are implemented and tested.

**Volume services:** Administrators can create, edit, and deactivate volume services, select a live enabled inbound of the same supported protocol, and configure price per GB per month, duration, minimum/maximum volume, and OpenVPN TCP/UDP transport. Deactivation preserves the service record for order history. The selected inbound is revalidated against the live panel API on save.

### Representative VPN-UI Reseller connection

The main administrator can link each representative to an existing **Reseller** account in VPN-UI from the representative management page. The application validates the Reseller role through the panel API and stores the credentials encrypted. New orders belonging to that representative are then created through that Reseller's own VPN-UI session, so newly provisioned clients are owned by the representative. Renewals, enable/disable actions, and deletions also use the linked Reseller session. Clients created on inbounds assigned to the Reseller remain visible in the corresponding inbound client list in the main VPN-UI panel.

The web service listens only on `127.0.0.1:8091`; expose it through an HTTPS reverse proxy. See `install-web.sh` and `deploy/nginx-sales.conf.example` for setup. Do not expose port 8091 directly to the internet.


## Additional Web Panel Features

The features below are implemented on the current feature branch. Until this branch is merged into `main`, fresh installations from `main` will not include them.

### Customer portal
- Customers request a private portal link from the Telegram bot menu.
- Links use random tokens, expire after 7 days, and are stored as hashes. Creating a new link revokes the previous one.
- A customer can view only their own accounts and orders. Live usage is shown when the connected VPN-UI API provides it.
- Customers can revoke their portal links from Telegram.
- Set the public HTTPS URL in the bot's `.env` file, then restart the bot:
  `WEB_PUBLIC_URL=https://sales.example.com`
  `sudo systemctl restart aminui-sales-bot`

### Promotions and referrals
- Admins can create percentage or fixed-amount coupon codes, define start/end dates and usage limits, and enable or disable campaigns.
- Reserved coupon redemptions are released when an order is rejected; discounts are not treated as completed sales before successful payment.
- Every customer has a referral code/link. Self-referrals are rejected.
- The admin configures the referral wallet reward. It is credited only after the referred customer's first successful purchase and only once per referred customer.

### Inbound monitoring and sales reports
- The Inbound monitoring page reads live VPN-UI Inbounds and distinguishes enabled, disabled, and unknown states.
- An API outage is reported as unknown, not as an Inbound failure. Monitoring is read-only and does not restart or modify services.
- Sales reports support date/status filters and formatted Excel export.

### Multiple admins and permissions
- The primary admin can create separate staff accounts with passwords of at least 12 characters and assign granular permissions.
- Permissions cover dashboard, orders, customers, accounts, catalog, finance, reports, promotions, support, representatives, monitoring, audit, and backup/restore.
- Staff status and permissions are revalidated on each request. Disabled staff accounts lose access.
- Two-factor authentication (2FA) is intentionally not included.

### Support tickets
- Filter tickets by status and set status, priority, category, and assignee.
- Admin replies are delivered to the customer through Telegram.

### Version 1 API
The primary admin can create and revoke API keys from the API page. A raw key is shown only once; only its SHA-256 hash is stored. Keys are read-only and use separate scopes.

| Endpoint | Required scope | Purpose |
|---|---|---|
| `GET /api/v1/summary` | `summary.read` | Customer, active-account, order, and revenue summary |
| `GET /api/v1/orders?limit=50` | `orders.read` | Orders, capped at 100 rows |
| `GET /api/v1/inbounds` | `inbounds.read` | Inbounds visible through the connected VPN-UI API |

Example:
```bash
curl -H "Authorization: Bearer amin_YOUR_API_KEY" \
  https://sales.example.com/api/v1/summary
```

Never put API keys in URLs or source control. HTTP 401 means the key is invalid or lacks the required scope. HTTP 503 from the Inbounds endpoint may indicate that the VPN-UI API is unavailable.

## Implemented web-panel features

The detailed customer portal, promotions, monitoring, RBAC, ticketing and read-only API descriptions are listed above. The Persian README is the canonical, most complete feature guide; payment integration details are maintained in [docs/PAYMENTS.md](docs/PAYMENTS.md).

## AMIN SALES v2 roadmap

Version 2 is being delivered in ten independently tested stages. Existing bot, VPN-UI provisioning, customer portal, promotions, reports, support, API, backup/restore, and representative tenant isolation must remain compatible.

### Stage 1 — Representative finance
- Per-representative commission rate (0–50%), accrued only after successful account provisioning or renewal.
- Idempotent commission entries linked to their source order.
- Auditable wallet ledger with one-time migration of legacy wallet balances.
- Representative payout requests, reserved available balance, and admin approval/rejection.
- Admin wallet credits/debits with required descriptions; reserved payout funds cannot be debited.
- Separate representative/admin finance views and granular finance permissions.

All amounts in this representative finance module are integer toman. Settlement approval records an internal payout/debit; the actual bank transfer is performed and reconciled by the administrator outside the application.

### Delivered stages
1. Representative finance, commission ledger, wallet, and settlement workflow.
2. Customer CRM and customer history.
3. Automated renewal reminders and renewal follow-up.
4. Expanded representative price books, credit policies, quotas, and performance reporting.
5. Event-based sales automation and retry-safe notifications.

### Remaining stages
6. Expense tracking, accounting, profit/loss, and reconciliation.
7. Advanced support workflows and satisfaction feedback.
8. Session management, security alerts, and expanded audit controls.
9. White-label branding and message/receipt customization.
10. System health monitoring and operational alerts.

### Telegram representative portal
Representatives whose Telegram ID has been linked by the main administrator can use `/rep` or the **Representative portal** bot button. The bot uses the same representative record and permission flags as the web portal and provides:
- Representative dashboard, paid sales, customers, orders, active subscriptions, commissions, and wallet balances.
- Representative-scoped order lists and receipt viewing, customer lists, and subscription lists.
- Wallet ledger, available-to-settle balance, and payout request submission.
- Performance summaries and the last 30 days of daily sales.
- Personal price-book display and referral link.
- Admin-side Telegram account linking, audited in the representative audit log, and settlement approval/rejection from Telegram.

Use `/id` to display a Telegram account ID for administrator linking. Unlinked or inactive representatives cannot open the Telegram portal. Sensitive VPN credentials are never shown in the representative lists. Settlement approval records an internal ledger debit; it does not transfer money through a bank or payment gateway.

See the Persian detailed plan in [docs/ROADMAP_V2.md](docs/ROADMAP_V2.md). Each stage is merged only after its tests and review pass.


### Stage 2 — Customer CRM
- Search customers by Telegram ID or username and filter by customer tags.
- Dedicated customer profiles with order, subscription, and support history.
- Private internal notes with author and timestamp; notes are not sent to customers.
- Add/remove customer tags such as VIP or renewal follow-up.
- Unified activity timeline for orders, subscriptions, support messages, and internal notes.
- Separate staff permissions for viewing customer profiles and managing notes/tags.
- Stored VPN credentials and connection secrets are excluded from CRM profile output.


### Stage 3 — Smart renewal reminders
- Background checks for active paid accounts with an expiry date.
- Admin settings to enable/disable reminders and choose up to five thresholds from 1–30 days.
- Pre-expiry reminders and a one-time expiry notice during the following seven days.
- Each message includes a quick-renew button for the exact account and reuses the existing renewal flow.
- Test accounts, unlimited accounts, and accounts with a pending renewal order are skipped.
- Idempotent reminder keys prevent duplicate messages; failed sends can retry, and a changed expiry starts a new reminder cycle.


### Stage 4 — Advanced reseller price books, quotas, and performance
- Per-representative fixed prices for a plan, Inbound, or protocol, with precedence: plan → Inbound → protocol → default markup/discount.
- Campaign coupons are applied after the representative price rule.
- Enforced open-credit exposure, maximum order amount, maximum pending-order count, and daily/monthly sales amount caps.
- Open credit is the total amount of awaiting-receipt, review, processing, and unknown-provisioning orders; zero means unlimited.
- Representative performance reports show paid revenue, successful orders, customers, active accounts, commissions, settlements, wallet balance, pending exposure, and the last 30 days of sales.


### Stage 5 — Automated sales follow-ups
- Durable queue for payment reminders on orders that are still awaiting a receipt.
- Admin-configurable reminder schedule (1–168 hours, up to five thresholds) and message template.
- Supported template variables: `{order_id}`, `{username}`, and `{amount}`.
- A secure quick action returns the customer to the exact order and reactivates receipt-upload state.
- Pending reminders are cancelled when a receipt is attached or the order changes state.
- Failed sends retry every 15 minutes up to five attempts; jobs older than seven days expire.
- The worker runs with the bot process; no external cron is required.


### Stage 6 — Accounting and payment reconciliation
- Date-filtered financial dashboard for paid revenue, expenses, operating profit, accrued representative commissions, net profit after commission, payouts, and net cash flow.
- Expense entries with category, date, vendor, description, and actor; other-income and refund adjustments with references.
- Payment reconciliation records are created when a receipt is approved, before VPN provisioning; missing receipts are flagged for manual review.
- Reconciliation states: matched, needs review, and disputed, with bank reference and admin notes.
- CSV export includes sales, expenses, other income, refunds, representative settlements, and accrued commissions.
- Reconciliation is manual in this version; no direct bank/payment-gateway integration or automatic bank transfer is claimed.


### Stage 7 — Advanced support center
- Full ticket conversation history for customer messages and admin/operator replies.
- Reusable support macros managed from the web panel.
- Configurable response-time SLA for urgent, high, normal, and low priorities, with overdue indicators.
- SLA deadlines recalculate when priority changes or a ticket is reopened; first-response and close timestamps are recorded.
- Customers can rate a closed ticket from 1–5; only the ticket owner can submit one rating.
- Telegram and web replies are attached to the same ticket; legacy user-based reply buttons remain supported.
- Existing tickets are backfilled into the conversation history without duplicating messages.
 `

## Telegram admin tools

The main administrator can also use these bot menus:

- **Customer CRM:** search by Telegram ID or username, open a customer profile, review recent orders and subscriptions, add private internal notes, and add/remove tags.
- **Promotions:** list coupon codes and usage counts, enable/disable a code, create fixed or percentage discounts, and update the customer referral reward.
- **Support inbox:** filter tickets by status, view the customer message, update ticket status, and send a reply directly from the bot.

These tools are restricted to configured main-admin Telegram IDs and use the same database tables as the web panel. CRM notes are private and are not sent to customers. Support replies are stored only after successful Telegram delivery. See [Telegram admin tools guide](docs/TELEGRAM_ADMIN.md) for command formats and limits.
 `

## Telegram accounting and reports

The main administrator can review today, the last seven days, or the current month from the **Financial reports** menu. Summaries include paid revenue, expenses, operating profit, representative commissions, profit after commission, other income, refunds, payouts, net cash flow, and payment reconciliation exceptions.

The **Accounting** menu supports expense entries, other-income/refund adjustments, and payment reconciliation status updates. It uses the same finance tables as the web panel. See the [Telegram finance guide](docs/TELEGRAM_FINANCE.md) for input formats and formulas.
 `

## Telegram system health and automation settings

The main administrator can inspect the bot host's CPU, RAM, disk, uptime, public IP, and VPN-UI API reachability from Telegram. The bot also supports enabling/disabling renewal reminders, editing reminder days, enabling/disabling unpaid-order follow-ups, editing reminder hours, and changing the reminder message template. See the [Telegram operations guide](docs/TELEGRAM_OPS.md) for limits and details.


### Stage 8 — Security sessions and event monitoring
- Server-side sessions for admins, staff, and representatives; only SHA-256 token hashes are stored.
- Sliding eight-hour session expiry and per-request validation bound to the authenticated account.
- View active sessions, revoke one session, or sign out all other sessions while keeping the current one.
- Audit successful/failed logins, rate-limit lockouts, new-IP logins, and IP changes during active sessions.
- Risk levels and recent security events are shown in the security dashboard.
- Separate `security.view` and `security.manage` staff permissions.
- Two-factor authentication (2FA) remains intentionally out of scope, as requested.
 `

## Telegram staff access and RBAC

The main administrator can link existing web-panel operator accounts to Telegram IDs or revoke that link. Staff use `/staff` to open a permission-specific menu. Current web-panel permissions and account active state are checked on each request, so disabling the account or removing a permission revokes Telegram access as well.

CRM, promotions, support, finance reports, finance mutations, host monitoring, and automation settings are gated separately. Sensitive payment credentials, backup restoration, and direct VPN service administration remain web-only. See the [Telegram staff access guide](docs/TELEGRAM_STAFF.md).


## Card-transfer payments and receipt review

For purchases and renewals, the bot displays the exact order amount, destination card number, cardholder name, and payment instructions. The customer sends the receipt photo in the same bot conversation. The bot forwards the receipt and order details to administrators with approve/reject buttons. The web orders page displays an inline receipt preview and uses the same approval path. A shared order claim prevents duplicate provisioning when an administrator acts from Telegram and another acts from the web panel.

Card details are configured in the web payment settings or Telegram admin menu. Legacy Stars records remain in the database for historical compatibility, but new checkout invoices and Stars rate settings are removed.

## Brand customization and system health

- The same brand settings are also editable from **Bot Admin → Brand Customization** in Telegram.
- The configured URL is used for customer-portal links. DNS, TLS certificates, and reverse-proxy setup remain server-side tasks.
- The health center in the web panel and Telegram admin menu reports CPU/RAM/disk, bot/web systemd services, SQLite integrity, VPN-UI connectivity, and latest backup.
- The bot creates daily SQLite backups in `data/backups`, retains seven days, and alerts administrators when the health state changes.
- Monitoring is read-only and never automatically restarts services or inbounds.

See [Brand Customization and System Health](docs/BRANDING_HEALTH.md).


## Additional capabilities in the current version

This is an additive update. Existing documentation and previously supported workflows are retained. Earlier statements describing the single-panel setup refer to the previous implementation; multi-panel management is an additional capability in the current version.

- **Multiple VPN-UI panels:** register HTTPS panels, test connectivity, map unique inbound IDs to plans, and preserve the owning panel for account creation and renewal. See [Multi-panel VPN-UI guide](docs/MULTI_VPNUI.md).
- **Customer self-service portal:** view subscriptions, status, usage and remaining quota from the owning panel, with protected configuration downloads when supported by the panel API. See [Customer Portal and Smart Alerts](docs/CUSTOMER_PORTAL_AND_ALERTS.md).
- **Smart quota alerts:** notify customers at configured usage thresholds while deduplicating alerts within each quota cycle.
