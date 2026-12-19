#!/usr/bin/env bash
# Makes .env ready: ./setup.sh [https://postory.example.com]
# Every secret is written once and kept; only what follows from FRONTEND_URL is written anew.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
first=no
[ -f .env ] || { cp .env.example .env; first=yes; }

value() { sed -n "s/^$1=//p" .env | tail -1; }
put() {  # NAME value: in place of its line, else at the end
  NAME="$1" VALUE="$2" awk 'BEGIN { n = ENVIRON["NAME"] "="; v = ENVIRON["VALUE"] }
    index($0, n) == 1 { if (!done) print n v; done = 1; next } { print } END { if (!done) print n v }' .env > .env.new
  mv .env.new .env
}
secret() { [ -n "$(value "$1")" ] || put "$1" "$2"; }

[ $# -eq 0 ] || put FRONTEND_URL "${1%/}"
url=$(value FRONTEND_URL)
case "$url" in
  http://* | https://*) ;;
  *) echo "setup: FRONTEND_URL must start with http:// or https:// (it is \"$url\")" >&2; exit 1 ;;
esac
address=${url#*://}
case "$address" in "" | */*) echo "setup: FRONTEND_URL takes no path: https://postory.example.com" >&2; exit 1 ;; esac
host=${address%%:*}
port=${address##*:}
[ "$port" != "$address" ] || port=""

secret POSTGRES_PASSWORD "$(openssl rand -hex 24)"
secret POSTGRES_APP_PASSWORD "$(openssl rand -hex 24)"
secret R2_SECRET_ACCESS_KEY "$(openssl rand -hex 24)"
secret JWT_SECRET_KEY "$(openssl rand -hex 32)"
secret TOKEN_ENCRYPTION_KEY "$(openssl rand -base64 32 | tr '+/' '-_')"
secret TOOL_BROKER_SECRET "$(openssl rand -hex 32)"
secret LOCAL_AI_BRIDGE_SECRET "$(openssl rand -hex 32)"
secret POSTORY_TELEGRAM_WEBHOOK_SECRET "$(openssl rand -hex 24)"
secret POSTORY_TELEGRAM_WEBHOOK_PATH "$(openssl rand -hex 16)"
secret OWNER_CODE "$(openssl rand -hex 8)"

# Postory Cloud links the owner by this key (README): asked on the first install alone, so a rerun or an upgrade
# never touches a link made by hand. POSTORY_CLOUD_KEY in the environment answers it without asking.
if [ "$first" = yes ]; then
  key=${POSTORY_CLOUD_KEY:-}
  if [ -z "$key" ] && (exec </dev/tty) 2>/dev/null; then
    printf 'Postory Cloud key (Enter to skip): ' >/dev/tty
    IFS= read -rs key </dev/tty || key=""
    echo >/dev/tty
  fi
  key=$(printf '%s' "$key" | tr -d '[:space:]')
  if [ -n "$key" ]; then
    NAME=POSTORY_CLOUD_KEY VALUE="$key" awk 'BEGIN { v = ENVIRON["NAME"] "=" ENVIRON["VALUE"] }
      /^#? ?POSTORY_CLOUD_KEY=/ { if (!done) print v; done = 1; next } { print } END { if (!done) print v }' .env > .env.new
    mv .env.new .env
  fi
fi

put SITE_HOST "$host"
put FRONT_PORT 3000
if [ "$(value BEHIND_PROXY)" = true ]; then
  put SITE_ADDRESS :80
  put SITE_HOST proxy  # https ends outside, so the site's name leads there from inside too
  # Where your proxy sends the traffic. The visitor's own address then comes from the proxy's X-Forwarded-For,
  # believed from the compose network alone unless TRUSTED_PROXIES names others (docker-compose.yml: proxy).
  listen=$(value PROXY_LISTEN)
  put HTTP_LISTEN "${listen:-127.0.0.1:8080}"
  put HTTPS_LISTEN 127.0.0.1:0
elif [ "${url%%:*}" = https ]; then
  [ -z "$port" ] || { echo "setup: an https address takes no port; behind your own proxy set BEHIND_PROXY=true" >&2; exit 1; }
  case "$host" in localhost | 127.*)
    echo "setup: https needs a public name; on this computer alone use http://localhost:<port>" >&2; exit 1 ;;
  esac
  put SITE_ADDRESS "$host"
  put HTTP_LISTEN 80
  put HTTPS_LISTEN 443
else
  put SITE_ADDRESS :80
  put HTTPS_LISTEN 127.0.0.1:0
  case "$host" in localhost | 127.*) loopback=yes ;; *) loopback=no ;; esac
  if [ "$loopback" = yes ]; then
    # This computer alone: the port answers on its own loopback address, never on the network.
    put SITE_HOST proxy
    put HTTP_LISTEN "$( [ "$host" = localhost ] && echo 127.0.0.1 || echo "$host" ):${port:-80}"
    # The page server reads this computer's pictures by their public address, so it answers on the same port.
    put FRONT_PORT "${port:-80}"
  else
    put HTTP_LISTEN "${port:-80}"
  fi
fi

# Letters go out through the mail server named here and no other.
if [ -n "$(value MAIL_FROM)$(value MAIL_USERNAME)" ] && [ -z "$(value MAIL_SERVER)" ]; then
  echo "setup: MAIL_FROM or MAIL_USERNAME is set but MAIL_SERVER is not: name your mail server, or empty both" >&2
  exit 1
fi

case "$url" in
  http://localhost* | http://127.*) ;;
  http://*) echo "setup: warning: $url is plain http, so passwords and sign-in tokens cross the network unencrypted" \
    "and most networks refuse to connect. Use https://, or BEHIND_PROXY=true behind your own https proxy." >&2 ;;
esac

echo "Once a week this server sends Postory an anonymous install count: a random id, its version and a rough number" \
  "of users, no address or email. POSTORY_TELEMETRY=off in .env turns it off."
echo "Ready. Start it:   docker compose up -d"
echo "On a new server, then open $url/register and make the owner's account with this code: $(value OWNER_CODE)"
