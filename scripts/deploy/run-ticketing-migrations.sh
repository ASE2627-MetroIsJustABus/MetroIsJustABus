#!/usr/bin/env bash
# Run ticketing-service migrations with the new image before the stack update (MET-137, conventions.md).
# Used by `deploy-dev` (.github/workflows/ci.yml) and `deploy-prod` (.github/workflows/promote-prod.yml).
# A one-off Swarm job, because only Swarm tasks can mount the external Swarm secrets. If it fails, the caller does
# not deploy the stack and the running services stay as they are.
#
# Settings: REPO (lowercase), TAG, MIGRATE_ALLOWED_HOSTS (JSON list, as ticketing-service in the stack),
# STACK_NAME (metro), JOB_SUFFIX (unique per run, default GITHUB_RUN_ID-GITHUB_RUN_ATTEMPT),
# MIGRATE_TIMEOUT_SECONDS (300).
# Keep these env vars and secrets in sync with ticketing-service in deploy/stack/dev.yml.
set -euo pipefail

: "${REPO:?REPO is required}"
: "${TAG:?TAG is required}"
: "${MIGRATE_ALLOWED_HOSTS:?MIGRATE_ALLOWED_HOSTS is required}"
STACK_NAME="${STACK_NAME:-metro}"
JOB_SUFFIX="${JOB_SUFFIX:-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}}"
MIGRATE_TIMEOUT_SECONDS="${MIGRATE_TIMEOUT_SECONDS:-300}"

echo "Docker server version: $(docker version --format '{{.Server.Version}}') (replicated-job needs >= 20.10)"
if ! docker network inspect "${STACK_NAME}_default" >/dev/null 2>&1 ||
  ! docker service inspect "${STACK_NAME}_ticketing-db" >/dev/null 2>&1; then
  echo "::error::Stack not deployed yet (network ${STACK_NAME}_default or service ${STACK_NAME}_ticketing-db is missing); deploy once manually, see the header of deploy/stack/dev.yml."
  exit 1
fi
# MET-147: ticketing-db is only on <stack>_ticketing-data. Until the first deploy of that stack version the network
# does not exist and ticketing-db is still on <stack>_default.
db_network="${STACK_NAME}_ticketing-data"
docker network inspect "$db_network" >/dev/null 2>&1 || db_network="${STACK_NAME}_default"
job="ticketing-migrate-${JOB_SUFFIX}"
trap 'docker service rm "$job" >/dev/null 2>&1 || true' EXIT
docker service create --detach --quiet --name "$job" \
  --mode replicated-job --restart-condition none --no-resolve-image \
  --network "$db_network" \
  --secret ticketing_secret_key --secret ticketing_db_password \
  --secret core_jwt_public_key --secret payment_sim_service_token \
  --env SECRET_KEY_FILE=/run/secrets/ticketing_secret_key \
  --env "ALLOWED_HOSTS=${MIGRATE_ALLOWED_HOSTS}" \
  --env POSTGRES_HOST=ticketing-db \
  --env POSTGRES_PORT=5432 \
  --env POSTGRES_DB=ticketing \
  --env POSTGRES_USER=ticketing \
  --env POSTGRES_PASSWORD_FILE=/run/secrets/ticketing_db_password \
  --env JWT_PUBLIC_KEY_FILE=/run/secrets/core_jwt_public_key \
  --env PAYMENT_SIM_URL=http://payment-sim:8000 \
  --env PAYMENT_SIM_TOKEN_FILE=/run/secrets/payment_sim_service_token \
  "ghcr.io/${REPO}/ticketing-service:${TAG}" \
  python manage.py migrate --noinput
result=timeout
deadline=$((SECONDS + MIGRATE_TIMEOUT_SECONDS))
while [ "$SECONDS" -lt "$deadline" ]; do
  state=$(docker service ps --no-trunc --format '{{.CurrentState}}' "$job" 2>/dev/null | head -n 1 || true)
  case "$state" in
    Complete*) result=complete; break ;;
    Failed* | Rejected* | Shutdown* | Orphaned*) result=failed; break ;;
  esac
  sleep 3
done
echo "--- migrate output ---"
docker service logs --raw "$job" 2>&1 || true
docker service ps --no-trunc --format 'Task state: {{.CurrentState}} {{.Error}}' "$job" || true
if [ "$result" != complete ]; then
  echo "::error::ticketing-service migrate ${result}; the stack was not deployed."
  exit 1
fi
echo "ticketing-service migrations applied."
