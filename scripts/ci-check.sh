#!/usr/bin/env bash
# Run the gates of .github/workflows/ci.yml locally, before a commit or push.
#
#   bash scripts/ci-check.sh            # gates for what changed against origin/main (committed + uncommitted)
#   bash scripts/ci-check.sh --all      # every component
#   bash scripts/ci-check.sh --base <ref>
#   bash scripts/ci-check.sh --allow-skip   # exit 0 even if a scanner is missing (result is then partial)
#
# Gates: ruff, the NFR-084 gate self-test, contracts, deployed-contract unit guards, containerisation guards,
# pipeline guards (NFR-091, NFR-093), architecture guards (NFR-004, NFR-020, NFR-032, NFR-090), commit trailers, gitleaks,
# security (bandit + Trivy), makemigrations --check (ticketing, occupancy) and the pytest command of each changed
# component. A gate whose tool is missing is SKIPPED, and a run with a skipped gate fails unless --allow-skip is
# given: it is not a full CI result.
# Every component runs in its own process with a clean environment (only OS variables plus that CI job's env block),
# so nothing leaks between components. ticketing-service runs on a throw-away postgres:17 container and
# occupancy-service runs on throw-away postgres:17 and rabbitmq:4.3-management containers (the dev images, NFR-081),
# like CI. Secrets are dummy values, generated per run in a temp folder and deleted at the end. Keep commands in sync
# with ci.yml.
set -uo pipefail

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
BASE="origin/main"
ALL=0
ALLOW_SKIP=0
while [ $# -gt 0 ]; do
  case "$1" in
    --all) ALL=1 ;;
    --allow-skip) ALLOW_SKIP=1 ;;
    --base) BASE="$2"; shift ;;
    -h|--help) sed -n '2,/^set /{/^set /d;p;}' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

RESULTS=()
FAILED=0
SKIPPED=()
WORK="$(mktemp -d)"
PG_CONTAINER=""
RMQ_CONTAINER=""
PAYSIM_PID=""
# Projects without a committed uv.lock get one from `uv run` (as in CI); remove those afterwards.
NEW_LOCKS=()
for d in packages/metro_common simulators/disruption-sim simulators/payment-sim apps/core-backend \
  apps/notification-service apps/occupancy-service apps/ticketing-service; do
  [ -f "$d/uv.lock" ] || NEW_LOCKS+=("$d/uv.lock")
done
cleanup() {
  [ -n "$PG_CONTAINER" ] && docker rm -f "$PG_CONTAINER" >/dev/null 2>&1
  [ -n "$RMQ_CONTAINER" ] && docker rm -f "$RMQ_CONTAINER" >/dev/null 2>&1
  stop_payment_sim
  [ "${#NEW_LOCKS[@]}" -gt 0 ] && rm -f "${NEW_LOCKS[@]}"
  rm -rf "$WORK"
}
trap cleanup EXIT

# Paths handed to Windows programs (python, uv) must be native on Git Bash.
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

record() {
  RESULTS+=("$(printf '%-34s %-7s %5ss' "$1" "$2" "$3")")
  [ "$2" = "FAIL" ] && FAILED=1
  [ "$2" = "SKIP" ] && SKIPPED+=("$1")
  return 0
}

# gate <name> <command...>: run, time and record one gate.
gate() {
  local name="$1"; shift
  echo; echo "=== $name"
  local start=$SECONDS
  if "$@"; then record "$name" PASS $((SECONDS - start)); else record "$name" FAIL $((SECONDS - start)); fi
}

# Clean environment: OS variables only, plus KEY=VALUE pairs given before the command.
OS_VARS=(PATH HOME USER USERPROFILE HOMEDRIVE HOMEPATH SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC PATHEXT
  TEMP TMP TMPDIR APPDATA LOCALAPPDATA PROGRAMDATA PROGRAMFILES NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE
  UV_CACHE_DIR UV_PYTHON_INSTALL_DIR LANG)
clean_env() {
  local keep=() v
  for v in "${OS_VARS[@]}"; do [ -n "${!v-}" ] && keep+=("$v=${!v}"); done
  env -i "${keep[@]}" "$@"
}

