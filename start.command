#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  PYTHON="${PYTHON:-}"
  if [ -z "$PYTHON" ]; then
    for p in python3.12 /opt/homebrew/bin/python3.12 python3.13 python3.14 python3.11 python3; do
      if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
        PYTHON="$p"
        break
      fi
    done
  fi
  if [ -z "$PYTHON" ]; then
    printf '%s\n' 'Нужен Python 3.11 или новее. Рекомендуется Python 3.12.' >&2
    exit 1
  fi
  "$PYTHON" -m venv .venv
fi
if ! .venv/bin/python -c 'import fastapi, uvicorn, websockets' 2>/dev/null; then
  .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
fi
port="${PORT:-8765}"
printf 'Киновечер · http://127.0.0.1:%s/ · Для остановки нажмите Ctrl+C\n' "$port"
exec .venv/bin/python -m uvicorn kino.main:app --workers 1 --host 127.0.0.1 --port "$port" --ws websockets-sansio --ws-max-size 16384 --no-access-log
