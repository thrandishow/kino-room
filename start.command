#!/bin/sh
set -eu
cd "$(dirname "$0")"
port=${PORT:-8765}
case "$port" in *[!0-9]*) printf '%s\n' 'PORT должен быть числом.' >&2; exit 1 ;; esac
if ! command -v go >/dev/null 2>&1; then
  printf '%s\n' 'Нужен Go 1.26 или новее. Для запуска без Go используйте Docker Compose.' >&2
  exit 1
fi
mkdir -p .kino-bin
go build -mod=readonly -trimpath -o .kino-bin/kino-room .
exec ./.kino-bin/kino-room -listen "127.0.0.1:$port"
