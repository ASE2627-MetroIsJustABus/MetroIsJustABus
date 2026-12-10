#!/usr/bin/env bash
# NFR-025 / NFR-085 (MET-101, MET-134): reproducible failure and recovery scenarios (crash, timeout, duplicate, restart).
#
#   OUT_DIR=<new dir> bash scripts/test/run-failure-recovery.sh [--fast|--all]
#
# --fast (default): the unit-level scenario tests that need no Docker (notification-service, core-backend,
#                   metro_common, Swarm restart-policy guard).
# --all:            --fast plus the container-backed scenarios: starts throw-away PostgreSQL 17 and RabbitMQ 4 containers
#                   (random 127.0.0.1 ports, removed with their volumes on exit) and payment-sim from source, then runs
#                   the ticketing-service, occupancy-service and notification-service scenarios against them. Docker is
#                   required: without it the run fails, it never skips.
#
# Each scenario writes a JUnit report; scripts/ci/junit_gate.py fails a scenario on any failure, error or skip, or when
# no test ran. OUT_DIR receives report.txt (scenario id, category, component, result, tests, command, the source
# revision and timestamps) and junit/<id>.xml. The catalogue with setup, invariants and recovery checks per scenario is
# docs/testing/nfr-025-failure-recovery.md. Exit 1 when any scenario fails.
set -euo pipefail

TIER=fast
case "${1:---fast}" in
  --fast) ;;
  --all) TIER=all ;;
  *) sed -n '4,5p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac
: "${OUT_DIR:?set OUT_DIR to a new directory for the report}"
[[ ! -e "$OUT_DIR" ]] || { echo "OUT_DIR already exists; a run is never overwritten" >&2; exit 2; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
mkdir -p "$OUT_DIR/junit"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
REPORT="$OUT_DIR/report.txt"
RUN_ID="metro-fr-$$-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi; }
PYTHON="$(command -v python3 || command -v python)"

# Scenario table: id | category | component | tier | runner | pytest targets (relative to the runner's folder).
SCENARIOS="$(cat <<'EOF'
FR-CRASH-01|crash|notification-service|fast|notification|notifications/tests/test_nfr015_interrupted_consumption.py
FR-CRASH-02|crash|notification-service|fast|notification|notifications/tests/test_dead_letter_recovery.py
FR-CRASH-03|crash|metro_common (DLQ tooling)|fast|metro_common|tests/test_dead_letter.py
FR-TIMEOUT-01|timeout|core-backend (outbox relay)|fast|core|outbox/tests/test_nfr012_rabbitmq_connection.py
FR-TIMEOUT-02|timeout|notification-service (consumer)|fast|notification|notifications/tests/test_nfr012_consumer_connection.py
FR-DUP-01|duplicate|notification-service|fast|notification|notifications/tests/test_deduplication.py notifications/tests/test_nfr013_retry_safety.py
FR-RESTART-01|restart|notification-service (consumer outage)|fast|notification|notifications/tests/test_outage_recovery.py notifications/tests/test_e2e_outage_recovery.py
FR-RESTART-02|restart|Swarm stack (restart policy)|fast|deployment|tests/deployment/test_nfr099_restart_policy.py
FR-CRASH-10|crash|notification-service + RabbitMQ + PostgreSQL|all|notification-int|notifications/tests/test_nfr025_consumer_crash.py
FR-CRASH-11|crash|notification-service + RabbitMQ (DLQ)|all|notification-int|notifications/tests/test_dead_letter_recovery.py
FR-CRASH-12|crash|occupancy-service + RabbitMQ (DLQ)|all|occupancy|occupancy/tests/test_dead_letter_recovery.py
FR-TIMEOUT-10|timeout|ticketing-service -> payment-sim|all|ticketing|purchases/tests/test_nfr012_payment_timeouts.py
FR-TIMEOUT-11|timeout|ticketing-service reconciler + payment-sim|all|ticketing|purchases/tests/test_reconciler.py purchases/tests/test_reconciler_payment_sim.py
FR-DUP-10|duplicate|ticketing-service (purchase)|all|ticketing|purchases/tests/test_nfr013_retry_safety.py purchases/tests/test_purchase_api.py::test_concurrent_purchase_retries_create_one_purchase_and_ticket purchases/tests/test_purchase_api.py::test_payment_decline_is_replayed_without_issuing_a_ticket purchases/tests/test_purchase_api.py::test_completion_replays_after_retirement_and_rejects_changed_payload
FR-DUP-11|duplicate|ticketing-service (validation)|all|ticketing|tickets/tests/test_nfr013_retry_safety.py tickets/tests/test_validation_idempotency_hash.py tickets/tests/test_validation_api.py::test_duplicate_validation_request_records_at_most_once_and_preserves_entitlement tickets/tests/test_validation_api.py::test_retry_after_simulated_timeout_replays_single_record_and_distinguishes_new_use tickets/tests/test_validation_api.py::test_retry_with_the_same_key_and_a_later_device_time_replays_the_first_result tickets/tests/test_validation_api.py::test_concurrent_distinct_validations_on_single_remaining_journey_allow_at_most_one
FR-DUP-12|duplicate|occupancy-service|all|occupancy|occupancy/tests/test_idempotency.py
FR-DUP-13|duplicate|ticketing-service (outbox relay)|all|ticketing|outbox/tests/test_outbox_publisher.py
FR-RESTART-10|restart|RabbitMQ under the ticketing outbox relay|all|ticketing|outbox/tests/test_nfr025_broker_restart.py
EOF
)"

