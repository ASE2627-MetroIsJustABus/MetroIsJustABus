#!/usr/bin/env bash
# NFR-073 (MET-128): last known good deployment and manual rollback to it.
# Spec: .ai/sdd/specs/deployment-smoke-rollback/; procedure: docs/deploy/smoke-checks-and-rollback.md.
#
#   bash scripts/deploy/rollback.sh record            # pipeline, right after a passed smoke check (REPO, TAG)
#   bash scripts/deploy/rollback.sh rollback [<out>]  # operator, on the environment's host
#   bash scripts/deploy/rollback.sh show              # last known good and history
#
# record:   every application service of the stack runs ghcr.io/${REPO}/<image>:${TAG}; stores TAG as the last
#           known good with the image id of every application image and a copy of STACK_FILES. Exits 1 and changes
#           nothing otherwise.
# rollback: redeploys the last known good with its recorded stack files and images (image ids checked first, a
#           missing image is pulled), without migrations; then the post-deploy check and smoke_check.py against
#           that revision. Writes <out>/rollback.txt and <out>/smoke.json. Exits 1 if anything fails; exits 1
#           before deploying when there is no record, an image does not match or a stack variable is unset.
#
# Settings: STACK_NAME (metro), STACK_FILES ("deploy/stack/dev.yml"; prod adds deploy/stack/prod.override.yml),
# DEPLOY_STATE_DIR ($HOME/.metro-deploy/<STACK_NAME>), RUN_URL (recorded), ROLLBACK_POST_CHECK (command, default
# check-dev-environment.sh post), SMOKE_HOST / SMOKE_PORTS / SMOKE_ATTEMPTS / SMOKE_INTERVAL (smoke_check.py).
# Prints image references and ids only, never secret values.
set -euo pipefail
export MSYS_NO_PATHCONV=1

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STACK_NAME="${STACK_NAME:-metro}"
STACK_FILES="${STACK_FILES:-deploy/stack/dev.yml}"
DEPLOY_STATE_DIR="${DEPLOY_STATE_DIR:-${HOME}/.metro-deploy/${STACK_NAME}}"
ROLLBACK_POST_CHECK="${ROLLBACK_POST_CHECK:-bash ${HERE}/check-dev-environment.sh post}"
LKG="${DEPLOY_STATE_DIR}/last-known-good"
HISTORY="${DEPLOY_STATE_DIR}/history.log"

die() {
  echo "ERROR: $*" >&2
  exit 2
}

fail() {
  echo "FAILED: $*" >&2
  exit 1
}

utc() { date -u +%Y-%m-%dT%H:%M:%SZ; }

history() { mkdir -p "$DEPLOY_STATE_DIR" && printf '%s %s\n' "$(utc)" "$*" >>"$HISTORY"; }

