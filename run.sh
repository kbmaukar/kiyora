#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
exec .venv/bin/uvicorn app.main:app \
  --host "${KIYORA_HOST:-127.0.0.1}" \
  --port "${KIYORA_PORT:-7860}" \
  "$@"
