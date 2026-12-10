# shellcheck shell=bash
# Shared helpers for backup-dev.sh and restore-dev.sh (NFR-027). Sourced, not executed.
#
# Containers are found by label, so the same scripts work on
#   - the Swarm dev stack (deploy/stack/dev.yml): --stack <name>, label com.docker.swarm.service.name=<name>_<service>
#   - a local Docker Compose project:             --project <name>, labels com.docker.compose.project/service
# Credentials never leave the database container: every PostgreSQL command runs inside it and reads the password
# from the file named by the container's own POSTGRES_PASSWORD_FILE. No secret value is printed or written.

# Git Bash on Windows rewrites arguments that look like POSIX paths (/tmp/x) before docker.exe sees them.
export MSYS_NO_PATHCONV=1

# Stateful services, in backup and restore order. The names are the same in dev.yml and both local compose files.
PG_SERVICES=(core-db ticketing-db notification-db occupancy-db)
ALL_SERVICES=("${PG_SERVICES[@]}" payment-sim rabbitmq)

# Set by the sourcing script (argument parsing) and read here and there.
# shellcheck disable=SC2034
STACK="" PROJECT="" DRY_RUN=0 ONLY=()

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

log() {
  printf '%s\n' "$*" >&2
}

# Parse "--only a,b" into ONLY and check every name.
set_only() {
  local item known
  IFS=',' read -r -a ONLY <<<"$1"
  for item in "${ONLY[@]}"; do
    known=0
    for s in "${ALL_SERVICES[@]}"; do [[ "$s" == "$item" ]] && known=1; done
    ((known)) || die "unknown service '$item' (one of: ${ALL_SERVICES[*]})"
  done
}

# Selected services: --only, or all of them.
selected_services() {
  if ((${#ONLY[@]})); then printf '%s\n' "${ONLY[@]}"; else printf '%s\n' "${ALL_SERVICES[@]}"; fi
}

# Was this service named explicitly with --only? (then a missing container is an error, not a skip)
explicitly_selected() {
  local s
  for s in "${ONLY[@]}"; do [[ "$s" == "$1" ]] && return 0; done
  return 1
}

require_target() {
  [[ -n "$STACK" || -n "$PROJECT" ]] || die "give --stack <swarm stack> or --project <compose project>"
  [[ -z "$STACK" || -z "$PROJECT" ]] || die "give only one of --stack and --project"
  command -v docker >/dev/null || die "docker is not on PATH"
}

target_label() {
  if [[ -n "$STACK" ]]; then printf 'swarm stack %s' "$STACK"; else printf 'compose project %s' "$PROJECT"; fi
}

# Print the id of the running container of a service, or nothing.
container_of() {
  local service="$1"
  local -a filters
  if [[ -n "$STACK" ]]; then
    filters=(--filter "label=com.docker.swarm.service.name=${STACK}_${service}")
  else
    filters=(--filter "label=com.docker.compose.project=${PROJECT}" --filter "label=com.docker.compose.service=${service}")
  fi
  docker ps -q --filter status=running "${filters[@]}" | head -n 1
}

# Run a shell command inside a PostgreSQL container with PGPASSWORD, PGUSER and PGDATABASE taken from the
# container's own environment and secret file. $1 container, $2 command; extra docker exec flags via PG_EXEC_FLAGS.
pg_in() {
  local container="$1" script="$2"
  # shellcheck disable=SC2016 # expanded inside the container, on purpose
  local -a flags=()
  [[ -z "${PG_EXEC_FLAGS:-}" ]] || flags=("$PG_EXEC_FLAGS")
  docker exec "${flags[@]}" "$container" sh -c '
    set -eu
    PGUSER="${POSTGRES_USER:-postgres}"; PGDATABASE="${POSTGRES_DB:-$PGUSER}"
    if [ -n "${POSTGRES_PASSWORD_FILE:-}" ]; then PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"; export PGPASSWORD; fi
    export PGUSER PGDATABASE
    '"$script"
}

# Number of rows in user tables (Django bookkeeping tables excluded). 0 means an empty or freshly migrated database.
pg_user_rows() {
  PG_EXEC_FLAGS=-i pg_in "$1" 'psql -X -At -v ON_ERROR_STOP=1 -f -' <<'SQL'
SELECT COALESCE(SUM((xpath('/row/c/text()', query_to_xml(
         format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text::bigint), 0)
FROM information_schema.tables
WHERE table_type = 'BASE TABLE'
  AND table_schema NOT IN ('pg_catalog', 'information_schema')
  AND table_name NOT IN ('django_migrations', 'django_content_type', 'auth_permission');
SQL
}

# Python run inside the payment-sim container against the database file named by its SIM_DB_PATH.
# shellcheck disable=SC2034 # used by the sourcing scripts
SQLITE_ROWS_PY='
import os, sqlite3
db = sqlite3.connect(os.environ["SIM_DB_PATH"])
skip = {"django_migrations", "django_content_type", "auth_permission", "sqlite_sequence"}
names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type=\"table\"")]
print(sum(db.execute(f"SELECT count(*) FROM \"{n}\"").fetchone()[0] for n in names if n not in skip))
'

sha256_of() {
  sha256sum "$1" | cut -d' ' -f1
}

size_of() {
  wc -c <"$1" | tr -d ' '
}

# Minimal JSON string escaping for values the scripts write (versions, names, paths).
json_str() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/ }"
  s="${s//$'\r'/}"
  printf '"%s"' "$s"
}
