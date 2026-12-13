#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${PORT:-8190}"
if [ -f "$APP_DIR/.env" ]; then
  ENV_PORT=$(grep -E '^PORT=' "$APP_DIR/.env" | tail -n 1 | cut -d= -f2 || true)
  [ -n "$ENV_PORT" ] && PORT="$ENV_PORT"
fi

cd "$APP_DIR/frontend"
npm run build
chmod 0755 "$APP_DIR" "$APP_DIR/frontend" && chmod -R a+rX "$APP_DIR/frontend/dist"

sudo systemctl restart agybot-backend.service
sleep 2
curl -fsS "http://127.0.0.1:${PORT}/health"
echo ""
echo "AGYBot restarted cleanly."