# ---------- what changed ----------
git rev-parse --verify -q "$BASE" >/dev/null || { echo "Base $BASE not found; run 'git fetch origin' first." >&2; exit 2; }
CHANGED="$( { git diff --name-only "$BASE"...HEAD; git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)"
changed() { [ "$ALL" -eq 1 ] && return 0; printf '%s\n' "$CHANGED" | grep -qE "$1"; }
# Shared code or the pipeline itself changes every component.
SHARED='^(packages/metro_common/|\.github/workflows/|scripts/ci-check\.sh$)'

# ---------- static gates ----------
# ruff is pinned as in ci.yml (NFR-084); tests/quality checks that both use the same version.
gate "lint: ruff check" uvx ruff@0.16.9 check .
gate "lint: ruff format --check" uvx ruff@0.16.9 format --check .
gate "static-analysis gate self-test" clean_env uv run --no-project --python 3.13 --with pytest --with pyyaml \
  python -m pytest tests/quality -o 'markers=req: Requirement traceability' -q

contracts() {
  uv sync -q --locked --project packages/metro_common --group contracts &&
  uv sync -q --locked --project apps/ticketing-service --group contracts &&
  uv sync -q --locked --project apps/occupancy-service --group contracts &&
  uv sync -q --locked --project simulators/payment-sim &&
  uv run -q --locked --project packages/metro_common python contracts/generate_events.py --check &&
  uv run -q --locked --project packages/metro_common python contracts/generate_events.py --event ticket-validated --check &&
  uv run -q --locked --project packages/metro_common python contracts/generate_events.py --event passenger-account-deleted --check &&
  uv run -q --locked --project packages/metro_common python contracts/generate_events.py --asyncapi --check &&
  uv run -q --locked --project apps/ticketing-service python contracts/generate_openapi.py --check &&
  uv run -q --locked --project apps/occupancy-service python contracts/generate_openapi.py --service occupancy --check &&
  uv run -q --locked --project simulators/payment-sim python contracts/generate_openapi.py --service payment-sim --check &&
  uv run -q --locked --project packages/metro_common --group contracts python contracts/validate_events.py &&
  uv run -q --locked --project apps/ticketing-service --group contracts python contracts/check_payment_contract.py &&
  uv run -q --locked --project apps/ticketing-service --group contracts python contracts/check_event_contract.py &&
  uv run -q --locked --project packages/metro_common --group contracts python contracts/validate_asyncapi.py
}
gate "contracts (NFR-006)" clean_env bash -c "$(declare -f contracts); contracts"

if changed "^contracts/|^tests/system/|$SHARED"; then
  gate "deployed-contracts: assertion guards" clean_env uv run --no-project --python 3.13 --with pytest \
    --with 'jsonschema[format]>=4.23,<5' python -m pytest contracts/deployed/tests -o pythonpath=. \
    -o 'markers=req: Requirement traceability' -q
  gate "deployed-contracts: DATA-01 guards" clean_env uv run --no-project --python 3.13 --with pytest \
    --with cryptography --with 'jsonschema[format]>=4.23,<5' python -m pytest tests/system/tests/test_data01_safety.py \
    -o pythonpath=tests/system -o 'markers=req: Requirement traceability' -q
fi
if changed "^tests/system/|$SHARED"; then
  gate "deployed-contracts: availability calculation (NFR-026)" clean_env uv run --no-project --python 3.13 \
    --with pytest python -m pytest tests/system/tests/test_nfr026_availability.py \
    -o pythonpath=tests/system -o 'markers=req: Requirement traceability' -q
fi
if changed "^\.github/workflows/|^deploy/|^scripts/ci/|^tests/system/|$SHARED"; then
  gate "deployed-contracts: dev/prod separation guards (NFR-095)" clean_env uv run --no-project --python 3.13 \
    --with pytest --with 'pyyaml>=6,<7' python -m pytest tests/system/tests/test_nfr095_environment_separation.py \
    -o pythonpath=tests/system -o 'markers=req: Requirement traceability' -q
fi

# NFR-096: static guards on the container definitions. The full-environment run
# (tests/system/run_containerised_environment.py) builds every image and runs only in GitHub CI.
if changed "Dockerfile$|^deploy/|^tests/deployment/|^\.dockerignore$|^\.gitignore$|^docs/architecture/|$SHARED"; then
  gate "containerisation guards (NFR-096)" clean_env uv run --no-project --python 3.13 --with pytest --with pyyaml \
    python -m pytest tests/deployment -o 'markers=req: Requirement traceability' -q
