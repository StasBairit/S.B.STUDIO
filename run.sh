#!/usr/bin/env bash
# Запуск PDF-редактора. Первый запуск сам создаст окружение и поставит зависимости.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Первый запуск: ставлю зависимости…"
  python3 -m venv .venv
  .venv/bin/python -m pip install -q -r requirements.txt
fi
PORT="${PORT:-8765}"
URL="http://127.0.0.1:$PORT"
( sleep 1.5; xdg-open "$URL" >/dev/null 2>&1 || true ) &
exec .venv/bin/python -W ignore server.py
