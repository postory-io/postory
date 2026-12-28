#!/usr/bin/env bash
# Puts a backup back: ./restore.sh <folder made by ./backup.sh>
# It REPLACES this server's database and files with the backup's. On a new server: copy the folder over, then run
# this in the checkout (no ./setup.sh first: the backup's .env is the one its data needs).
set -euo pipefail
cd "$(dirname "$0")"
umask 077

from=${1:?usage: ./restore.sh <backup folder>}
# Nothing here is touched until the whole backup is proved whole.
[ -f "$from/SHA256SUMS" ] || { echo "restore: $from has no SHA256SUMS: the backup did not finish" >&2; exit 1; }
listed=$(awk '{print $2}' "$from/SHA256SUMS")
for name in postgres.dump env; do
  grep -qx "$name" <<< "$listed" || { echo "restore: $from lacks $name" >&2; exit 1; }
done
for file in "$from"/*; do
  case "$(basename "$file")" in SHA256SUMS) ;; *) grep -qx "$(basename "$file")" <<< "$listed" ||
    { echo "restore: $file is not of this backup; move it out" >&2; exit 1; } ;; esac
done
# No --quiet: the sha256sum of BusyBox (Alpine, some NAS boxes) has none and would refuse a whole backup.
(cd "$from" && if command -v sha256sum > /dev/null; then sha256sum -c SHA256SUMS; else shasum -a 256 -c SHA256SUMS; fi |
  { grep -v ': OK$' >&2 || true; }) || { echo "restore: a file of $from is not as the backup wrote it" >&2; exit 1; }
for archive in "$from"/*.tar.gz; do
  [ ! -e "$archive" ] || tar -tzf "$archive" > /dev/null || { echo "restore: $archive is damaged" >&2; exit 1; }
done
# Read by the same PostgreSQL the server runs, in a container of its own: the server is not stopped yet.
image=$(awk '/^  postgres:/ { here = 1 } here && /image:/ { print $2; exit }' docker-compose.yml)
docker run --rm -i --entrypoint pg_restore "$image" --list < "$from/postgres.dump" > /dev/null ||
  { echo "restore: $from/postgres.dump cannot be read; nothing was changed" >&2; exit 1; }

if [ -f .env ] && ! cmp -s <(sed -n 's/^TOKEN_ENCRYPTION_KEY=//p' .env) <(sed -n 's/^TOKEN_ENCRYPTION_KEY=//p' "$from/env"); then
  echo "restore: .env here has another TOKEN_ENCRYPTION_KEY than the backup's, so its connected accounts would not" \
    "open. Move .env aside (the backup's is used) or copy the backup's key into it, then run this again." >&2
  exit 1
fi

if [ "${YES:-}" != yes ]; then
  read -r -p "This replaces the database and files of this server with $from. Type yes (or run with YES=yes): " answer
  [ "$answer" = yes ] || { echo "restore: not confirmed with yes; nothing was changed" >&2; exit 1; }
fi
[ -f .env ] || cp "$from/env" .env

project=$(docker compose config 2>/dev/null | sed -n 's/^name: //p' | head -1)

echo "restore: stopping the app"
docker compose stop
docker compose up -d --wait postgres redis
# A database made under another .env keeps that one's password, which the app would be refused with: it takes this .env's.
docker compose exec -T postgres psql -q -U postory -d postgres -v ON_ERROR_STOP=1 <<'SQL'
\getenv pw POSTGRES_PASSWORD
ALTER ROLE postory PASSWORD :'pw';
SQL

echo "restore: the database"
docker compose exec -T postgres dropdb -U postory --if-exists --force postory
docker compose exec -T postgres createdb -U postory -O postory postory
# Its rights are given again by db-role when the app starts.
docker compose exec -T postgres pg_restore -U postory -d postory --no-owner --no-privileges --exit-on-error \
  < "$from/postgres.dump"

for name in files ai-auth caddy; do
  [ -f "$from/$name.tar.gz" ] || continue
  echo "restore: $name"
  real=$(docker volume ls -q --filter "label=com.docker.compose.project=$project" \
    --filter "label=com.docker.compose.volume=$name")
  [ -n "$real" ] || real=$(docker volume create --label "com.docker.compose.project=$project" \
    --label "com.docker.compose.volume=$name" "${project}_$name")
  docker run --rm -i -v "$real:/to" alpine:3 sh -ec 'find /to -mindepth 1 -delete; tar -C /to -xzf -' \
    < "$from/$name.tar.gz"
done

# The queues and passes of the replaced server: none of their jobs or keys belongs to the restored data.
echo "restore: the queues"
docker compose exec -T redis valkey-cli FLUSHALL > /dev/null

echo "restore: starting"
docker compose up -d
echo "restore: done"