fi

gate "pipeline guards (NFR-091, NFR-093)" clean_env uv run --no-project --python 3.13 --with pytest --with pyyaml \
  python -m pytest tests/pipeline -q

# MET-200: network snapshot import (scripts/data/import_network.py); the same step as the pipeline-guards job.
if changed "^scripts/data/|^tests/data_import/|$SHARED"; then
  gate "network import (MET-200)" clean_env uv run --no-project --python 3.13 --with pytest \
    python -m pytest tests/data_import -q
fi

# Fast (plain pytest over repository files), so it always runs: boundaries, isolation, ownership and pipeline coverage.
gate "architecture: NFR-004, NFR-020, NFR-032, NFR-090 guards" clean_env uv run --no-project --python 3.13 --with pytest \
  --with pyyaml python -m pytest tests/architecture -q

if changed "^scripts/release/|^tests/release/|$SHARED"; then
  gate "tests: release (DEL-01, REL-01)" clean_env uv run --no-project --python 3.13 --with pytest \
    python -m pytest tests/release -o pythonpath=. -q
fi

if changed "^scripts/report/|^tests/report/|$SHARED"; then
  gate "tests: report (DEL-03)" clean_env uv run --no-project --python 3.13 --with pytest \
    python -m pytest tests/report -o pythonpath=. -q
fi

trailers() {
  local trailer_of failed=0 checked=0 sha req agent hi
  trailer_of() { git log -1 --format="%(trailers:key=$1,valueonly=true,unfold=true)" "$2" | sed '/^[[:space:]]*$/d'; }
  count() { if [ -z "$1" ]; then echo 0; else printf '%s\n' "$1" | wc -l; fi; }
  for sha in $(git rev-list --no-merges --reverse "$BASE..HEAD"); do
    checked=$((checked + 1))
    req=$(trailer_of Req "$sha"); agent=$(trailer_of Agent "$sha"); hi=$(trailer_of Human-Intervention "$sha")
    local problems=()
    [ "$(count "$req")" -ge 1 ] || problems+=("missing 'Req:'")
    if [ "$(count "$agent")" -ne 1 ]; then problems+=("needs exactly one 'Agent:' ('Agent: none' if no AI)")
    elif [ "$agent" != "none" ] && { [ "$(count "$hi")" -ne 1 ] || ! printf '%s\n' "$hi" | grep -qxE 'none|edited|rewritten'; }; then
      problems+=("needs one 'Human-Intervention: none|edited|rewritten'")
    fi
    if [ "${#problems[@]}" -gt 0 ]; then
      failed=1; echo "  $(git log -1 --format='%h %s' "$sha")"; printf '    - %s\n' "${problems[@]}"
    fi
  done
  echo "Checked $checked commit(s) in $BASE..HEAD (uncommitted changes are checked at commit time)."
  return $failed
}
gate "commit trailers (NFR-110..114)" trailers

GITLEAKS="${GITLEAKS:-$(command -v gitleaks || true)}"
secret_scan() {
  # Committed range, exactly as CI; then uncommitted files, copied with their repo paths so path allowlists apply.
  "$GITLEAKS" git --no-banner --redact --log-opts="--no-merges $BASE..HEAD" . || return 1
  local files dir="$WORK/uncommitted" f
  files="$( { git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)"
  [ -z "$files" ] && return 0
  while IFS= read -r f; do
    [ -f "$f" ] || continue
    mkdir -p "$dir/$(dirname "$f")" && cp "$f" "$dir/$f"
  done <<< "$files"
  [ -d "$dir" ] || return 0
  cp .gitleaks.toml "$dir/" 2>/dev/null
  (cd "$dir" && "$GITLEAKS" dir --no-banner --redact .)
}
if [ -n "$GITLEAKS" ]; then
  gate "secret scan (gitleaks)" secret_scan
else
  echo; echo "=== secret scan (gitleaks): gitleaks not found. Install 8.30.1 (e.g. 'winget install gitleaks') or set GITLEAKS=<path>."
  record "secret scan (gitleaks)" SKIP 0
fi

