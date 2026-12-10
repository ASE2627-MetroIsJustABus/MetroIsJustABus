#!/usr/bin/env bash
# NFR-027: restore one service or all of them from a folder written by backup-dev.sh.
#
#   bash scripts/infra/restore-dev.sh --stack metro --from /var/backups/metro/20261210T020000Z --only ticketing-db
#   bash scripts/infra/restore-dev.sh --project metro-local --from ./backups/20261210T020000Z
#   bash scripts/infra/restore-dev.sh --stack metro --from <folder> --dry-run      # checks only, changes nothing
#
# Before anything is changed, every selected file is checked against SHA256SUMS, every target container must be
# running, and every target database must be empty (no rows outside Django's bookkeeping tables). A non-empty
# database is refused (exit 3) unless --force is given; with --force its objects are dropped and replaced.
#   PostgreSQL   pg_restore --clean --if-exists --single-transaction inside the database container
#   payment-sim  the copy replaces the live file through the SQLite backup API (online, atomic)
#   rabbitmq     rabbitmqctl import_definitions (merges; idempotent). Messages are not part of a backup.
# Stop the service's application roles first (see docs/operations/backup-and-recovery.md) and start them after.
set -euo pipefail

# shellcheck source-path=SCRIPTDIR source=lib-backup.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib-backup.sh"

FROM=""
FORCE=0

usage() {
  sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while (($#)); do
  case "$1" in
    --stack) STACK="${2:?--stack needs a value}"; shift 2 ;;
    --project) PROJECT="${2:?--project needs a value}"; shift 2 ;;
    --from) FROM="${2:?--from needs a value}"; shift 2 ;;
    --only) set_only "${2:?--only needs a value}"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h | --help) usage 0 ;;
    *) printf 'unknown argument: %s\n' "$1" >&2; usage 2 ;;
  esac
done
require_target
[[ -n "$FROM" ]] || die "give --from <backup folder>"
[[ -f "$FROM/SHA256SUMS" && -f "$FROM/manifest.json" ]] || die "$FROM is not a backup folder (no SHA256SUMS/manifest.json)"

file_of() {
  case "$1" in
    *-db) printf '%s.dump' "$1" ;;
    payment-sim) printf 'payment-sim.sqlite3' ;;
    rabbitmq) printf 'rabbitmq-definitions.json' ;;
  esac
}

expected_sha() {
  local file="$1" sum name
  while read -r sum name; do
    [[ "${name#\*}" == "$file" ]] && { printf '%s' "$sum"; return 0; }
  done <"$FROM/SHA256SUMS"
  return 1
}

log "Restore into $(target_label) from $FROM$( ((DRY_RUN)) && printf ' (dry run: nothing is changed)')"

# 1. Pre-flight: nothing is changed unless every selected service passes.
plan=()
refused=0
while read -r service; do
  file="$(file_of "$service")"
  if [[ ! -f "$FROM/$file" ]]; then
    explicitly_selected "$service" && die "$service: $file is not in this backup"
    log "  $service: not in this backup, skipped"
    continue
  fi
  want="$(expected_sha "$file")" || die "$service: $file has no SHA256SUMS line"
  [[ "$(sha256_of "$FROM/$file")" == "$want" ]] || die "$service: checksum mismatch for $file; not restoring anything"
  container="$(container_of "$service")"
  [[ -n "$container" ]] || die "$service: no running container in $(target_label); start it (empty) first"
  rows=0
  case "$service" in
    *-db) rows="$(pg_user_rows "$container")" ;;
    payment-sim) rows="$(docker exec "$container" python -c "$SQLITE_ROWS_PY")" ;;
  esac
  if ((rows > 0 && !FORCE)); then
    log "  $service: REFUSED, the live database has $rows user rows (use --force to replace it)"
    refused=1
    continue
  fi
  log "  $service: $file checksum ok, container ${container:0:12}, live user rows $rows"
  plan+=("$service $container $file")
done < <(selected_services)

((refused)) && { log "Nothing restored."; exit 3; }
((${#plan[@]})) || die "nothing to restore"
if ((DRY_RUN)); then
  log "Dry run: would restore ${#plan[@]} service(s)."
  exit 0
fi

# 2. Restore.
for item in "${plan[@]}"; do
  read -r service container file <<<"$item"
  started="$(date -u +%s)"
  case "$service" in
    *-db)
      # shellcheck disable=SC2016 # $PGDATABASE is expanded inside the container
      PG_EXEC_FLAGS=-i pg_in "$container" \
        'pg_restore --clean --if-exists --no-owner --no-privileges --exit-on-error --single-transaction -d "$PGDATABASE"' \
        <"$FROM/$file"
      rows="$(pg_user_rows "$container")"
      ;;
    payment-sim)
      tmp=/tmp/nfr027-restore.sqlite3
      docker exec -i "$container" sh -c "cat > $tmp" <"$FROM/$file"
      docker exec "$container" python -c "
import os, sqlite3
src = sqlite3.connect('$tmp')
dst = sqlite3.connect(os.environ['SIM_DB_PATH'])
src.backup(dst)
dst.close()
src.close()
os.remove('$tmp')
"
      rows="$(docker exec "$container" python -c "$SQLITE_ROWS_PY")"
      ;;
    rabbitmq)
      tmp=/tmp/nfr027-definitions.json
      docker exec -i -u rabbitmq "$container" sh -c "cat > $tmp" <"$FROM/$file"
      docker exec -u rabbitmq "$container" rabbitmqctl -q import_definitions "$tmp" >/dev/null
      docker exec -u rabbitmq "$container" rm -f "$tmp"
      rows="n/a"
      ;;
  esac
  log "  $service: restored in $(($(date -u +%s) - started)) s, user rows now $rows"
done
log "Done. Start the application roles again and run the verification steps."
