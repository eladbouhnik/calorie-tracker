#!/usr/bin/env bash
# Deploy on the server:  bash ~/calorie-tracker/scripts/deploy.sh [branch]
# Pulls the branch, installs deps, runs tests + preflight, restarts the bot and
# checks the logs. Stops (bot untouched) if any step before the restart fails.
set -euo pipefail

BRANCH="${1:-main}"
APP_DIR="${APP_DIR:-$HOME/calorie-tracker}"
VENV="${VENV:-$HOME/venv}"
SERVICE="${SERVICE:-bot}"

cd "$APP_DIR"
echo "==> Deploying '$BRANCH' in $APP_DIR"
PREVIOUS="$(git rev-parse --short HEAD)"
git fetch --quiet origin "$BRANCH"
git checkout --quiet "$BRANCH"
git pull --quiet --ff-only origin "$BRANCH"
echo "    $PREVIOUS -> $(git rev-parse --short HEAD)"

echo "==> Installing dependencies"
"$VENV/bin/pip" install --quiet -r requirements.txt
if ! ldconfig -p 2>/dev/null | grep -q libzbar; then
  echo "    (optional) barcode decoding library missing; installing libzbar0"
  sudo apt-get install -y -qq libzbar0 >/dev/null 2>&1 || echo "    libzbar0 not installed — barcodes will be read by the AI only"
fi

echo "==> Tests"
"$VENV/bin/python" -m pytest -q

echo "==> Preflight (env, Supabase, migration, OpenAI models, USDA)"
"$VENV/bin/python" -m calorie_tracker_bot.preflight

echo "==> Restarting $SERVICE"
SINCE="$(date '+%Y-%m-%d %H:%M:%S')"
sudo systemctl restart "$SERVICE"

echo "==> Waiting for the bot to come up"
for _ in $(seq 1 30); do
  if sudo journalctl -u "$SERVICE" --since "$SINCE" --no-pager | grep -q "Bot started"; then
    sleep 3
    if ! systemctl is-active --quiet "$SERVICE"; then break; fi
    sudo journalctl -u "$SERVICE" --since "$SINCE" --no-pager -n 25
    echo "==> OK: $SERVICE is running. To roll back: git checkout $PREVIOUS && sudo systemctl restart $SERVICE"
    exit 0
  fi
  sleep 2
done

sudo journalctl -u "$SERVICE" --since "$SINCE" --no-pager -n 60
echo "==> FAILED: bot did not report startup. Roll back with: git checkout $PREVIOUS && sudo systemctl restart $SERVICE"
exit 1