# Same commands and thresholds as the CI `security` job (fail on HIGH/CRITICAL only).
gate "security: bandit" uvx bandit==1.9.4 -q -r apps simulators packages -lll -ii   -x '*/tests/*,*/.venv/*,*/migrations/*,*/node_modules/*,*/test_*.py'
TRIVY="${TRIVY:-$(command -v trivy || true)}"
# Local checkouts contain virtualenvs, node_modules and worktrees that CI never has; skip them.
TRIVY_ARGS=(fs --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --no-progress
  --skip-dirs '**/.venv' --skip-dirs '**/node_modules' --skip-dirs '.worktrees' .)
if [ -n "$TRIVY" ]; then
  gate "security: Trivy" "$TRIVY" "${TRIVY_ARGS[@]}"
elif command -v docker >/dev/null && docker info >/dev/null 2>&1; then
  gate "security: Trivy (docker)" env MSYS_NO_PATHCONV=1 docker run --rm -v "$(native "$ROOT"):/src" -w /src     aquasec/trivy:0.77.0 "${TRIVY_ARGS[@]}"
else
  echo; echo "=== security: Trivy not found and Docker not running. Install 0.77.0 (e.g. 'winget install AquaSecurity.Trivy') or set TRIVY=<path>."
  record "security: Trivy" SKIP 0
fi

# ---------- component tests ----------
SECRETS="$WORK/secrets"
mkdir -p "$SECRETS"
echo "ci-only-not-a-secret-key" > "$SECRETS/secret_key"
echo "ci-only-password" > "$SECRETS/db_password"
echo "ci-only-service-token" > "$SECRETS/payment_sim_token"
echo "ci-only-service-token" > "$SECRETS/service_token"
echo "guest" > "$SECRETS/rabbitmq_password"
echo "ci-only-password" > "$SECRETS/broker_password" # non-guest broker user (NFR-081 gates)
S="$(native "$SECRETS")"

ensure_jwt_keys() {
  [ -f "$SECRETS/jwt_public.pem" ] && return 0
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$SECRETS/jwt_private.pem" 2>/dev/null &&
  openssl pkey -in "$SECRETS/jwt_private.pem" -pubout -out "$SECRETS/jwt_public.pem"
}

run_in() { local dir="$1"; shift; (cd "$dir" && clean_env "$@"); }

if changed "^packages/metro_common/|$SHARED"; then
  gate "tests: metro_common" run_in packages/metro_common bash -c \
    'uv run --with pytest pytest -q -m "not integration and not system" || [ $? -eq 5 ]'
fi
if changed "^simulators/disruption-sim/|$SHARED"; then
  gate "tests: disruption-sim" run_in simulators/disruption-sim \
    uv run --group dev pytest -q -m "not integration and not system"
fi
if changed "^simulators/payment-sim/|^contracts/|$SHARED"; then
  gate "tests: payment-sim" run_in simulators/payment-sim \
    DJANGO_SETTINGS_MODULE=config.settings SECRET_KEY_FILE="$S/secret_key" SERVICE_TOKEN_FILE="$S/service_token" \
    SIM_DB_PATH="$(native "$WORK")/payment_sim.sqlite3" ALLOWED_HOSTS='["localhost","testserver"]' \
    uv run --locked --with pytest --with pytest-django pytest -q --no-migrations -m "not system"
fi
if changed "^apps/core-backend/|$SHARED"; then
  gate "tests: core-backend" run_in apps/core-backend uv run --group dev pytest -q -m "not integration and not system"
fi
if changed "^apps/notification-service/|$SHARED"; then
  gate "tests: notification-service" run_in apps/notification-service \
    uv run --group dev pytest -q -m "not integration and not system"
fi