CONTAINERS=()
PAYSIM_PID=""
SECRETS=""
LOCKS_TO_REMOVE=()
# shellcheck disable=SC2329 # called by the EXIT trap
cleanup() {
  local c
  for c in "${CONTAINERS[@]}"; do docker rm -f -v "$c" >/dev/null 2>&1 || true; done
  if [[ -n "$PAYSIM_PID" ]]; then
    kill "$PAYSIM_PID" >/dev/null 2>&1 || true
    if command -v taskkill >/dev/null 2>&1 && [[ -n "${PAYSIM_PORT:-}" ]]; then # a native python.exe outlives kill
      local pid
      for pid in $(netstat -ano 2>/dev/null | awk -v a="127.0.0.1:$PAYSIM_PORT" '$2 == a && $4 == "LISTENING" {print $5}' | sort -u); do
        taskkill //F //PID "$pid" >/dev/null 2>&1 || true
      done
    fi
  fi
  [[ -n "$SECRETS" ]] && rm -rf "$SECRETS"
  for c in "${LOCKS_TO_REMOVE[@]}"; do rm -f "$c"; done # uv writes a lock for projects that commit none
}
trap cleanup EXIT

for project in apps/core-backend apps/notification-service; do
  [[ -e "$ROOT/$project/uv.lock" ]] || LOCKS_TO_REMOVE+=("$ROOT/$project/uv.lock")
done

free_port() { "$PYTHON" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }

