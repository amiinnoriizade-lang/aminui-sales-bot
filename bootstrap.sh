#!/usr/bin/env bash
# One-command installer bootstrap: installs Git before cloning the project.
set -Eeuo pipefail
APP_DIR="${APP_DIR:-/opt/aminui-sales-bot}"
REPO="https://github.com/amiinnoriizade-lang/aminui-sales-bot.git"
if [[ $EUID -ne 0 ]]; then echo "Run as root: sudo bash" >&2; exit 1; fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y git ca-certificates curl
mkdir -p "$(dirname "$APP_DIR")"
if [[ -d "$APP_DIR/.git" ]]; then
  origin="$(git -C "$APP_DIR" remote get-url origin)"
  [[ "$origin" == "$REPO" || "$origin" == "${REPO%.git}" ]] || { echo "Existing Git checkout has a different origin: $origin" >&2; exit 1; }
  git -C "$APP_DIR" pull --ff-only origin main
else
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  git clone --depth 1 "$REPO" "$tmp/repo"
  [[ -s "$tmp/repo/.env.example" ]] || { echo "Repository is missing required .env.example" >&2; exit 1; }
  mkdir -p "$APP_DIR"
  # Keep local secrets/data, but copy the tracked template explicitly: the broad
  # .env.* exclusion below would otherwise silently omit .env.example.
  tar -C "$tmp/repo" --exclude='./.git' --exclude='./.env' --exclude='./.env.*' --exclude='./.venv' --exclude='./data' --exclude='./__pycache__' -cf - . | tar -C "$APP_DIR" -xf -
  cp -a "$tmp/repo/.git" "$APP_DIR/.git"
fi
# Restore the tracked template even on a previously failed bootstrap where it
# was omitted from the working tree. Never overwrite the real .env file.
git -C "$APP_DIR" show origin/main:.env.example > "$APP_DIR/.env.example"
[[ -s "$APP_DIR/.env.example" ]] || { echo "Failed to restore .env.example from origin/main" >&2; exit 1; }
chmod +x "$APP_DIR/install.sh" "$APP_DIR/install-web.sh"
APP_DIR="$APP_DIR" bash "$APP_DIR/install.sh"
