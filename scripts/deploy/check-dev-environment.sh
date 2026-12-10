#!/usr/bin/env bash
# Dev environment validation for deploy/stack/dev.yml (NFR-099, MET-147). Prints names only, never secret values.
#
#   bash scripts/deploy/check-dev-environment.sh pre    # before `docker stack deploy`
#   bash scripts/deploy/check-dev-environment.sh post   # after it
#
# pre:  REPO and TAG are set; this node is an active Swarm manager; every external secret named in the stack file
#       exists (`docker secret ls`); every ghcr.io/${REPO}/<name>:${TAG} image of the stack file is present locally
#       (the deploy job pulls them first). Exits 1 with the list of what is missing.
# post: waits until every service of the stack has its desired replicas, no update is in progress or rolled back,
#       no task is unhealthy or still starting its healthcheck, and every HTTP service answers /health/ready with
#       200 from inside each of its running containers (every replica, NFR-044). Exits 1 after POST_TIMEOUT_SECONDS with the services that are not ready.
#
# Settings (environment): STACK_FILE (deploy/stack/dev.yml), STACK_NAME (metro), POST_TIMEOUT_SECONDS (300),
# ENV_LABEL (Dev; promote-prod.yml sets Prod, the prod stack uses the same secrets and images as dev.yml).
# Offline check without a Swarm (used to demonstrate the report): CHECK_SECRET_NAMES_FILE (one existing secret
# name per line) and CHECK_PRESENT_IMAGES_FILE (one present image reference per line) replace the docker queries.
set -euo pipefail

STACK_FILE="${STACK_FILE:-deploy/stack/dev.yml}"
STACK_NAME="${STACK_NAME:-metro}"
ENV_LABEL="${ENV_LABEL:-Dev}" # "Prod" when promote-prod.yml runs this against the prod Swarm
POST_TIMEOUT_SECONDS="${POST_TIMEOUT_SECONDS:-300}"
# Services that serve HTTP on port 8000 inside the container and expose /health/ready.
HTTP_SERVICES=(core-backend ticketing-service notification-service occupancy-service payment-sim)
WEB_SERVICE=web

die() {
  echo "ERROR: $*" >&2
  exit 2
}

