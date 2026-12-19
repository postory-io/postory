#!/usr/bin/env bash
# Backs up everything this server keeps: ./backup.sh [folder]   (default: backups/<UTC date and time>)
# The database, the people's files, the subscriptions' sign-ins, the proxy's certificates and .env. What writes them
# is paused meanwhile (a request waits, none fails), so the database and the files agree: no file it names is missing.
# Keep the folder somewhere else too: it holds .env, whose TOKEN_ENCRYPTION_KEY opens every connected account.
# ./restore.sh <folder> puts it back, here or on another server.
set -euo pipefail
cd "$(dirname "$0")"
umask 077

out=${1:-backups/$(date -u +%Y%m%d-%H%M%S)}
# A folder of its own: nothing of an older backup may mix into this one.
[ ! -e "$out" ] || [ -z "$(ls -A "$out")" ] || { echo "backup: $out is not empty; name a new folder" >&2; exit 1; }
mkdir -p "$out"
made=(postgres.dump env)
project=$(docker compose config 2>/dev/null | sed -n 's/^name: //p' | head -1)

volume() {  # the compose volume's own name, or nothing when it was never made
  docker volume ls -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.volume=$1"
}

# A stopped server is backed up too: its database alone starts for the dump.
[ -n "$(docker compose ps -q --status running postgres)" ] || docker compose up -d --wait postgres
# Everything that writes a row, a file or a sign-in waits until both are copied.
writers=$(docker compose ps --status running --services | grep -xE 'back|worker|agent-worker|beat|files|ai-bridge' || true)
resume() { [ -z "$writers" ] || docker compose unpause $writers > /dev/null; writers=""; }
trap resume EXIT
[ -z "$writers" ] || { echo "backup: pausing $(echo $writers)"; docker compose pause $writers > /dev/null; }

echo "backup: the database"
docker compose exec -T postgres pg_dump -U postory -d postory --format=custom > "$out/postgres.dump"

for name in files ai-auth caddy; do
  real=$(volume "$name")
  [ -n "$real" ] || { echo "backup: no $name volume here, skipped"; continue; }
  echo "backup: $name"
  docker run --rm -v "$real:/from:ro" alpine:3 tar -C /from -czf - . > "$out/$name.tar.gz"
  made+=("$name.tar.gz")
done
resume

cp .env "$out/env"
# Written last: restore.sh takes only a backup that finished, with every file as it was written.
sums=$(cd "$out" && if command -v sha256sum > /dev/null; then sha256sum -- "${made[@]}"; else shasum -a 256 -- "${made[@]}"; fi)
printf '%s\n' "$sums" > "$out/SHA256SUMS"
echo "backup: done → $out ($(du -sh "$out" | cut -f1))"