# `<service> <image name>` for every service of a stack file that runs ghcr.io/${REPO}/<name>:${TAG}.
stack_app_services() {
  awk '
    /^services:/ { in_block = 1; next }
    /^[^[:space:]#]/ { in_block = 0 }
    in_block && /^  [A-Za-z0-9_.-]+:[[:space:]]*$/ { service = $1; sub(/:$/, "", service) }
    in_block && /^    image: ghcr\.io\/\$\{REPO\}\/[a-z0-9-]+:\$\{TAG\}[[:space:]]*$/ {
      image = $2; sub(/^ghcr\.io\/\$\{REPO\}\//, "", image); sub(/:\$\{TAG\}$/, "", image)
      print service, image
    }
  ' "$1"
}

# Image the Swarm service is configured with, without a pinned digest; empty when the service does not exist.
service_image() {
  local image
  image="$(docker service inspect --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}' "${STACK_NAME}_$1" 2>/dev/null)" ||
    return 0
  printf '%s' "${image%@sha256:*}"
}

image_id() { docker image inspect --format '{{.Id}}' "$1" 2>/dev/null; }

record() {
  local name file first svc img want got i=0 tmp final ref id
  for name in REPO TAG; do
    [[ -n "${!name:-}" ]] || die "setting $name is required"
  done
  [[ "$REPO" == "${REPO,,}" ]] || die "setting REPO must be lowercase for ghcr.io"
  [[ "$TAG" =~ ^[0-9a-f]{7,40}$ ]] || die "TAG must be a git SHA"
  read -r -a files <<<"$STACK_FILES"
  ((${#files[@]})) || die "STACK_FILES is empty"
  for file in "${files[@]}"; do
    [[ -f "$file" ]] || die "stack file not found: $file"
  done
  first="${files[0]}"

  echo "== Recording ${TAG} as the last known good of stack ${STACK_NAME}"
  local -a wrong=() images=()
  while read -r svc img; do
    want="ghcr.io/${REPO}/${img}:${TAG}"
    got="$(service_image "$svc")"
    if [[ "$got" != "$want" ]]; then
      wrong+=("${STACK_NAME}_${svc} runs ${got:-nothing}, expected ${want}")
    fi
    images+=("$want")
  done < <(stack_app_services "$first")
  ((${#images[@]})) || die "no application service found in $first"
  if ((${#wrong[@]})); then
    printf '  - %s\n' "${wrong[@]}"
    fail "the stack does not run ${TAG}; the last known good is unchanged"
  fi

  mkdir -p "${DEPLOY_STATE_DIR}/known-good"
  tmp="$(mktemp -d "${DEPLOY_STATE_DIR}/known-good/.tmp-XXXXXX")"
  trap 'rm -rf "$tmp"; rmdir "${DEPLOY_STATE_DIR}/.release-lock"' EXIT
  mkdir "$tmp/stack"
  for ref in $(printf '%s\n' "${images[@]}" | sort -u); do
    id="$(image_id "$ref")" || fail "image not present: $ref; the last known good is unchanged"
    printf '%s %s\n' "$ref" "$id" >>"$tmp/images.txt"
  done
  for file in "${files[@]}"; do
    i=$((i + 1))
    cp "$file" "$tmp/stack/${i}-$(basename "$file")"
  done
  {
    echo "commit ${TAG}"
    echo "repo ${REPO}"
    echo "stack ${STACK_NAME}"
    echo "stack_files ${STACK_FILES}"
    echo "recorded_at $(utc)"
    echo "run ${RUN_URL:-unknown}"
  } >"$tmp/record.txt"

  final="${DEPLOY_STATE_DIR}/known-good/${TAG}"
  rm -rf "$final"
  mv "$tmp" "$final"
  trap 'rmdir "${DEPLOY_STATE_DIR}/.release-lock"' EXIT
  printf '%s\n' "$TAG" >"${LKG}.tmp"
  mv "${LKG}.tmp" "$LKG"
  history "recorded ${TAG} run=${RUN_URL:-unknown}"
  cat "$final/images.txt"
  echo "Last known good of ${STACK_NAME}: ${TAG} (${final})"
}

rollback() {
  local out="${1:-./rollback-$(date -u +%Y%m%dT%H%M%SZ)}" tag dir repo ref id got name svc img
  local deploy_rc="not run" post_rc="not run" smoke_rc="not run" result=fail
  [[ -s "$LKG" ]] || fail "no last known good recorded in ${DEPLOY_STATE_DIR}; nothing changed"
  tag="$(tr -d '[:space:]' <"$LKG")"
  dir="${DEPLOY_STATE_DIR}/known-good/${tag}"
  [[ -s "$dir/images.txt" && -d "$dir/stack" ]] || fail "record of ${tag} is incomplete (${dir}); nothing changed"
  repo="$(awk '$1 == "repo" { print $2 }' "$dir/record.txt")"
  mkdir -p "$out"
  local report="$out/rollback.txt" started
  started="$(utc)"
  local -a stack_files=("$dir"/stack/*)

  echo "== Rollback of stack ${STACK_NAME} to the last known good ${tag}"
  {
    echo "rollback of stack ${STACK_NAME}"
    echo "started ${started}"
    while read -r svc img; do
      echo "from ${STACK_NAME}_${svc} $(service_image "$svc" || true)"
    done < <(stack_app_services "${stack_files[0]}")
    echo "to ${tag}"
  } >"$report"

  local -a problems=()
  while read -r ref id; do
    if ! got="$(image_id "$ref")"; then
      echo "pull     $ref (not present on this host)"
      docker pull "$ref" >/dev/null 2>&1 || true
      got="$(image_id "$ref")" || got=""
    fi
    if [[ "$got" == "$id" ]]; then
      echo "ok       $ref $id"
    else
      problems+=("$ref: image id ${got:-missing}, recorded ${id}")
    fi
  done <"$dir/images.txt"
  for name in $(grep -ohE '\$\{[A-Za-z_][A-Za-z0-9_]*\}' "${stack_files[@]}" | tr -d '${}' | sort -u); do
    [[ "$name" == REPO || "$name" == TAG || -n "${!name:-}" ]] || problems+=("stack variable ${name} is not set")
  done
  if ((${#problems[@]})); then
    printf '  - %s\n' "${problems[@]}" | tee -a "$report"
    echo "result fail (refused before deploying, nothing changed)" >>"$report"
    history "rollback-refused ${tag} out=${out}"
    fail "rollback to ${tag} refused; nothing changed"
  fi
  echo "images verified" >>"$report"

  local -a deploy_args=(stack deploy --resolve-image never)
  for f in "${stack_files[@]}"; do deploy_args+=(-c "$f"); done
  deploy_args+=("$STACK_NAME")
  # No migration step: schemas are expand/contract, the older images work on the newer schema (NFR-098 record).
  deploy_rc=0
  REPO="$repo" TAG="$tag" docker "${deploy_args[@]}" || deploy_rc=$?
  echo "deploy exit ${deploy_rc}" >>"$report"
  if ((deploy_rc == 0)); then
    post_rc=0
    bash -c "$ROLLBACK_POST_CHECK" || post_rc=$?
    smoke_rc=0
    python3 "${HERE}/smoke_check.py" --expected-revision "$tag" --out "$out/smoke.json" || smoke_rc=$?
  fi
  [[ "$deploy_rc" == 0 && "$post_rc" == 0 && "$smoke_rc" == 0 ]] && result=pass
  {
    echo "post-deploy check exit ${post_rc}"
    echo "smoke check exit ${smoke_rc}"
    echo "finished $(utc)"
    echo "result ${result}"
  } >>"$report"
  if [[ "$result" == pass ]]; then
    history "rollback ${tag} pass out=${out}"
    echo "Rollback of ${STACK_NAME} to ${tag} passed its checks. Record: ${report}"
  else
    history "rollback-failed ${tag} deploy=${deploy_rc} post=${post_rc} smoke=${smoke_rc} out=${out}"
    fail "rollback of ${STACK_NAME} to ${tag}: deploy ${deploy_rc}, post-deploy check ${post_rc}, smoke check ${smoke_rc}. Record: ${report}"
  fi
}

show() {
  if [[ -s "$LKG" ]]; then
    echo "Last known good of ${STACK_NAME}: $(cat "$LKG")"
    cat "${DEPLOY_STATE_DIR}/known-good/$(tr -d '[:space:]' <"$LKG")/record.txt"
  else
    echo "No last known good recorded in ${DEPLOY_STATE_DIR}."
  fi
  if [[ -f "$HISTORY" ]]; then
    echo "History:"
    cat "$HISTORY"
  fi
}

# MET-148: coordinator-managed releases use the same lock and accepted artifact record.
# The older metadata is never silently imported as a verified release.
if [[ -f "${DEPLOY_STATE_DIR}/accepted-release.json" ]]; then
  case "${1:-}" in
    record) exec python3 "${HERE}/recover_release.py" verify --stack "$STACK_NAME" --revision "${TAG:-}" ;;
    rollback) exec python3 "${HERE}/recover_release.py" recover --stack "$STACK_NAME" ;;
  esac
fi
# Protect legacy manual operations from a concurrent coordinator/bootstrap on this host.
if [[ "${1:-}" == record || "${1:-}" == rollback ]]; then
  mkdir -p "$DEPLOY_STATE_DIR"
  mkdir "${DEPLOY_STATE_DIR}/.release-lock" 2>/dev/null || die "release locked; inspect active/abandoned attempt"
  trap 'rmdir "${DEPLOY_STATE_DIR}/.release-lock"' EXIT
  # A coordinator may have accepted between the initial probe and acquiring this lock.
  if [[ -f "${DEPLOY_STATE_DIR}/accepted-release.json" ]]; then
    rmdir "${DEPLOY_STATE_DIR}/.release-lock"
    trap - EXIT
    case "${1:-}" in
      record) exec python3 "${HERE}/recover_release.py" verify --stack "$STACK_NAME" --revision "${TAG:-}" ;;
      rollback) exec python3 "${HERE}/recover_release.py" recover --stack "$STACK_NAME" ;;
    esac
  fi
fi

case "${1:-}" in
  record) record ;;
  rollback) rollback "${2:-}" ;;
  show) show ;;
  *) die "usage: $0 record|rollback [<out dir>]|show" ;;
esac
