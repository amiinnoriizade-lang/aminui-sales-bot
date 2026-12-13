#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="${APP_DIR:-/opt/aminui-sales-bot}"
if [[ $EUID -ne 0 ]]; then echo "Run as root" >&2; exit 1; fi
if [[ ! -r /dev/tty ]]; then echo "خطا: ترمینال تعاملی برای تنظیم وب‌پنل در دسترس نیست." >&2; exit 1; fi
exec 3</dev/tty
cd "$APP_DIR"; [[ -f .env ]] || { echo ".env missing; install bot first" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y nginx curl ca-certificates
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
if [[ -z "$p" ]]; then
 read -r -u 3 -p "Web admin username [admin]: " v; u="${v:-admin}"
 while true; do
  read -r -s -u 3 -p "Web admin password (min 14 chars): " p; echo >&2
  [[ ${#p} -ge 14 ]] && break
  echo "Password too short; enter at least 14 characters." >&2
 done
fi
domain=""
read -r -u 3 -p "Web-panel domain (optional; DNS A must point to this server): " domain
domain="${domain,,}"
if [[ -n "$domain" && ! "$domain" =~ ^[a-z0-9.-]+$ ]]; then echo "Invalid domain name." >&2; exit 1; fi
if [[ -z "$public_url" && -n "$domain" ]]; then public_url="https://$domain"; fi
if [[ -z "$public_url" ]]; then
 read -r -u 3 -p "Public HTTPS URL for customer portal (optional; leave blank if no domain): " public_url
fi
if [[ -n "$public_url" && "$public_url" != https://* ]]; then
 echo "WEB_PUBLIC_URL must start with https://; leave it empty to disable customer portal links." >&2
 exit 1
fi
[[ -n "$s" ]] || s="$(.venv/bin/python -c 'import secrets;print(secrets.token_urlsafe(48))')"
if [[ -z "$cookie_secure" ]]; then
  if [[ -n "$domain" || "$public_url" == https://* ]]; then cookie_secure=true; else cookie_secure=false; fi
fi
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
if systemctl is-active --quiet aminui-sales-bot; then systemctl restart aminui-sales-bot; fi
systemctl enable --now aminui-sales-web
systemctl is-active --quiet aminui-sales-web || { journalctl -u aminui-sales-web -n 60 --no-pager; exit 1; }

# Always install a working reverse proxy; the application remains private on 127.0.0.1.
if [[ -n "$domain" ]]; then
 cat >/etc/nginx/sites-available/aminui-sales-web <<NGINX
server {
    listen 80;
    listen [::]:80;
    server_name $domain;
    client_max_body_size 20M;
    location / {
        proxy_pass http://127.0.0.1:8091;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_read_timeout 120s;
    }
}
NGINX
else
 cat >/etc/nginx/sites-available/aminui-sales-web <<'NGINX'
server {
    listen 8092;
    listen [::]:8092;
    server_name _;
    client_max_body_size 20M;
    location / {
        proxy_pass http://127.0.0.1:8091;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
NGINX
fi
ln -sfn /etc/nginx/sites-available/aminui-sales-web /etc/nginx/sites-enabled/aminui-sales-web
nginx -t
systemctl enable --now nginx
systemctl reload nginx

if [[ -n "$domain" ]]; then
 apt-get install -y certbot python3-certbot-nginx
 if certbot --nginx --non-interactive --agree-tos --register-unsafely-without-email --redirect -d "$domain"; then
   echo "Web panel: https://$domain"
 else
   echo "Web panel HTTP is configured at http://$domain; HTTPS setup failed."
   echo "Check DNS A record and inbound ports 80/443, then run: certbot --nginx -d $domain"
 fi
else
 echo "Web panel reverse proxy: http://SERVER-IP:8092"
 echo "Open TCP port 8092 in the VPS firewall/security group."
fi
echo "Web admin service: active (127.0.0.1:8091)"
echo "Nginx service: $(systemctl is-active nginx)"
