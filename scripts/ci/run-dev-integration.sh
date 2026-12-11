#!/usr/bin/env bash
# NFR-095 / NFR-081 (MET-143): integration tests on the self-hosted dev runner, against throw-away dependencies.
#
#   PAYMENT_SIM_IMAGE=ghcr.io/<repo>/payment-sim:<sha> OUT_DIR=<new dir> bash scripts/ci/run-dev-integration.sh
#
# Starts, for this run only: PostgreSQL 17, RabbitMQ 4 (non-guest user) and payment-sim (the image built for this
# commit). Every container is labelled `metro.ci.run=<run id>`, publishes only a random port on 127.0.0.1, uses no
# named volume, no Swarm network and no Swarm secret, and is removed with its anonymous volumes on exit. Credentials
# are generated per run into a private temporary directory and deleted on exit. Nothing of the `metro` dev stack
# (its databases, volumes, broker or secrets) is read or changed.
#
# Then runs `pytest -m integration` for ticketing-service, notification-service and occupancy-service with JUnit
# reports in OUT_DIR. A skipped integration test is not passing evidence: the run fails if any component reports a
# failure, an error, a skip or no test at all.
set -euo pipefail

: "${PAYMENT_SIM_IMAGE:?set PAYMENT_SIM_IMAGE to the payment-sim image of this commit}"
: "${OUT_DIR:?set OUT_DIR to a new directory for the JUnit reports}"
POSTGRES_IMAGE="${POSTGRES_IMAGE:-postgres:17}"
RABBITMQ_IMAGE="${RABBITMQ_IMAGE:-rabbitmq:4.3-management}"
READY_TIMEOUT_SECONDS="${READY_TIMEOUT_SECONDS:-120}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUN_ID="metro-ci-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-0}-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
LABEL="metro.ci.run=${RUN_ID}"

[[ ! -e "$OUT_DIR" ]] || { echo "OUT_DIR already exists; evidence is never overwritten" >&2; exit 2; }
mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
SECRETS="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/${RUN_ID}-XXXX")"
chmod 700 "$SECRETS"

# shellcheck disable=SC2329 # called by the EXIT trap
cleanup() {
  local ids
  ids="$(docker ps -aq --filter "label=${LABEL}" 2>/dev/null || true)"
  if [[ -n "$ids" ]]; then
    # shellcheck disable=SC2086 # one id per word
    docker rm -fv $ids >/dev/null 2>&1 || true
  fi
  rm -rf "$SECRETS"
  echo "Removed run ${RUN_ID}: containers, anonymous volumes and generated credentials."
}
trap cleanup EXIT

gen() { od -An -N24 -tx1 /dev/urandom | tr -d ' \n'; }
umask 077
gen >"$SECRETS/secret_key"
gen >"$SECRETS/db_password"
gen >"$SECRETS/rabbitmq_password"
gen >"$SECRETS/payment_sim_secret_key"
gen >"$SECRETS/payment_sim_token"
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$SECRETS/jwt_private.pem" 2>/dev/null
openssl pkey -in "$SECRETS/jwt_private.pem" -pubout -out "$SECRETS/jwt_public.pem" 2>/dev/null
# payment-sim runs as a non-root user and reads its two throw-away files through a bind mount.
chmod 0444 "$SECRETS/payment_sim_secret_key" "$SECRETS/payment_sim_token"
# RabbitMQ reads its first-boot password from the environment: pass it from a file, not on the command line.
printf 'RABBITMQ_DEFAULT_PASS=%s\n' "$(cat "$SECRETS/rabbitmq_password")" >"$SECRETS/rabbitmq.env"

run() {
  local name="$1"
  shift
  docker run -d --label "$LABEL" --name "${RUN_ID}-${name}" "$@" >/dev/null
}

host_port() { docker port "${RUN_ID}-$1" "$2/tcp" | head -n 1 | sed 's/.*://'; }

wait_until() {
  local what="$1"
  shift
  local deadline=$((SECONDS + READY_TIMEOUT_SECONDS))
  until "$@" >/dev/null 2>&1; do
    if ((SECONDS >= deadline)); then
      echo "::error::${what} not ready after ${READY_TIMEOUT_SECONDS}s" >&2
      docker logs --tail 50 "${RUN_ID}-${what}" >&2 || true
      exit 1
    fi
    sleep 2
  done
  echo "${what} ready."
}

