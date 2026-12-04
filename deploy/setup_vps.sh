#!/usr/bin/env bash
# One-command setup for the always-on runner on a fresh Ubuntu server.
# Run on the server as root:
#   curl -fsSL https://raw.githubusercontent.com/shak977/trading-bot/main/deploy/setup_vps.sh | bash
# Safe to run again — it updates instead of reinstalling.
set -euo pipefail

APP_USER=trader
APP_DIR=/home/$APP_USER/trading-bot
REPO=https://github.com/shak977/trading-bot.git

echo "==> Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y -q
apt-get install -y -q python3 python3-venv python3-pip git ufw

echo "==> Firewall: allow SSH only"
ufw allow OpenSSH >/dev/null || true
ufw --force enable >/dev/null || true

echo "==> App user"
id "$APP_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$APP_USER"

echo "==> Code"
if [ -d "$APP_DIR/.git" ]; then
  sudo -u "$APP_USER" git -C "$APP_DIR" pull --ff-only -q
else
  sudo -u "$APP_USER" git clone -q "$REPO" "$APP_DIR"
fi

echo "==> Python environment"
sudo -u "$APP_USER" python3 -m venv "$APP_DIR/.venv"
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q --upgrade pip
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

echo "==> Settings file"
if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/deploy/env.example" "$APP_DIR/.env"
  chown "$APP_USER:$APP_USER" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
  NEED_KEYS=1
fi

echo "==> Background service"
cp "$APP_DIR/deploy/trading-runner.service" /etc/systemd/system/trading-runner.service
systemctl daemon-reload
systemctl enable trading-runner >/dev/null

if [ "${NEED_KEYS:-0}" = "1" ] || grep -q "PASTE_" "$APP_DIR/.env"; then
  echo
  echo "============================================================"
  echo " Almost done. Add your keys:"
  echo "   nano $APP_DIR/.env"
  echo " Replace each PASTE_... value, save (Ctrl+O, Enter, Ctrl+X), then:"
  echo "   systemctl restart trading-runner"
  echo "============================================================"
else
  systemctl restart trading-runner
  echo "Runner restarted. Check it with:  journalctl -u trading-runner -f"
fi