start_dependencies() {
  command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 ||
    { echo "ERROR: --all needs a running Docker for throw-away PostgreSQL and RabbitMQ" >&2; exit 1; }
  SECRETS="$(mktemp -d)"
  chmod 700 "$SECRETS"
  local value
  umask 077
  for value in secret_key db_password broker_password payment_sim_token; do
    od -An -N24 -tx1 /dev/urandom | tr -d ' \n' >"$SECRETS/$value"
  done
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$SECRETS/jwt_private.pem" 2>/dev/null
  openssl pkey -in "$SECRETS/jwt_private.pem" -pubout -out "$SECRETS/jwt_public.pem" 2>/dev/null
  PG="${RUN_ID}-postgres"
  RMQ="${RUN_ID}-rabbitmq"
  docker run -d --name "$PG" -e POSTGRES_USER=metro_ci -e POSTGRES_DB=metro_ci \
    -e POSTGRES_PASSWORD="$(cat "$SECRETS/db_password")" -p 127.0.0.1::5432 postgres:17 >/dev/null
  CONTAINERS+=("$PG")
  docker run -d --name "$RMQ" -e RABBITMQ_DEFAULT_USER=metro_ci \
    -e RABBITMQ_DEFAULT_PASS="$(cat "$SECRETS/broker_password")" -p 127.0.0.1::5672 rabbitmq:4.3-management >/dev/null
  CONTAINERS+=("$RMQ")
  local i
  for i in $(seq 1 90); do
    docker exec "$PG" pg_isready -q -U metro_ci -h 127.0.0.1 >/dev/null 2>&1 &&
      docker exec --user rabbitmq "$RMQ" rabbitmq-diagnostics -q check_port_connectivity >/dev/null 2>&1 && break
    ((i < 90)) || { echo "ERROR: PostgreSQL or RabbitMQ not ready after 90 s" >&2; exit 1; }
    sleep 1
  done
  PG_PORT="$(docker port "$PG" 5432/tcp | head -1 | sed 's/.*://')"
  RMQ_PORT="$(docker port "$RMQ" 5672/tcp | head -1 | sed 's/.*://')"

  # payment-sim from source (ticketing's real HTTP dependency), throw-away SQLite; Django's server, as in ci-check.sh.
  local dir="$ROOT/simulators/payment-sim" py
  (cd "$dir" && uv sync -q --locked)
  py="$dir/.venv/bin/python"
  [[ -x "$py" ]] || py="$dir/.venv/Scripts/python.exe"
  PAYSIM_PORT="$(free_port)"
  local -a sim_env=(DJANGO_SETTINGS_MODULE=config.settings SECRET_KEY_FILE="$(native "$SECRETS/secret_key")"
    SERVICE_TOKEN_FILE="$(native "$SECRETS/payment_sim_token")" SIM_DB_PATH="$(native "$SECRETS")/payment_sim.sqlite3"
    ALLOWED_HOSTS='["localhost","127.0.0.1"]')
  (cd "$dir" && env "${sim_env[@]}" "$py" manage.py migrate --noinput >/dev/null)
  (cd "$dir" && exec env "${sim_env[@]}" "$py" manage.py runserver "127.0.0.1:$PAYSIM_PORT" --noreload) \
    >"$OUT_DIR/payment-sim.log" 2>&1 &
  PAYSIM_PID=$!
  for i in $(seq 1 60); do
    curl -fsS "http://127.0.0.1:$PAYSIM_PORT/health/ready" >/dev/null 2>&1 && break
    ((i < 60)) || { echo "ERROR: payment-sim not ready; see $OUT_DIR/payment-sim.log" >&2; exit 1; }
    sleep 1
  done

  S="$(native "$SECRETS")"
  COMMON_ENV=(DJANGO_SETTINGS_MODULE=config.settings SECRET_KEY_FILE="$S/secret_key"
    ALLOWED_HOSTS='["localhost","testserver"]' POSTGRES_HOST=127.0.0.1 POSTGRES_PORT="$PG_PORT"
    POSTGRES_USER=metro_ci POSTGRES_PASSWORD_FILE="$S/db_password" JWT_PUBLIC_KEY_FILE="$S/jwt_public.pem"
    RABBITMQ_HOST=127.0.0.1 RABBITMQ_PORT="$RMQ_PORT" RABBITMQ_USER=metro_ci RABBITMQ_PASSWORD_FILE="$S/broker_password"
    PAYMENT_SIM_URL="http://127.0.0.1:$PAYSIM_PORT" PAYMENT_SIM_TOKEN_FILE="$S/payment_sim_token"
    FAILURE_RECOVERY_RABBITMQ_CONTAINER="$RMQ")
  echo "dependencies: postgres:17 ($PG, 127.0.0.1:$PG_PORT), rabbitmq:4.3-management ($RMQ, 127.0.0.1:$RMQ_PORT)," \
    "payment-sim from source (127.0.0.1:$PAYSIM_PORT)"
}

# run_scenario <runner> <junit> <targets...>: runs pytest for one scenario in its component, returns pytest's status.
run_scenario() {
  local runner="$1" junit="$2"
  shift 2
  case "$runner" in
    notification)
      (cd "$ROOT/apps/notification-service" &&
        uv run -q --group dev pytest -q -p no:cacheprovider -m "not integration and not system" "$@" --junitxml "$junit") ;;
    core)
      (cd "$ROOT/apps/core-backend" &&
        uv run -q --group dev pytest -q -p no:cacheprovider -m "not integration and not system" "$@" --junitxml "$junit") ;;
    metro_common)
      (cd "$ROOT/packages/metro_common" &&
        uv run -q --with pytest pytest -q -p no:cacheprovider -m "not integration and not system" "$@" --junitxml "$junit") ;;
    deployment)
      (cd "$ROOT" && uv run -q --no-project --python 3.13 --with pytest --with pyyaml python -m pytest -q \
        -p no:cacheprovider -o 'markers=req: Requirement traceability' "$@" --junitxml "$junit") ;;
    notification-int)
      (cd "$ROOT/apps/notification-service" && env "${COMMON_ENV[@]}" POSTGRES_DB=notifications \
        uv run -q --group dev pytest -q -rs -p no:cacheprovider --no-migrations -m integration "$@" --junitxml "$junit") ;;
    ticketing)
      (cd "$ROOT/apps/ticketing-service" && env "${COMMON_ENV[@]}" POSTGRES_DB=ticketing \
        uv run -q --locked --group contracts --with pytest --with pytest-django pytest -q -rs -p no:cacheprovider \
        --no-migrations -m "not system" "$@" --junitxml "$junit") ;;
    occupancy)
      (cd "$ROOT/apps/occupancy-service" && env "${COMMON_ENV[@]}" POSTGRES_DB=occupancy \
        uv run -q --locked --group dev pytest -q -rs -p no:cacheprovider --no-migrations -m "not system" "$@" \
        --junitxml "$junit") ;;
  esac
}

