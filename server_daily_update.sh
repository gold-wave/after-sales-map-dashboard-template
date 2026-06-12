#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

mkdir -p logs data db downloads

if [[ -f "$PROJECT_DIR/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$PROJECT_DIR/.env"
  set +a
fi

export ACTIVE_SHOPS_FILE="${ACTIVE_SHOPS_FILE:-$PROJECT_DIR/data/active_shops.xlsx}"
export TZ="${TIMEZONE:-Asia/Jakarta}"

if [[ -x "$PROJECT_DIR/.venv/bin/python" ]]; then
  PYTHON="$PROJECT_DIR/.venv/bin/python"
else
  PYTHON="python3"
fi

exec flock -n "$PROJECT_DIR/.daily-update.lock" \
  "$PYTHON" "$PROJECT_DIR/download_update_database.py" \
    --days "${ASC_DOWNLOAD_DAYS:-3}" \
    --status "${ASC_DOWNLOAD_STATUS:-all}" \
    --skip-shortage-note