echo "== Run ${RUN_ID}: starting throw-away dependencies"
run postgres -p 127.0.0.1::5432 \
  -e POSTGRES_USER=metro_ci -e POSTGRES_DB=metro_ci -e POSTGRES_PASSWORD_FILE=/run/ci/db_password \
  -v "$SECRETS/db_password:/run/ci/db_password:ro" --user "$(id -u):$(id -g)" \
  -e PGDATA=/tmp/pgdata "$POSTGRES_IMAGE"
run rabbitmq -p 127.0.0.1::5672 \
  -e RABBITMQ_DEFAULT_USER=metro_ci --env-file "$SECRETS/rabbitmq.env" "$RABBITMQ_IMAGE"
run payment-sim -p 127.0.0.1::8000 \
  -e SECRET_KEY_FILE=/run/ci/payment_sim_secret_key -e SERVICE_TOKEN_FILE=/run/ci/payment_sim_token \
  -e SIM_DB_PATH=/tmp/payment_sim.sqlite3 -e 'ALLOWED_HOSTS=["127.0.0.1","localhost"]' \
  -v "$SECRETS/payment_sim_secret_key:/run/ci/payment_sim_secret_key:ro" \
  -v "$SECRETS/payment_sim_token:/run/ci/payment_sim_token:ro" \
  "$PAYMENT_SIM_IMAGE" sh -c 'python manage.py migrate --noinput &&
    exec gunicorn config.wsgi:application --config config/gunicorn.py --bind 0.0.0.0:8000 --workers 2'

wait_until postgres docker exec "${RUN_ID}-postgres" pg_isready -U metro_ci -d metro_ci -h 127.0.0.1
# Probe as rabbitmq so docker exec never creates a root-owned /var/lib/rabbitmq/.erlang.cookie during boot.
wait_until rabbitmq docker exec --user rabbitmq "${RUN_ID}-rabbitmq" rabbitmq-diagnostics -q check_port_connectivity
PAYMENT_PORT="$(host_port payment-sim 8000)"
wait_until payment-sim curl -fsS "http://127.0.0.1:${PAYMENT_PORT}/health/ready"

# Settings shared by the three services; each service reads only the names it knows (config/env.py).
export SECRET_KEY_FILE="$SECRETS/secret_key"
export ALLOWED_HOSTS='["localhost","testserver"]'
export POSTGRES_HOST=127.0.0.1
POSTGRES_PORT="$(host_port postgres 5432)"
export POSTGRES_PORT
export POSTGRES_USER=metro_ci
export POSTGRES_PASSWORD_FILE="$SECRETS/db_password"
export JWT_PUBLIC_KEY_FILE="$SECRETS/jwt_public.pem"
export RABBITMQ_HOST=127.0.0.1
RABBITMQ_PORT="$(host_port rabbitmq 5672)"
export RABBITMQ_PORT
export RABBITMQ_USER=metro_ci
export RABBITMQ_PASSWORD_FILE="$SECRETS/rabbitmq_password"
export FAILURE_RECOVERY_RABBITMQ_CONTAINER="${RUN_ID}-rabbitmq" # NFR-025: the broker-restart scenario restarts it
export PAYMENT_SIM_URL="http://127.0.0.1:${PAYMENT_PORT}"
export PAYMENT_SIM_TOKEN_FILE="$SECRETS/payment_sim_token"
unset VALIDATOR_TOKEN_FILE DATA01_TARGET

status=0
run_component() {
  local name="$1" dir="$2" db="$3"
  shift 3
  echo "== ${name}: pytest -m integration"
  # Real settings (PostgreSQL), not the SQLite test settings; each component gets its own test database.
  if ! (cd "$ROOT/$dir" && DJANGO_SETTINGS_MODULE=config.settings POSTGRES_DB="$db" "$@" \
    -m integration -rs --junitxml "$OUT_DIR/${name}.xml"); then
    status=1
  fi
}

run_component ticketing-service apps/ticketing-service ticketing \
  uv run --locked --group contracts --with pytest --with pytest-django pytest --no-migrations
run_component notification-service apps/notification-service notification \
  uv run --group dev pytest # no uv.lock in this project; as in the test-notification job
run_component occupancy-service apps/occupancy-service occupancy \
  uv run --locked --group dev pytest --no-migrations

echo "== Summary (a skip counts as a failure: it is not integration evidence)"
python3 "$ROOT/scripts/ci/junit_gate.py" "$OUT_DIR"/*.xml || status=1

[[ "$status" -eq 0 ]] && echo "Integration tests passed on throw-away dependencies." || echo "::error::Integration tests failed."
exit "$status"