start_postgres() {
  local db="$1" user="$2"
  command -v docker >/dev/null && docker info >/dev/null 2>&1 || { echo "Docker is not running; $db needs PostgreSQL 17 like CI." >&2; return 1; }
  PG_CONTAINER="ci-check-pg-$db-$$"
  docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
  docker run -d --rm --name "$PG_CONTAINER" -e POSTGRES_DB="$db" -e POSTGRES_USER="$user" \
    -e POSTGRES_PASSWORD=ci-only-password -p 127.0.0.1::5432 postgres:17 >/dev/null || return 1
  local i
  for i in $(seq 1 60); do
    docker exec "$PG_CONTAINER" pg_isready -q -U "$user" -h 127.0.0.1 >/dev/null 2>&1 && break
    sleep 1
  done
  PG_PORT="$(docker port "$PG_CONTAINER" 5432/tcp | head -1 | sed 's/.*://')"
  [ -n "$PG_PORT" ]
}
# start_rabbitmq [user]: with a user, that non-guest user is created with the throw-away password (NFR-081 gates).
start_rabbitmq() {
  command -v docker >/dev/null && docker info >/dev/null 2>&1 || { echo "Docker is not running; the tests need RabbitMQ like CI." >&2; return 1; }
  RMQ_CONTAINER="ci-check-rmq-$$"
  docker rm -f "$RMQ_CONTAINER" >/dev/null 2>&1 || true
  local -a user_env=()
  [ -n "${1:-}" ] && user_env=(-e "RABBITMQ_DEFAULT_USER=$1" -e RABBITMQ_DEFAULT_PASS=ci-only-password)
  docker run -d --rm --name "$RMQ_CONTAINER" "${user_env[@]}" -p 127.0.0.1::5672 rabbitmq:4.3-management >/dev/null || return 1
  local i
  for i in $(seq 1 60); do
    docker exec --user rabbitmq "$RMQ_CONTAINER" rabbitmq-diagnostics -q ping >/dev/null 2>&1 && break
    sleep 1
  done
  RMQ_PORT="$(docker port "$RMQ_CONTAINER" 5672/tcp | head -1 | sed 's/.*://')"
  [ -n "$RMQ_PORT" ]
}
# NFR-081: payment-sim from source on 127.0.0.1:8001 (ticketing's real HTTP dependency; PAYMENT_SIM_URL), throw-away
# SQLite and the dummy service token. Django's dev server here (gunicorn does not run on Windows); CI uses gunicorn.
start_payment_sim() {
  local dir="$ROOT/simulators/payment-sim" py
  (cd "$dir" && uv sync -q --locked) || return 1
  py="$dir/.venv/bin/python"; [ -x "$py" ] || py="$dir/.venv/Scripts/python.exe"
  local -a env_vars=(DJANGO_SETTINGS_MODULE=config.settings SECRET_KEY_FILE="$S/secret_key"
    SERVICE_TOKEN_FILE="$S/payment_sim_token" SIM_DB_PATH="$(native "$WORK")/payment_sim_it.sqlite3"
    ALLOWED_HOSTS='["localhost","127.0.0.1"]')
  (cd "$dir" && clean_env "${env_vars[@]}" "$py" manage.py migrate --noinput >/dev/null) || return 1
  (
    cd "$dir" || exit 1
    keep=()
    for v in "${OS_VARS[@]}"; do [ -n "${!v-}" ] && keep+=("$v=${!v}"); done
    exec env -i "${keep[@]}" "${env_vars[@]}" "$py" manage.py runserver 127.0.0.1:8001 --noreload
  ) >"$WORK/payment-sim.log" 2>&1 &
  PAYSIM_PID=$!
  local i
  for i in $(seq 1 60); do
    curl -fsS http://127.0.0.1:8001/health/ready >/dev/null 2>&1 && return 0
    sleep 1
  done
  echo "payment-sim did not become ready on 127.0.0.1:8001; see the log below" >&2
  tail -20 "$WORK/payment-sim.log" >&2
  return 1
}
stop_payment_sim() {
  [ -n "$PAYSIM_PID" ] && kill "$PAYSIM_PID" >/dev/null 2>&1
  PAYSIM_PID=""
  # Windows: a native python.exe can outlive the shell's kill; free the port by its listening PID.
  if command -v taskkill >/dev/null 2>&1; then
    local pid
    for pid in $(netstat -ano 2>/dev/null | awk '$2 == "127.0.0.1:8001" && $4 == "LISTENING" {print $5}' | sort -u); do
      taskkill //F //PID "$pid" >/dev/null 2>&1
    done
  fi
  return 0
}

