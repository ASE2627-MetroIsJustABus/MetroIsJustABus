#!/usr/bin/env bash
# Promotion checks for NFR-093 (MET-141): the image digests that move from dev to production, and a smoke check
# through the published ports. Prints image names and digests only, never secret values.
#
#   bash scripts/deploy/promotion-check.sh record   # dev, after deploy: dev runs TAG; write MANIFEST
#   bash scripts/deploy/promotion-check.sh verify   # prod, after pull: local digests equal MANIFEST
#   bash scripts/deploy/promotion-check.sh smoke    # dev and prod: every SMOKE_URLS answers 2xx
#
# record: every service of STACK_FILE whose image is ghcr.io/${REPO}/<name>:${TAG} runs in STACK_NAME with exactly
#         that image, and each image has a registry digest. Writes MANIFEST (`repo`, `tag`, `image <name> <digest>`).
#         Exits 1 without writing it when a service runs another version (for example after a Swarm rollback).
# verify: MANIFEST exists, is for REPO and TAG, and every application image pulled here has the digest recorded
#         on dev: the same artefact, not rebuilt or re-tagged (NFR-091, NFR-094). Exits 1 otherwise.
# smoke:  each URL of SMOKE_URLS answers 2xx within SMOKE_ATTEMPTS tries, 5 s apart. Exits 1 with the failures.
#
# Settings: REPO, TAG (required for record/verify), STACK_FILE (deploy/stack/dev.yml), STACK_NAME (metro),
# MANIFEST (promotion-manifest.txt), SMOKE_URLS (web 8080 and the APIs 8000-8003 on 127.0.0.1), SMOKE_ATTEMPTS (6).
# Offline mode without a Docker daemon (tests): CHECK_SERVICE_IMAGES_FILE (`<swarm service> <image>` per line) and
# CHECK_IMAGE_DIGESTS_FILE (`<image ref> <repo digest>` per line) replace the docker queries.
set -euo pipefail

STACK_FILE="${STACK_FILE:-deploy/stack/dev.yml}"
STACK_NAME="${STACK_NAME:-metro}"
MANIFEST="${MANIFEST:-promotion-manifest.txt}"
SMOKE_URLS="${SMOKE_URLS:-http://127.0.0.1:8080/health/ready http://127.0.0.1:8000/health/ready http://127.0.0.1:8001/health/ready http://127.0.0.1:8002/health/ready http://127.0.0.1:8003/health/ready}"
SMOKE_ATTEMPTS="${SMOKE_ATTEMPTS:-6}"

die() {
  echo "ERROR: $*" >&2
  exit 2
}

require_settings() {
  local name
  for name in REPO TAG; do
    [[ -n "${!name:-}" ]] || die "setting $name is required"
  done
  [[ "$REPO" == "${REPO,,}" ]] || die "setting REPO must be lowercase for ghcr.io"
  [[ -f "$STACK_FILE" ]] || die "stack file not found: $STACK_FILE"
}

