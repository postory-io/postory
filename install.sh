#!/bin/sh
# Postory in one command, on a server with Docker:
#   curl -fsSL https://raw.githubusercontent.com/postory-io/postory/main/install.sh | sh
#   curl -fsSL https://raw.githubusercontent.com/postory-io/postory/main/install.sh | sh -s -- https://postory.example.com
# It checks what Postory needs and installs none of it, puts the code in ./postory (a folder already there is left
# as it is), and runs ./setup.sh there with your arguments. Then: cd postory && docker compose up -d.
#   POSTORY_DIR   the folder (default: postory)
#   POSTORY_REF   a branch or release tag to check out (default: the repository's main branch)
#   POSTORY_REPO  where the code comes from (default: https://github.com/postory-io/postory.git)
set -eu

repo=${POSTORY_REPO:-https://github.com/postory-io/postory.git}
dir=${POSTORY_DIR:-postory}
ref=${POSTORY_REF:-}

say() { printf '%s\n' "$*"; }
fail() { printf 'install: %s\n' "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }
sudo="sudo "; [ "$(id -u)" != 0 ] || sudo=""

missing=""
for tool in git openssl bash; do has "$tool" || missing="$missing $tool"; done
if [ -n "$missing" ]; then
  say "install: Postory needs:$missing. On Debian or Ubuntu:" >&2
  say "  ${sudo}apt-get update && ${sudo}apt-get install -y$missing" >&2
  exit 1
fi

if ! has docker; then
  say "install: Docker is not installed. Install Docker Engine with its Compose plugin, then run this again:" >&2
  say "  curl -fsSL https://get.docker.com | ${sudo}sh       (Docker's own script; or https://docs.docker.com/engine/install/)" >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  say "install: Docker Compose v2 (docker compose) is missing. On Debian or Ubuntu with Docker's packages:" >&2
  say "  ${sudo}apt-get install -y docker-compose-plugin       (or https://docs.docker.com/compose/install/linux/)" >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  say "install: Docker is installed but does not answer this user. Start it (${sudo}systemctl start docker), or" >&2
  say "  run this as root, or add yourself to the docker group: ${sudo}usermod -aG docker \"\$USER\", then log in again" >&2
  exit 1
fi

if [ -e "$dir" ]; then
  [ -f "$dir/setup.sh" ] && [ -f "$dir/docker-compose.yml" ] ||
    fail "$dir exists and is not Postory: move it away, or choose another folder with POSTORY_DIR=…"
  say "install: $dir is already here; its code is left as it is (to update: docs/updating.md)"
else
  say "install: getting Postory into ./$dir"
  if [ -n "$ref" ]; then git clone --quiet --depth 1 --branch "$ref" "$repo" "$dir" || fail "could not get $ref from $repo"
  else git clone --quiet --depth 1 "$repo" "$dir" || fail "could not get the code from $repo"; fi
fi

cd "$dir"
# Piped into sh, this script's input is the download: setup.sh's questions read the terminal instead.
if (: </dev/tty) 2>/dev/null; then ./setup.sh "$@" </dev/tty
else ./setup.sh "$@" </dev/null; fi

say ""
say "Next:  cd $dir && docker compose up -d"