# NFR-081: `pytest -m integration` with a JUnit report; the gate fails on any failure, error or skip (a skipped
# integration test means a real dependency was missing), like the CI integration steps.
integration_gate() {
  local name="$1" dir="$2"; shift 2
  local report
  report="$(native "$WORK")/${name}-integration.xml"
  run_in "$dir" "$@" -q -m integration -rs --junitxml "$report" &&
    clean_env uv run --no-project --python 3.13 python scripts/ci/junit_gate.py "$report"
}
if changed "^apps/core-backend/|$SHARED"; then
  echo; echo "=== integration: core-backend (starting postgres:17 + rabbitmq:4.3-management)"
  if start_postgres core core && start_rabbitmq metro_ci && ensure_jwt_keys; then
    gate "integration: core-backend (NFR-081, no skips)" integration_gate core-backend apps/core-backend \
      DJANGO_SETTINGS_MODULE=config.settings SECRET_KEY_FILE="$S/secret_key" ALLOWED_HOSTS='["localhost","testserver"]' \
      POSTGRES_HOST=127.0.0.1 POSTGRES_PORT="$PG_PORT" POSTGRES_DB=core POSTGRES_USER=core \
      POSTGRES_PASSWORD_FILE="$S/db_password" JWT_PRIVATE_KEY_FILE="$S/jwt_private.pem" \
      JWT_PUBLIC_KEY_FILE="$S/jwt_public.pem" RABBITMQ_HOST=127.0.0.1 RABBITMQ_PORT="$RMQ_PORT" \
      RABBITMQ_USER=metro_ci RABBITMQ_PASSWORD_FILE="$S/broker_password" uv run --group dev pytest
  else
    record "integration: core-backend (NFR-081, no skips)" FAIL 0
  fi
  [ -n "$PG_CONTAINER" ] && docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
  [ -n "$RMQ_CONTAINER" ] && docker rm -f "$RMQ_CONTAINER" >/dev/null 2>&1 || true
  PG_CONTAINER=""; RMQ_CONTAINER=""
fi
if changed "^apps/notification-service/|$SHARED"; then
  echo; echo "=== integration: notification-service (starting postgres:17 + rabbitmq:4.3-management)"
  if start_postgres notifications notifications && start_rabbitmq notification_ci && ensure_jwt_keys; then
    gate "integration: notification-service (NFR-081, no skips)" integration_gate notification-service \
      apps/notification-service DJANGO_SETTINGS_MODULE=config.settings SECRET_KEY_FILE="$S/secret_key" \
      ALLOWED_HOSTS='["localhost","testserver"]' POSTGRES_HOST=127.0.0.1 POSTGRES_PORT="$PG_PORT" \
      POSTGRES_DB=notifications POSTGRES_USER=notifications POSTGRES_PASSWORD_FILE="$S/db_password" \
      JWT_PUBLIC_KEY_FILE="$S/jwt_public.pem" PAYMENT_SIM_URL=http://localhost:8001 \
      PAYMENT_SIM_TOKEN_FILE="$S/payment_sim_token" RABBITMQ_HOST=127.0.0.1 RABBITMQ_PORT="$RMQ_PORT" \
      RABBITMQ_USER=notification_ci RABBITMQ_PASSWORD_FILE="$S/broker_password" uv run --group dev pytest --no-migrations
  else
    record "integration: notification-service (NFR-081, no skips)" FAIL 0
  fi
  [ -n "$PG_CONTAINER" ] && docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
  [ -n "$RMQ_CONTAINER" ] && docker rm -f "$RMQ_CONTAINER" >/dev/null 2>&1 || true
  PG_CONTAINER=""; RMQ_CONTAINER=""