# `<service> <image name>` for every service of the stack file that runs ghcr.io/${REPO}/<name>:${TAG}.
stack_app_services() {
  awk '
    /^services:/ { in_block = 1; next }
    /^[^[:space:]#]/ { in_block = 0 }
    in_block && /^  [A-Za-z0-9_.-]+:[[:space:]]*$/ { service = $1; sub(/:$/, "", service) }
    in_block && /^    image: ghcr\.io\/\$\{REPO\}\/[a-z0-9-]+:\$\{TAG\}[[:space:]]*$/ {
      image = $2; sub(/^ghcr\.io\/\$\{REPO\}\//, "", image); sub(/:\$\{TAG\}$/, "", image)
      print service, image
    }
  ' "$STACK_FILE"
}

stack_image_names() { stack_app_services | awk '{ print $2 }' | sort -u; }

# Image the Swarm service is specified to run, without a pinned @sha256 suffix ("none" when absent).
service_image() {
  local swarm_service="${STACK_NAME}_$1" image
  if [[ -n "${CHECK_SERVICE_IMAGES_FILE:-}" ]]; then
    image="$(awk -v s="$swarm_service" '$1 == s { print $2; exit }' "$CHECK_SERVICE_IMAGES_FILE")"
  else
    image="$(docker service inspect --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}' "$swarm_service" \
      2>/dev/null || true)"
  fi
  image="${image%%@*}"
  echo "${image:-none}"
}

# Registry digest (ghcr.io/<repo>/<name>@sha256:...) of a locally present image reference ("" when unknown).
image_digest() {
  local ref="$1" repo_name="${1%:*}"
  if [[ -n "${CHECK_IMAGE_DIGESTS_FILE:-}" ]]; then
    awk -v r="$ref" '$1 == r { print $2; exit }' "$CHECK_IMAGE_DIGESTS_FILE"
  else
    { docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$ref" 2>/dev/null || true; } |
      grep -m1 -F "${repo_name}@" || true
  fi
}

record() {
  require_settings
  local problems=() service name actual expected digest lines=()
  echo "== Services of ${STACK_NAME} run ghcr.io/${REPO}/<name>:${TAG}"
  while read -r service name; do
    expected="ghcr.io/${REPO}/${name}:${TAG}"
    actual="$(service_image "$service")"
    if [[ "$actual" == "$expected" ]]; then
      echo "ok       ${STACK_NAME}_${service}"
    else
      echo "MISMATCH ${STACK_NAME}_${service} runs ${actual}, expected ${expected}"
      problems+=("${STACK_NAME}_${service} runs ${actual}")
    fi
  done < <(stack_app_services)

  echo "== Registry digests"
  while read -r name; do
    digest="$(image_digest "ghcr.io/${REPO}/${name}:${TAG}")"
    if [[ -n "$digest" ]]; then
      echo "ok       ${name} ${digest}"
      lines+=("image ${name} ${digest}")
    else
      echo "MISSING  digest of ghcr.io/${REPO}/${name}:${TAG}"
      problems+=("no digest for ${name}")
    fi
  done < <(stack_image_names)

  if ((${#problems[@]})); then
    echo
    echo "Dev verification FAILED, nothing recorded for promotion:"
    printf '  - %s\n' "${problems[@]}"
    return 1
  fi
  {
    echo "# Promotion manifest (NFR-093): images dev runs for this commit"
    echo "repo ${REPO}"
    echo "tag ${TAG}"
    printf '%s\n' "${lines[@]}"
  } >"$MANIFEST"
  echo
  echo "Dev runs ${TAG}; manifest written to ${MANIFEST}."
}

verify() {
  require_settings
  if [[ ! -f "$MANIFEST" ]]; then
    echo "Promotion verification FAILED: manifest not found: ${MANIFEST}"
    return 1
  fi
  local problems=() name recorded local_digest m_repo m_tag
  m_repo="$(awk '$1 == "repo" { print $2; exit }' "$MANIFEST")"
  m_tag="$(awk '$1 == "tag" { print $2; exit }' "$MANIFEST")"
  [[ "$m_repo" == "$REPO" ]] || problems+=("manifest is for repo ${m_repo:-none}, not ${REPO}")
  [[ "$m_tag" == "$TAG" ]] || problems+=("manifest is for tag ${m_tag:-none}, not ${TAG}")

  echo "== Pulled images against the dev manifest"
  while read -r name; do
    recorded="$(awk -v n="$name" '$1 == "image" && $2 == n { print $3; exit }' "$MANIFEST")"
    local_digest="$(image_digest "ghcr.io/${REPO}/${name}:${TAG}")"
    if [[ -z "$recorded" ]]; then
      echo "MISSING  ${name} is not in the manifest"
      problems+=("${name} not recorded on dev")
    elif [[ "$local_digest" != "$recorded" ]]; then
      echo "MISMATCH ${name}: dev ${recorded}, here ${local_digest:-none}"
      problems+=("${name} digest differs from dev")
    else
      echo "ok       ${name} ${recorded}"
    fi
  done < <(stack_image_names)

  if ((${#problems[@]})); then
    echo
    echo "Promotion verification FAILED:"
    printf '  - %s\n' "${problems[@]}"
    return 1
  fi
  echo
  echo "Promoting the same images as dev for ${TAG}."
}

smoke() {
  local url attempt failed=()
  echo "== Smoke check through the published ports"
  for url in $SMOKE_URLS; do
    for ((attempt = 1; attempt <= SMOKE_ATTEMPTS; attempt++)); do
      if curl -fsS -o /dev/null --max-time 5 "$url"; then
        echo "ok       $url"
        continue 2
      fi
      ((attempt < SMOKE_ATTEMPTS)) && sleep 5
    done
    echo "FAILED   $url"
    failed+=("$url")
  done
  if ((${#failed[@]})); then
    echo "Smoke check FAILED: ${#failed[@]} URL(s) did not answer 2xx."
    return 1
  fi
  echo "Smoke check passed."
}

case "${1:-}" in
  record) record ;;
  verify) verify ;;
  smoke) smoke ;;
  *) die "usage: $0 record|verify|smoke" ;;
esac
