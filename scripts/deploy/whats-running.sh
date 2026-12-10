#!/usr/bin/env bash
# NFR-094: what is running, and does it agree? Per service: image digest -> OCI revision label -> /health/version
# revision -> commit subject (when run in a git checkout) -> CI run URL. Flags mismatches:
#   - application services running different revisions;
#   - an image's revision label differing from the revision the service reports at /health/version;
#   - with --expect <sha>: any application service not on that revision.
# Infrastructure images (databases, broker) carry no revision and are listed without a check.
#
#   bash scripts/deploy/whats-running.sh --stack metro
#   bash scripts/deploy/whats-running.sh --project metro-local --expect "$(git rev-parse HEAD)"
#
# Exit 0 when everything agrees, 2 on a mismatch, 1 on a usage error. Read-only; no secret is read.
set -euo pipefail

# shellcheck source-path=SCRIPTDIR source=lib-runtime.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib-runtime.sh"

EXPECT=""

usage() {
  sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while (($#)); do
  case "$1" in
    --stack) STACK="${2:?}"; shift 2 ;;
    --project) PROJECT="${2:?}"; shift 2 ;;
    --expect) EXPECT="${2:?}"; shift 2 ;;
    -h | --help) usage 0 ;;
    *) printf 'unknown argument: %s\n' "$1" >&2; usage 2 ;;
  esac
done
require_target

in_checkout=0
git rev-parse --is-inside-work-tree >/dev/null 2>&1 && in_checkout=1

subject_of() {
  [[ "$1" =~ ^[0-9a-f]{7,40}$ ]] || return 0
  ((in_checkout)) || { printf '(not in a checkout)'; return 0; }
  local subject
  subject="$(git log -1 --format=%s "$1" 2>/dev/null)" || { printf '(commit not in this checkout)'; return 0; }
  printf '%s' "${subject#"${subject%%[![:space:]]*}"}"
}

problems=()
declare -A revisions=()
printf 'What is running in %s\n\n' "$(target_label)"
printf '%-24s %-14s %-14s %-14s %-48s %s\n' SERVICE DIGEST LABEL-REV VERSION-REV COMMIT "CI RUN"
while read -r service; do
  container="$(container_of "$service")"
  if [[ -z "$container" ]]; then
    printf '%-24s %s\n' "$service" "(no running container)"
    continue
  fi
  image_id="$(image_id_of "$container")"
  digest="$(repo_digest_of "$image_id")"
  label="$(image_label "$image_id" org.opencontainers.image.revision)"
  source="$(image_label "$image_id" org.opencontainers.image.source)"
  answer="$(version_answer "$container")"
  reported="$(json_field "$answer" revision)"
  run_id="$(json_field "$answer" runId)"
  revision="${label:-$reported}"
  [[ "$revision" == unknown ]] && revision="${reported:-unknown}"
  run_url="-"
  if [[ "$run_id" =~ ^[0-9]+$ && -n "$source" ]]; then run_url="$source/actions/runs/$run_id"; fi
  printf '%-24s %-14s %-14s %-14s %-48.48s %s\n' "$service" "$(short "${digest#*@sha256:}")" "$(short "$label")" \
    "$(short "$reported")" "$(subject_of "$revision")" "$run_url"

  # Application services: those whose image carries a revision label or that answer /health/version.
  [[ -n "$label" || -n "$answer" ]] || continue
  if [[ "$revision" == unknown || -z "$revision" ]]; then
    problems+=("$service: revision unknown (image built without GIT_SHA)")
    continue
  fi
  revisions["$revision"]+="$service "
  if [[ -n "$label" && -n "$reported" && "$label" != unknown && "$reported" != unknown && "$label" != "$reported" ]]; then
    problems+=("$service: image label revision $label != /health/version revision $reported")
  fi
  if [[ -n "$EXPECT" && "$revision" != "$EXPECT" ]]; then
    problems+=("$service: running $revision, expected $EXPECT")
  fi
done < <(list_services)

if ((${#revisions[@]} > 1)); then
  for rev in "${!revisions[@]}"; do problems+=("revision $rev runs on: ${revisions[$rev]}"); done
  problems+=("services run ${#revisions[@]} different revisions")
fi

printf '\n'
if ((${#problems[@]})); then
  printf 'MISMATCH:\n'
  printf '  - %s\n' "${problems[@]}"
  exit 2
fi
printf 'OK: %d revision(s) across the application services: %s\n' "${#revisions[@]}" "${!revisions[*]}"
