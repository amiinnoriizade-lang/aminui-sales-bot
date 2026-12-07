#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="${APP_DIR:-/opt/aminui-sales-bot}"
if [[ $EUID -ne 0 ]]; then echo "Run as root" >&2; exit 1; fi
cd "$APP_DIR"; [[ -f .env ]] || { echo ".env missing; install bot first" >&2; exit 1; }
.venv/bin/python -m pip install -r requirements.txt
getv(){ .venv/bin/python - "$1" <<'PY'
import sys
from dotenv import dotenv_values
print(dotenv_values(".env").get(sys.argv[1]) or "")
PY
}
u="$(getv WEB_ADMIN_USER)"; p="$(getv WEB_ADMIN_PASSWORD)"; s="$(getv WEB_SESSION_SECRET)"
public_url="$(getv WEB_PUBLIC_URL)"
cookie_secure="$(getv WEB_COOKIE_SECURE)"
if [[ -z "$p" ]]; then read -r -p "Web admin username [admin]: " v; u="${v:-admin}"; while true; do read -r -s -p "Web admin password (min 14 chars): " p; echo; [[ ${#p} -ge 14 ]] && break; echo "Password too short."; done; fi
if [[ -z "$public_url" ]]; then
 read -r -p "Public HTTPS URL for customer portal (optional, e.g. https://sales.example.com): " public_url
fi
if [[ -n "$public_url" && "$public_url" != https://* ]]; then
 echo "WEB_PUBLIC_URL must start with https://; leave it empty to disable customer portal links." >&2
 exit 1
fi
[[ -n "$s" ]] || s="$(.venv/bin/python -c 'import secrets;print(secrets.token_urlsafe(48))')"
[[ -n "$cookie_secure" ]] || cookie_secure=true
export WEB_ADMIN_USER="$u" WEB_ADMIN_PASSWORD="$p" WEB_SESSION_SECRET="$s" WEB_PUBLIC_URL="$public_url" WEB_COOKIE_SECURE="$cookie_secure"
.venv/bin/python - <<'PY'
import os
from dotenv import set_key
for k in ("WEB_ADMIN_USER","WEB_ADMIN_PASSWORD","WEB_SESSION_SECRET","WEB_PUBLIC_URL","WEB_COOKIE_SECURE"):
 set_key(".env",k,os.environ[k],quote_mode="always")
PY
chmod 600 .env
cat >/etc/systemd/system/aminui-sales-web.service <<UNIT
[Unit]
Description=AMIN Sales Crystal Web Admin
After=network-online.target aminui-sales-bot.service
Wants=network-online.target
[Service]
Type=simple
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/gunicorn --workers 2 --threads 4 --bind 127.0.0.1:8091 --timeout 60 app.web:app
Restart=on-failure
RestartSec=5
User=root
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ReadWritePaths=$APP_DIR
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
# The Telegram bot reads WEB_PUBLIC_URL from the systemd environment file at startup.
if systemctl is-active --quiet aminui-sales-bot; then
  systemctl restart aminui-sales-bot
fi
systemctl enable --now aminui-sales-web
systemctl is-active --quiet aminui-sales-web
echo "Web admin active on 127.0.0.1:8091 (keep private; use Nginx reverse proxy)."