# Top-level `secrets:` block of the stack file: the names of the external secrets.
stack_secret_names() {
  awk '
    /^secrets:/ { in_block = 1; next }
    /^[^[:space:]#]/ { in_block = 0 }
    in_block && /^  [A-Za-z0-9_.-]+:/ { name = $1; sub(/:$/, "", name); print name }
  ' "$STACK_FILE" | sort -u
}

# Application images: ghcr.io/${REPO}/<name>:${TAG} lines of the stack file.
stack_image_names() {
  grep -oE 'image: ghcr\.io/\$\{REPO\}/[a-z0-9-]+:\$\{TAG\}' "$STACK_FILE" |
    sed -E 's#image: ghcr\.io/\$\{REPO\}/([a-z0-9-]+):\$\{TAG\}#\1#' | sort -u
}

existing_secret_names() {
  if [[ -n "${CHECK_SECRET_NAMES_FILE:-}" ]]; then
    sort -u "$CHECK_SECRET_NAMES_FILE"
  else
    # Fails when this node is not a Swarm manager (already reported): then no secret counts as present.
    { docker secret ls --format '{{.Name}}' 2>/dev/null || true; } | sort -u
  fi
}

image_present() {
  if [[ -n "${CHECK_PRESENT_IMAGES_FILE:-}" ]]; then
    grep -qxF -- "$1" "$CHECK_PRESENT_IMAGES_FILE"
  else
    docker image inspect "$1" >/dev/null 2>&1
  fi
}

pre_deploy() {
  local missing=() name ref
  [[ -f "$STACK_FILE" ]] || die "stack file not found: $STACK_FILE"

  echo "== Required settings"
  for name in REPO TAG; do
    if [[ -n "${!name:-}" ]]; then
      echo "ok       setting $name is set"
    else
      echo "MISSING  setting $name"
      missing+=("setting $name")
    fi
  done
  if [[ -n "${REPO:-}" && "$REPO" != "${REPO,,}" ]]; then
    echo "MISSING  setting REPO must be lowercase for ghcr.io"
    missing+=("setting REPO (lowercase)")
  fi

  if [[ -z "${CHECK_SECRET_NAMES_FILE:-}" ]]; then
    echo "== Swarm"
    if [[ "$(docker info --format '{{.Swarm.LocalNodeState}} {{.Swarm.ControlAvailable}}' 2>/dev/null)" == "active true" ]]; then
      echo "ok       this node is an active Swarm manager"
    else
      echo "MISSING  active Swarm manager (run on the VM after the one-time docker swarm init)"
      missing+=("swarm manager")
    fi
  fi

  echo "== External secrets named in $STACK_FILE (names only)"
  local existing
  existing="$(existing_secret_names)"
  while IFS= read -r name; do
    [[ -z "$name" ]] && continue
    if grep -qxF -- "$name" <<<"$existing"; then
      echo "ok       secret $name"
    else
      echo "MISSING  secret $name"
      missing+=("secret $name")
    fi
  done < <(stack_secret_names)

  echo "== Application images for TAG"
  if [[ -n "${REPO:-}" && -n "${TAG:-}" ]]; then
    while IFS= read -r name; do
      ref="ghcr.io/${REPO}/${name}:${TAG}"
      if image_present "$ref"; then
        echo "ok       image $ref"
      else
        echo "MISSING  image $ref"
        missing+=("image $ref")
      fi
    done < <(stack_image_names)
  else
    echo "skipped  (REPO and TAG are required to name the images)"
  fi

  if ((${#missing[@]})); then
    echo
    echo "${ENV_LABEL} environment check FAILED: ${#missing[@]} missing item(s):"
    printf '  - %s\n' "${missing[@]}"
    echo "Create missing secrets once on the VM as described in docs/deploy/dev-environment.md (dev) or docs/deploy/production-promotion.md (prod)."
    return 1
  fi
  echo
  echo "${ENV_LABEL} environment check passed."
}

# Status of /health/ready from inside one container.
container_ready_status() {
  local service="$1" container="$2"
  if [[ "$service" == "$WEB_SERVICE" ]]; then
    docker exec "$container" wget -q -O /dev/null http://127.0.0.1:8080/health/ready >/dev/null 2>&1 &&
      echo 200 || echo failed
  else
    docker exec "$container" python -c \
      "import urllib.request as u; print(u.urlopen('http://localhost:8000/health/ready', timeout=5).status)" \
      2>/dev/null || echo failed
  fi
}

# Status of /health/ready from inside every running container of the service ("none" when no container runs yet).
# With several replicas (NFR-044), 200 only when every instance answers 200; otherwise the first other status and
# how many instances gave it, for example "failed (1 of 2 instances)".
ready_status() {
  local service="$1" container status bad="" bad_count=0 total=0
  while read -r container; do
    [[ -z "$container" ]] && continue
    total=$((total + 1))
    status="$(container_ready_status "$service" "$container")"
    if [[ "$status" != "200" ]]; then
      bad_count=$((bad_count + 1))
      [[ -z "$bad" ]] && bad="$status"
    fi
  done < <(docker ps -q --filter "label=com.docker.swarm.service.name=${STACK_NAME}_${service}")
  if ((total == 0)); then
    echo none
  elif ((bad_count == 0)); then
    echo 200
  elif ((total == 1)); then
    echo "$bad"
  else
    echo "$bad ($bad_count of $total instances)"
  fi
}

# One line per service that is not ready yet; empty output means everything is ready.
not_ready_report() {
  local name replicas running desired state health service
  while read -r name replicas; do
    running="${replicas%%/*}"
    desired="${replicas#*/}"
    desired="${desired%% *}"
    if [[ "$running" != "$desired" || "$desired" == "0" ]]; then
      echo "$name: replicas $running/$desired"
      continue
    fi
    state="$(docker service inspect --format '{{if .UpdateStatus}}{{.UpdateStatus.State}}{{end}}' "$name")"
    case "$state" in
      updating | rollback_started | paused | rollback_paused) echo "$name: update $state" ;;
      rollback_completed) echo "$name: update rolled back" ;;
    esac
  done < <(docker service ls --filter "label=com.docker.stack.namespace=${STACK_NAME}" --format '{{.Name}} {{.Replicas}}')

  while read -r name health; do
    case "$health" in
      *"(unhealthy)"* | *"(health: starting)"*) echo "$name: container ${health##*(}" ;;
    esac
  done < <(docker ps --filter "label=com.docker.stack.namespace=${STACK_NAME}" \
    --format '{{.Label "com.docker.swarm.service.name"}} {{.Status}}')

  for service in "${HTTP_SERVICES[@]}" "$WEB_SERVICE"; do
    health="$(ready_status "$service")"
    [[ "$health" == "200" ]] || echo "${STACK_NAME}_${service}: /health/ready $health"
  done
}

post_deploy() {
  local deadline report line
  deadline=$((SECONDS + POST_TIMEOUT_SECONDS))
  echo "== Waiting up to ${POST_TIMEOUT_SECONDS}s for stack ${STACK_NAME}: replicas, updates, health, readiness"
  while :; do
    report="$(not_ready_report)"
    if [[ -z "$report" ]]; then
      docker service ls --filter "label=com.docker.stack.namespace=${STACK_NAME}" --format 'ok       {{.Name}} {{.Replicas}}'
      echo "Every service of ${STACK_NAME} is running, healthy and ready."
      return 0
    fi
    if ((SECONDS >= deadline)); then
      echo "${ENV_LABEL} environment post-deploy check FAILED after ${POST_TIMEOUT_SECONDS}s. Not ready:"
      while IFS= read -r line; do echo "  - $line"; done <<<"$report"
      return 1
    fi
    sleep 5
  done
}

case "${1:-}" in
  pre) pre_deploy ;;
  post) post_deploy ;;
  *) die "usage: $0 pre|post" ;;
esac
