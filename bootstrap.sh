#!/usr/bin/env bash
# Public one-command installer/updater for Ubuntu/Debian.
set -Eeuo pipefail

APP_DIR="${APP_DIR:-/opt/aminui-sales-bot}"
REPO="https://github.com/amiinnoriizade-lang/aminui-sales-bot.git"
BRANCH="${BRANCH:-main}"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with root privileges: curl ... | sudo bash" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y git ca-certificates curl

mkdir -p "$(dirname "$APP_DIR")"

if [[ -d "$APP_DIR/.git" ]]; then
  origin="$(git -C "$APP_DIR" remote get-url origin 2>/dev/null || true)"
  case "$origin" in
    "$REPO"|"${REPO%.git}") ;;
    *) echo "Refusing to update $APP_DIR: unexpected Git origin '$origin'." >&2; exit 1 ;;
  esac

  # Installer is an updater too: discard local changes to tracked source files,
  # while preserving ignored runtime data (.env, database, venv, uploads).
  git -C "$APP_DIR" fetch --prune origin "$BRANCH"
  git -C "$APP_DIR" checkout -f -B "$BRANCH" "origin/$BRANCH"
  git -C "$APP_DIR" reset --hard "origin/$BRANCH"
else
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  git clone --depth 1 --branch "$BRANCH" "$REPO" "$tmp/repo"
  [[ -s "$tmp/repo/.env.example" ]] || {
    echo "GitHub source is missing .env.example; refusing incomplete installation." >&2
    exit 1
  }

  mkdir -p "$APP_DIR"
  # Preserve runtime files from an older non-Git installation.
  tar -C "$tmp/repo" \
    --exclude='./.git' --exclude='./.env' --exclude='./.env.*' \
    --exclude='./.venv' --exclude='./venv' --exclude='./data' \
    --exclude='./__pycache__' -cf - . | tar -C "$APP_DIR" -xf -
  cp -a "$tmp/repo/.git" "$APP_DIR/.git"
  cp "$tmp/repo/.env.example" "$APP_DIR/.env.example"
fi

# Always restore the tracked template from the fetched GitHub revision.
git -C "$APP_DIR" show "origin/$BRANCH:.env.example" > "$APP_DIR/.env.example"
[[ -s "$APP_DIR/.env.example" ]] || {
  echo "Could not restore .env.example from GitHub." >&2
  exit 1
}

chmod +x "$APP_DIR/install.sh" "$APP_DIR/install-web.sh"
# Interactive prompts must read from the user's terminal, not the curl pipe.
if [[ -r /dev/tty ]]; then
  APP_DIR="$APP_DIR" bash "$APP_DIR/install.sh" </dev/tty
else
  echo "This installer needs an interactive terminal. Run it from a terminal session." >&2
  exit 1
fi
