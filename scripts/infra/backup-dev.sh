#!/usr/bin/env bash
# NFR-027: back up the persistent data of the dev stack (or a local compose project) into a timestamped folder.
#
#   bash scripts/infra/backup-dev.sh --stack metro --out /var/backups/metro
#   bash scripts/infra/backup-dev.sh --project metro-local --out ./backups --only ticketing-db,payment-sim
#   bash scripts/infra/backup-dev.sh --stack metro --out /var/backups/metro --dry-run
#
# What it writes into <out>/<UTC timestamp>/ (mode 700, files 600):
#   <db>.dump                   pg_dump -Fc of core-db, ticketing-db, notification-db, occupancy-db (run in the
#                               database container; password from its own POSTGRES_PASSWORD_FILE, never printed)
#   payment-sim.sqlite3         consistent online copy (SQLite backup API) of the file named by SIM_DB_PATH
#   rabbitmq-definitions.json   rabbitmqctl export_definitions (vhosts, users with password hashes, permissions,
#                               exchanges, queues, bindings, policies). Messages are NOT included.
#   SHA256SUMS, manifest.json   checksums, sizes, row counts and tool versions
# A service with no running container is recorded as "absent" and skipped, unless it was named with --only.
# Restore with scripts/infra/restore-dev.sh. Procedure: docs/operations/backup-and-recovery.md.
set -euo pipefail

# shellcheck source-path=SCRIPTDIR source=lib-backup.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib-backup.sh"

OUT="${METRO_BACKUP_DIR:-}"

usage() {
  sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while (($#)); do
  case "$1" in
    --stack) STACK="${2:?--stack needs a value}"; shift 2 ;;
    --project) PROJECT="${2:?--project needs a value}"; shift 2 ;;
    --out) OUT="${2:?--out needs a value}"; shift 2 ;;
    --only) set_only "${2:?--only needs a value}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h | --help) usage 0 ;;
    *) printf 'unknown argument: %s\n' "$1" >&2; usage 2 ;;
  esac
done
require_target
[[ -n "$OUT" ]] || die "give --out <folder> (or METRO_BACKUP_DIR)"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dest="$OUT/$stamp"
n=1
while [[ -e "$dest" ]]; do n=$((n + 1)); dest="$OUT/$stamp-$n"; done

log "Backup of $(target_label) into $dest$( ((DRY_RUN)) && printf ' (dry run: nothing is written)')"

if ((!DRY_RUN)); then
  umask 077
  mkdir -p "$dest"
  chmod 700 "$dest"
fi

entries=()
started_epoch="$(date -u +%s)"

record() { # service status [file rows versions-json]
  local service="$1" status="$2" file="${3:-}" rows="${4:-null}" versions="${5:-}"
  [[ -n "$versions" ]] || versions='{}'
  local entry
  entry="{\"service\": $(json_str "$service"), \"status\": $(json_str "$status")"
  if [[ -n "$file" ]]; then
    entry+=", \"file\": $(json_str "$file"), \"bytes\": $(size_of "$dest/$file"), \"sha256\": $(json_str "$(sha256_of "$dest/$file")")"
    entry+=", \"user_rows\": $rows, \"versions\": $versions"
    (cd "$dest" && sha256sum "$file") >>"$dest/SHA256SUMS"
  fi
  entries+=("$entry}")
}

backup_postgres() {
  local service="$1" container="$2" file="$1.dump" rows server client
  if ((DRY_RUN)); then
    log "  $service: would run pg_dump -Fc inside container ${container:0:12} -> $file"
    return
  fi
  rows="$(pg_user_rows "$container")"
  server="$(pg_in "$container" 'psql -X -At -c "SHOW server_version"')"
  client="$(pg_in "$container" 'pg_dump --version')"
  pg_in "$container" 'pg_dump -Fc --no-owner --no-privileges' >"$dest/$file.part"
  mv "$dest/$file.part" "$dest/$file"
  record "$service" ok "$file" "$rows" "{\"server\": $(json_str "$server"), \"pg_dump\": $(json_str "$client")}"
  log "  $service: $file ($(size_of "$dest/$file") bytes, $rows user rows)"
}