command_of() {
  case "$1" in
    notification) echo "cd apps/notification-service && uv run --group dev pytest -m \"not integration and not system\"" ;;
    core) echo "cd apps/core-backend && uv run --group dev pytest -m \"not integration and not system\"" ;;
    metro_common) echo "cd packages/metro_common && uv run --with pytest pytest" ;;
    deployment) echo "uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest" ;;
    notification-int) echo "[--all env] cd apps/notification-service && uv run --group dev pytest --no-migrations -m integration" ;;
    ticketing) echo "[--all env] cd apps/ticketing-service && uv run --locked --group contracts --with pytest --with pytest-django pytest --no-migrations" ;;
    occupancy) echo "[--all env] cd apps/occupancy-service && uv run --locked --group dev pytest --no-migrations" ;;
  esac
}

junit_counts() {
  "$PYTHON" - "$1" <<'PY'
import sys
import xml.etree.ElementTree as ET  # nosec B405: this run's own pytest report
root = ET.parse(sys.argv[1]).getroot()  # nosec B314
suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
total = {k: sum(int(s.get(k, 0)) for s in suites) for k in ("tests", "failures", "errors", "skipped")}
passed = total["tests"] - total["failures"] - total["errors"] - total["skipped"]
print(f'{passed}/{total["tests"]} passed, {total["failures"]} failed, {total["errors"]} errors, {total["skipped"]} skipped')
PY
}

STARTED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
REVISION="$(git -C "$ROOT" rev-parse HEAD)"
CHANGED="$(git -C "$ROOT" status --porcelain | wc -l | tr -d ' ')"
[[ "$TIER" == all ]] && start_dependencies

{
  echo "NFR-025 / NFR-085 failure and recovery run (scripts/test/run-failure-recovery.sh --$TIER)"
  echo "revision: $REVISION (working tree: $CHANGED changed or untracked files)"
  echo "started:  $STARTED"
  echo
  printf '%-14s | %-9s | %-44s | %-4s | %-6s | %s\n' id category component tier result tests
} >"$REPORT"

FAILED=0
TOTAL=0
while IFS='|' read -r id category component tier runner targets; do
  [[ -z "$id" ]] && continue
  [[ "$tier" == all && "$TIER" != all ]] && continue
  TOTAL=$((TOTAL + 1))
  junit="$(native "$OUT_DIR/junit/$id.xml")"
  echo "== $id ($category, $component)"
  # shellcheck disable=SC2086 # targets is a space-separated list of pytest node ids
  run_scenario "$runner" "$junit" $targets >"$OUT_DIR/junit/$id.log" 2>&1 || true
  if [[ -f "$OUT_DIR/junit/$id.xml" ]] && "$PYTHON" "$ROOT/scripts/ci/junit_gate.py" "$OUT_DIR/junit/$id.xml" >/dev/null 2>&1; then
    result=PASS
  else
    result=FAIL
    FAILED=$((FAILED + 1))
  fi
  counts="$([[ -f "$OUT_DIR/junit/$id.xml" ]] && junit_counts "$OUT_DIR/junit/$id.xml" || echo "no report")"
  echo "   $result: $counts"
  {
    printf '%-14s | %-9s | %-44s | %-4s | %-6s | %s\n' "$id" "$category" "$component" "$tier" "$result" "$counts"
    printf '%-14s   command: %s %s\n' "" "$(command_of "$runner")" "$targets"
  } >>"$REPORT"
done <<<"$SCENARIOS"

{
  echo
  echo "finished: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "summary:  $TOTAL scenarios, $((TOTAL - FAILED)) passed, $FAILED failed"
} >>"$REPORT"
cat "$REPORT"
[[ "$FAILED" -eq 0 ]]
