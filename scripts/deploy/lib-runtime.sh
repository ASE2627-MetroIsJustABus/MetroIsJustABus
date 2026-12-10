# shellcheck shell=bash
# Shared helpers for record-deployment.sh and whats-running.sh (NFR-094). Sourced, not executed.
#
# Containers are found by label, so the same scripts work on
#   - a Swarm stack (deploy/stack/dev.yml):  --stack <name>,   service <name>_<service>
#   - a local Docker Compose project:         --project <name>, labels com.docker.compose.project/service
# Only image metadata (reference, id, repo digests, OCI labels) and the public version endpoints are read:
# /health/version on port 8000 (Python services) or /version.json on port 8080 (web). No secret is read.

# Git Bash on Windows rewrites arguments that look like POSIX paths before docker.exe sees them.
export MSYS_NO_PATHCONV=1

# Set by the sourcing script's argument parsing.
# shellcheck disable=SC2034
STACK="" PROJECT=""

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

require_target() {
  [[ -n "$STACK" || -n "$PROJECT" ]] || die "give --stack <swarm stack> or --project <compose project>"
  [[ -z "$STACK" || -z "$PROJECT" ]] || die "give only one of --stack and --project"
  command -v docker >/dev/null || die "docker is not on PATH"
}

target_label() {
  if [[ -n "$STACK" ]]; then printf 'swarm stack %s' "$STACK"; else printf 'compose project %s' "$PROJECT"; fi
}

# Service names of the target, sorted.
list_services() {
  if [[ -n "$STACK" ]]; then
    docker stack services "$STACK" --format '{{.Name}}' | sed "s/^${STACK}_//" | sort
  else
    docker ps --filter "label=com.docker.compose.project=${PROJECT}" \
      --format '{{.Label "com.docker.compose.service"}}' | sort -u
  fi
}

# Id of one running container of a service, or nothing.
container_of() {
  local -a filters
  if [[ -n "$STACK" ]]; then
    filters=(--filter "label=com.docker.swarm.service.name=${STACK}_$1")
  else
    filters=(--filter "label=com.docker.compose.project=${PROJECT}" --filter "label=com.docker.compose.service=$1")
  fi
  docker ps -q --filter status=running "${filters[@]}" | head -n 1
}

# Image reference the service is configured with (the deployed tag).
configured_image() {
  local service="$1" container="$2"
  if [[ -n "$STACK" ]]; then
    docker service inspect --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}' "${STACK}_${service}" 2>/dev/null
  elif [[ -n "$container" ]]; then
    docker inspect --format '{{.Config.Image}}' "$container" 2>/dev/null
  fi
}

image_id_of() { docker inspect --format '{{.Image}}' "$1" 2>/dev/null; }

# First registry digest (repo@sha256:...) of a local image, or nothing (locally built images have none).
repo_digest_of() {
  docker image inspect --format '{{range .RepoDigests}}{{.}}{{"\n"}}{{end}}' "$1" 2>/dev/null | head -n 1
}

# An OCI label of a local image, or nothing.
image_label() {
  local value
  value="$(docker image inspect --format "{{index .Config.Labels \"$2\"}}" "$1" 2>/dev/null)"
  [[ "$value" == "<no value>" ]] && value=""
  printf '%s' "$value"
}

# The container's own answer: /health/version (Python services) or /version.json (web); nothing when it has none.
version_answer() {
  local container="$1" out=""
  out="$(docker exec "$container" python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health/version', timeout=3).read().decode())" 2>/dev/null)" ||
    out="$(docker exec "$container" wget -q -T 3 -O - http://127.0.0.1:8080/version.json 2>/dev/null)" || out=""
  out="$(printf '%s' "$out" | tr -d '\r\n')"
  # Only a flat JSON object with a revision field is accepted as an answer.
  local pattern='^\{.*"revision"[[:space:]]*:[[:space:]]*"[^"]*".*\}$'
  if [[ "$out" =~ $pattern ]]; then printf '%s' "$out"; fi
}

# Value of a string field in a flat JSON object, or nothing.
json_field() {
  local pattern="\"$2\"[[:space:]]*:[[:space:]]*\"([^\"]*)\""
  if [[ "$1" =~ $pattern ]]; then printf '%s' "${BASH_REMATCH[1]}"; fi
}

json_str() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/ }"
  s="${s//$'\r'/}"
  s="${s//$'\t'/ }"
  printf '"%s"' "$s"
}

# json_str, or null for an empty value.
json_or_null() { if [[ -n "$1" ]]; then json_str "$1"; else printf 'null'; fi; }

short() { if [[ ${#1} -gt 12 ]]; then printf '%s' "${1:0:12}"; else printf '%s' "${1:--}"; fi; }