backup_payment_sim() {
  local container="$1" file="payment-sim.sqlite3" tmp="/tmp/nfr027-backup.sqlite3" rows version
  if ((DRY_RUN)); then
    log "  payment-sim: would copy \$SIM_DB_PATH with the SQLite backup API inside ${container:0:12} -> $file"
    return
  fi
  rows="$(docker exec "$container" python -c "$SQLITE_ROWS_PY")"
  version="$(docker exec "$container" python -c 'import sqlite3; print(sqlite3.sqlite_version)')"
  docker exec "$container" python -c "
import os, sqlite3
src = sqlite3.connect(os.environ['SIM_DB_PATH'])
dst = sqlite3.connect('$tmp')
src.backup(dst)
dst.close()
src.close()
"
  docker exec "$container" cat "$tmp" >"$dest/$file.part"
  docker exec "$container" rm -f "$tmp"
  mv "$dest/$file.part" "$dest/$file"
  record payment-sim ok "$file" "$rows" "{\"sqlite\": $(json_str "$version")}"
  log "  payment-sim: $file ($(size_of "$dest/$file") bytes, $rows user rows)"
}

backup_rabbitmq() {
  local container="$1" file="rabbitmq-definitions.json" tmp="/tmp/nfr027-definitions.json" version
  if ((DRY_RUN)); then
    log "  rabbitmq: would run rabbitmqctl export_definitions inside ${container:0:12} -> $file"
    return
  fi
  version="$(docker exec -u rabbitmq "$container" rabbitmqctl -q version)"
  docker exec -u rabbitmq "$container" rabbitmqctl -q export_definitions "$tmp" >/dev/null
  docker exec -u rabbitmq "$container" cat "$tmp" >"$dest/$file.part"
  docker exec -u rabbitmq "$container" rm -f "$tmp"
  mv "$dest/$file.part" "$dest/$file"
  record rabbitmq ok "$file" null "{\"rabbitmq\": $(json_str "$version")}"
  log "  rabbitmq: $file ($(size_of "$dest/$file") bytes)"
}

while read -r service; do
  container="$(container_of "$service")"
  if [[ -z "$container" ]]; then
    explicitly_selected "$service" && die "$service: no running container in $(target_label)"
    log "  $service: no running container, skipped"
    ((DRY_RUN)) || record "$service" absent
    continue
  fi
  case "$service" in
    *-db) backup_postgres "$service" "$container" ;;
    payment-sim) backup_payment_sim "$container" ;;
    rabbitmq) backup_rabbitmq "$container" ;;
  esac
done < <(selected_services)

((DRY_RUN)) && exit 0

finished_epoch="$(date -u +%s)"
{
  printf '{\n'
  printf '  "requirement": "NFR-027",\n'
  printf '  "created_at": %s,\n' "$(json_str "$(date -u -d "@$started_epoch" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u +%Y-%m-%dT%H:%M:%SZ)")"
  printf '  "duration_seconds": %s,\n' "$((finished_epoch - started_epoch))"
  printf '  "target": %s,\n' "$(json_str "$(target_label)")"
  printf '  "docker_server": %s,\n' "$(json_str "$(docker version --format '{{.Server.Version}}' 2>/dev/null || echo unknown)")"
  printf '  "entries": [\n'
  for i in "${!entries[@]}"; do
    printf '    %s%s\n' "${entries[$i]}" "$( ((i + 1 < ${#entries[@]})) && printf ',')"
  done
  printf '  ]\n}\n'
} >"$dest/manifest.json"
touch "$dest/SHA256SUMS"

log "Done: $dest"
printf '%s\n' "$dest"
