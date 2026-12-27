# shellcheck shell=bash
# Shared by the entrypoint and the scoreboard-* commands.

DATA=/data
RUN=/run/scoreboard
MYCNF=/etc/scoreboard/my.cnf
VERSION_FILE="${DATA}/version"
PENDING_FILE="${DATA}/upgrade-pending"
RESTORE_FILE="${DATA}/restore-request"
BACKUPS="${DATA}/backups"
KEEP_UPGRADE_BACKUPS="${KEEP_UPGRADE_BACKUPS:-10}"

log() { printf '[scoreboard] %s\n' "$*" >&2; }
die() { log "ERROR: $*"; exit 1; }

# version_field <file> <CTFD_VERSION|IMAGE_VERSION|MARIADB_VERSION>
version_field() { sed -n "s/^$2=//p" "$1"; }

mariadb_series() { mariadbd --version | sed -E 's/.*Ver ([0-9]+\.[0-9]+).*/\1/'; }

# older <a> <b>: true if version a is older than b
older() { [ "$1" != "$2" ] && printf '%s\n%s\n' "$1" "$2" | sort -CV; }

db() { mariadb --defaults-file="${MYCNF}" "$@"; }

load_secrets() {
  local name
  for name in db_password secret_key; do
    if [ ! -s "${DATA}/secrets/${name}" ]; then
      # The leading letter stops CTFd from parsing an all-digit value as a number
      printf 's%s' "$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')" > "${DATA}/secrets/${name}.new"
      mv "${DATA}/secrets/${name}.new" "${DATA}/secrets/${name}"
    fi
  done
  DB_PASSWORD="$(cat "${DATA}/secrets/db_password")"
  export SECRET_KEY="${SECRET_KEY:-$(cat "${DATA}/secrets/secret_key")}"
  export DATABASE_URL="mysql+pymysql://ctfd:${DB_PASSWORD}@127.0.0.1/ctfd"
  export REDIS_URL="redis://127.0.0.1:6379"
  export UPLOAD_FOLDER="${DATA}/uploads"
  export LOG_FOLDER="${DATA}/logs"
}

as_ctfd() {
  (cd /opt/CTFd && HOME=/home/ctfd exec setpriv --reuid=1001 --regid=1001 --clear-groups "$@")
}

# write_backup <file>: a compressed dump whose first line records its version
write_backup() {
  local file="$1" version_file="$2"
  mkdir -p "${BACKUPS}" || return 1
  if ! (
    set -o pipefail
    umask 077
    {
      printf -- '-- scoreboard %s\n' "$(tr '\n' ' ' < "${version_file}")"
      mariadb-dump --defaults-file="${MYCNF}" --single-transaction --routines --triggers --hex-blob ctfd
    } | gzip > "${file}.partial"
  ); then
    rm -f "${file}.partial"
    return 1
  fi
  mv "${file}.partial" "${file}"
}

backup_version() {
  # gzip is cut off after the first line, which pipefail would call an error
  { gzip -dc "$1" 2> /dev/null || true; } | head -n1 | sed -n 's/^-- scoreboard //p' | tr ' ' '\n' | sed '/^$/d'
}

# load_backup <file>: replaces the whole database
load_backup() {
  db -e 'DROP DATABASE IF EXISTS ctfd; CREATE DATABASE ctfd CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;' \
    && (set -o pipefail; gzip -dc "$1" | db ctfd)
}

require_running() {
  supervisorctl -c /etc/scoreboard/supervisord.conf pid > /dev/null 2>&1 \
    || die "the scoreboard isn't running in this container"
}

services() { supervisorctl -c /etc/scoreboard/supervisord.conf "$@"; }

wait_healthy() {
  local _
  for _ in $(seq 120); do
    scoreboard-healthcheck 2> /dev/null && return
    sleep 1
  done
  die "CTFd didn't come back; see the container's log"
}