fi
if changed "^apps/ticketing-service/|^contracts/|$SHARED"; then
  echo; echo "=== tests: ticketing-service (starting postgres:17 + rabbitmq:4.3-management)"
  if start_postgres ticketing ticketing && start_rabbitmq metro_ci && ensure_jwt_keys; then
    TICKETING_ENV=(DJANGO_SETTINGS_MODULE=config.settings SECRET_KEY_FILE="$S/secret_key"
      ALLOWED_HOSTS='["localhost","testserver"]' POSTGRES_HOST=127.0.0.1 POSTGRES_PORT="$PG_PORT"
      POSTGRES_DB=ticketing POSTGRES_USER=ticketing POSTGRES_PASSWORD_FILE="$S/db_password"
      JWT_PUBLIC_KEY_FILE="$S/jwt_public.pem" PAYMENT_SIM_URL=http://localhost:8001
      PAYMENT_SIM_TOKEN_FILE="$S/payment_sim_token" RABBITMQ_HOST=127.0.0.1 RABBITMQ_PORT="$RMQ_PORT"
      RABBITMQ_USER=metro_ci RABBITMQ_PASSWORD_FILE="$S/broker_password"
      FAILURE_RECOVERY_RABBITMQ_CONTAINER="$RMQ_CONTAINER") # NFR-025: the broker-restart scenario restarts it
    gate "ticketing: makemigrations --check" run_in apps/ticketing-service "${TICKETING_ENV[@]}" \
      uv run --locked --group contracts python manage.py makemigrations --check --dry-run
    gate "tests: ticketing-service" run_in apps/ticketing-service "${TICKETING_ENV[@]}" \
      uv run --locked --group contracts --with pytest --with pytest-django pytest -q --no-migrations -m "not system"
    if start_payment_sim; then
      gate "integration: ticketing-service (NFR-081, no skips)" integration_gate ticketing-service apps/ticketing-service \
        "${TICKETING_ENV[@]}" uv run --locked --group contracts --with pytest --with pytest-django pytest --no-migrations
    else
      record "integration: ticketing-service (NFR-081, no skips)" FAIL 0
    fi
    stop_payment_sim
  else
    record "tests: ticketing-service" FAIL 0
  fi
  [ -n "$PG_CONTAINER" ] && docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
  [ -n "$RMQ_CONTAINER" ] && docker rm -f "$RMQ_CONTAINER" >/dev/null 2>&1 || true
  PG_CONTAINER=""; RMQ_CONTAINER=""
fi
if changed "^apps/occupancy-service/|^contracts/|$SHARED"; then
  echo; echo "=== tests: occupancy-service (starting postgres:17 + rabbitmq:4.3-management)"
  if start_postgres occupancy occupancy && start_rabbitmq && ensure_jwt_keys; then
    OCCUPANCY_ENV=(DJANGO_SETTINGS_MODULE=config.settings SECRET_KEY_FILE="$S/secret_key"
      ALLOWED_HOSTS='["localhost","testserver"]' POSTGRES_HOST=127.0.0.1 POSTGRES_PORT="$PG_PORT"
      POSTGRES_DB=occupancy POSTGRES_USER=occupancy POSTGRES_PASSWORD_FILE="$S/db_password"
      JWT_PUBLIC_KEY_FILE="$S/jwt_public.pem" RABBITMQ_HOST=127.0.0.1 RABBITMQ_PORT="$RMQ_PORT"
      RABBITMQ_PASSWORD_FILE="$S/rabbitmq_password")
    gate "occupancy: makemigrations --check" run_in apps/occupancy-service "${OCCUPANCY_ENV[@]}" \
      uv run --locked --group dev python manage.py makemigrations --check --dry-run
    gate "tests: occupancy-service" run_in apps/occupancy-service "${OCCUPANCY_ENV[@]}" \
      uv run --locked --group dev pytest -q --no-migrations -m "not system"
  else
    record "tests: occupancy-service" FAIL 0
  fi
  [ -n "$PG_CONTAINER" ] && docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
  [ -n "$RMQ_CONTAINER" ] && docker rm -f "$RMQ_CONTAINER" >/dev/null 2>&1 || true
  PG_CONTAINER=""; RMQ_CONTAINER=""
fi

# ---------- summary ----------
echo; echo "=== Summary (base $BASE)"
printf '%s\n' "${RESULTS[@]}"
if [ "$FAILED" -ne 0 ]; then echo "Some gates FAILED: fix them before committing."; exit 1; fi
if [ "${#SKIPPED[@]}" -gt 0 ]; then
  echo "Gates that ran passed, but these were SKIPPED: ${SKIPPED[*]}. This is not a full CI result."
  [ "$ALLOW_SKIP" -eq 1 ] && exit 0
  echo "Install the missing tools, or rerun with --allow-skip to accept a partial result."
  exit 1
fi
echo "All gates passed. Full-stack Compose deployed-contracts and containerised-environment runs, build-image and deploy run only in GitHub CI."
