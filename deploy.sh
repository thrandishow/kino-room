#!/usr/bin/env bash
# Linux + Docker Compose. Does not install packages or change the firewall.
set -euo pipefail
cd -- "$(dirname -- "$0")"
export LC_ALL=C
umask 077
config=.env.https
project=${COMPOSE_PROJECT_NAME:-kino-room-https}
base=(docker compose --project-name "$project" --env-file "$config" -f compose.https.yaml)
fail() { printf '%s\n' "$*" >&2; exit 1; }
usage() {
  printf '%s\n' 'Первый запуск: ./deploy.sh kino.example.com' \
    'Повторный запуск / обновление: ./deploy.sh' \
    'Команды: ./deploy.sh status | logs | stop | password'
}
valid_domain() {
  local re='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'
  [[ ${#1} -le 253 && $1 =~ $re ]] || [[ $1 == localhost && ${KINO_BIND:-} == 127.0.0.1 ]]
}
[[ $# -le 1 ]] || { usage; exit 2; }
action=up
domain=
case ${1:-} in
  --help|-h) usage; exit 0 ;;
  status|logs|stop|password) action=$1 ;;
  '') ;;
  *) domain=$1; valid_domain "$domain" || fail 'Укажите домен в нижнем регистре, без https://, порта и пути.' ;;
esac
# Never source the env file as code. Avoid ambient overrides of the site or hash.
unset KINO_DOMAIN KINO_PASSWORD_HASH
[[ ! -L $config ]] || fail 'Не используйте символическую ссылку вместо .env.https.'
if [[ -f $config ]]; then
  IFS= read -r first < "$config"
  saved=${first#KINO_DOMAIN=}
  valid_domain "$saved" || fail 'Проверьте домен в .env.https.'
  [[ -z $domain || $domain == "$saved" ]] || fail 'Уже настроен другой домен. Проверьте .env.https.'
  domain=$saved
elif [[ $action != up || -z $domain ]]; then
  usage; exit 2
fi
command -v docker >/dev/null || fail 'Установите Docker Engine и Docker Compose.'
docker compose version >/dev/null || fail 'Нужен Docker Compose с поддержкой up --wait.'
docker info >/dev/null || fail 'Проверьте доступ к Docker Engine.'
case $action in
  status) exec "${base[@]}" ps ;;
  logs) exec "${base[@]}" logs --tail 100 ;;
  stop) exec "${base[@]}" stop ;;
esac
if [[ ! -f $config || $action == password ]]; then
  printf 'Общий вход для зрителей: kino. Введите пароль (12–72 байта).\n' >&2
  IFS= read -r -s -p 'Пароль: ' secret || fail 'Не получен пароль.'
  printf '\n' >&2
  IFS= read -r -s -p 'Повторите пароль: ' repeat || fail 'Не получено подтверждение.'
  printf '\n' >&2
  [[ $secret == "$repeat" ]] || fail 'Пароли не совпадают.'
  [[ ${#secret} -ge 12 && ${#secret} -le 72 && $secret != *[[:cntrl:]]* && $secret == *[![:space:]]* ]] || fail 'Нужен непустой пароль длиной 12–72 байта без управляющих символов.'
  # The password travels via stdin only, never on a command line or in an image.
  hash=$(printf '%s' "$secret" | docker run --rm -i --network none caddy:2-alpine caddy hash-password --algorithm bcrypt --bcrypt-cost 12)
  unset secret repeat
  [[ $hash =~ ^\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$ ]] || fail 'Ошибка создания хеша.'
  tmp=$(mktemp .env.https.XXXXXXXX)
  printf "KINO_DOMAIN=%s\nKINO_PASSWORD_HASH='%s'\n" "$domain" "$hash" > "$tmp"
  chmod 600 "$tmp"
  mv -f -- "$tmp" "$config"
fi
"${base[@]}" config -q
"${base[@]}" up --build -d --wait --wait-timeout 120
printf 'Контейнеры запущены. Сайт: https://%s/  Вход: kino\n' "$domain"
printf 'Проверьте HTTPS в браузере: выпуск первого сертификата может занять время. Логи: ./deploy.sh logs\n'
