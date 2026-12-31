# Changelog

## 2.2.10 — 2026-12-31
- Allow customers to purchase traffic top-ups for any active, unexpired, finite-quota account before the existing quota is exhausted.
- Remove redundant live-traffic checks from top-up eligibility and order submission; keep unlimited and expired accounts ineligible.
- Preserve the existing top-up behavior: add quota only after payment approval without changing expiry or consumed traffic.

## 2.2.9 — 2026-12-30
- Persist Telegram ID, username, first and last name for every user interaction.
- Record first entry and last activity through a safe, additive SQLite migration that preserves existing customer records.
- Show daily, weekly and monthly acquisition counts plus 24-hour and 30-day active-user counts in the web CRM and Telegram admin menu.
- Extend customer search, profiles and the Telegram user directory with identity and last-activity details.


## 2.2.8 — 2026-12-29
- Make the desktop manager and representative side navigation independently vertically scrollable without changing the existing mobile horizontal navigation.

## 2.2.7 — 2026-12-28
- Revert only the representative volume-plan label changes from 2.2.6 and restore the previous Telegram display behavior.
- Preserve all features and changes from earlier releases.

## 2.2.6 — 2026-12-27
- Compact representative volume-plan buttons to fit Telegram's 64-character limit while preserving volume range, per-GB monthly price, and duration.
- Show the full representative plan name and complete volume terms after selection; no pricing or ordering behavior changes.

## 2.2.5 — 2026-12-27
- Replace catalog up/down controls with explicit numeric display positions in manager and representative web panels and Telegram menus.
- Apply ordering independently to manager fixed plans, manager volume services, and each representative's own plans.
- Shift intervening items automatically when a new position is saved; validate positions and preserve tenant isolation.

## 2.2.4 — 2026-12-27
- Show the installed application version in the authenticated manager and representative web panels, read directly from VERSION.


## 2.2.3 — 2026-12-27
- Add independent manual display ordering for manager fixed plans and volume services.
- Add tenant-isolated manual ordering for each representative's fixed and volume plans.
- Keep catalog ordering separate from pricing, discounts, plan attributes, and historical orders; new items append to the end.


## 2.2.2 — 2026-12-27
- Standardize spacing in representative fixed-plan buttons: show the duration as `۱ ماه` rather than `۱ماه`.
- Keep plan volume, duration values, prices, and purchase calculations unchanged.

## 2.2.1 — 2026-12-27
- Simplify Telegram volume-service buttons to show only protocol, selectable volume range, and base price per GB.
- Keep existing discount calculations and order totals unchanged; discount details and subscription duration are hidden from the button title.

## Unreleased — AMIN SALES web-panel expansion
- Add private customer portal links with SHA-256 token storage, seven-day expiry, rotation, revocation, and no-cache/referrer protections.
- Add percentage/fixed promotion codes with date windows, usage limits, one-use-per-customer enforcement, reservation, and release after rejected orders.
- Add referral links and one-time rewards after the referred customer's first successfully provisioned paid order.
- Add read-only VPN-UI Inbound monitoring that reports API failures as unknown and does not restart services.
- Expand sales reports with date/status filters, daily totals, and Excel export (up to 10,000 rows).
- Expand support into categorized, prioritized, assignable tickets with Telegram replies.
- Add separate staff accounts with granular role permissions and per-request permission revalidation.
- Add login throttling after eight failed attempts for the same IP/username pair within 15 minutes.
- Add scoped, read-only API v1 with hashed/revocable Bearer keys and usage audit.
- Document new features in Persian, English, Arabic, Russian, and Simplified Chinese.
- Two-factor authentication is intentionally excluded. Referral wallet credits are recorded but are not automatically spent at checkout in this release.

## 0.1.2
- Fix order registration when one or more panel inbounds return `settings.clients` as null or malformed data.
- Ignore empty/non-object client entries safely while checking username uniqueness across inbounds.
- Add regression test for null `clients` responses.

## 0.1.2 (OpenVPN feature set)
- Add OpenVPN account provisioning for the Sir-MmD/vpn-ui API.
- Let the administrator choose TCP or UDP per fixed plan or volume-based service.
- Download the selected inbound's `.ovpn` profile from the panel API at delivery time; never bundle server profiles or certificates in the source repository.
- Send the `.ovpn` document with the customer's username and password, and add a resend action in the customer's account menu.
- Support OpenVPN account renewal, disable and delete using the panel's password identity.
- Persist transport selection through plans, services, orders and accounts with automatic SQLite migrations.
- Keep generic inbound IDs unset in the public `.env.example`; administrators select inbounds from Telegram.
- Add mocked OpenVPN API/account/profile tests.
