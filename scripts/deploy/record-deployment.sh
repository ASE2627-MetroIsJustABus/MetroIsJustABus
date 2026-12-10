#!/usr/bin/env bash
# NFR-094: record what a deployment is running, per service: image reference, image id and registry digest, OCI
# revision label, the /health/version answer, plus the environment, CI run and time. Writes JSON and Markdown and
# prints the Markdown. Read-only; no secret is read (see lib-runtime.sh).
#
#   bash scripts/deploy/record-deployment.sh --stack metro --environment dev --run-id "$GITHUB_RUN_ID" \
#     --run-url "$RUN_URL" --out "$RUNNER_TEMP/deployment-record" --summary "$GITHUB_STEP_SUMMARY"
#   bash scripts/deploy/record-deployment.sh --project metro-local --environment local --out ./deployment-record
#
# Files: <out>/deployment-record.json, <out>/deployment-record.md. Exit 0 also when a service has no answer (the
# record says so); exit 1 only for usage errors or when no service is found.
set -euo pipefail

# shellcheck source-path=SCRIPTDIR source=lib-runtime.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib-runtime.sh"

ENVIRONMENT="unknown" RUN_ID="unknown" RUN_URL="unknown" OUT="" SUMMARY=""

usage() {
  sed -n '2,11p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while (($#)); do
  case "$1" in
    --stack) STACK="${2:?}"; shift 2 ;;
    --project) PROJECT="${2:?}"; shift 2 ;;
    --environment) ENVIRONMENT="${2:?}"; shift 2 ;;
    --run-id) RUN_ID="${2:?}"; shift 2 ;;
    --run-url) RUN_URL="${2:?}"; shift 2 ;;
    --out) OUT="${2:?}"; shift 2 ;;
    --summary) SUMMARY="${2:?}"; shift 2 ;;
    -h | --help) usage 0 ;;
    *) printf 'unknown argument: %s\n' "$1" >&2; usage 2 ;;
  esac
done
require_target
[[ -n "$OUT" ]] || die "give --out <folder>"

recorded_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
mapfile -t services < <(list_services)
((${#services[@]})) || die "no services found in $(target_label)"
mkdir -p "$OUT"

entries=()
rows=()
for service in "${services[@]}"; do
  container="$(container_of "$service")"
  image="$(configured_image "$service" "$container")"
  image_id="" digest="" label="" source="" answer=""
  if [[ -n "$container" ]]; then
    image_id="$(image_id_of "$container")"
    digest="$(repo_digest_of "$image_id")"
    label="$(image_label "$image_id" org.opencontainers.image.revision)"
    source="$(image_label "$image_id" org.opencontainers.image.source)"
    answer="$(version_answer "$container")"
  fi
  version_revision="$(json_field "$answer" revision)"
  version_run="$(json_field "$answer" runId)"
  entry="{\"service\": $(json_str "$service"), \"running\": $([[ -n "$container" ]] && echo true || echo false)"
  entry+=", \"image\": $(json_or_null "$image"), \"imageId\": $(json_or_null "$image_id")"
  entry+=", \"digest\": $(json_or_null "$digest"), \"revisionLabel\": $(json_or_null "$label")"
  entry+=", \"source\": $(json_or_null "$source"), \"version\": ${answer:-null}}"
  entries+=("$entry")
  rows+=("| $service | \`${image:--}\` | \`$(short "${digest#*@sha256:}")\` | \`$(short "$label")\` | \`$(short "$version_revision")\` | ${version_run:--} |")
done

{
  printf '{\n  "requirement": "NFR-094",\n'
  printf '  "environment": %s,\n  "target": %s,\n' "$(json_str "$ENVIRONMENT")" "$(json_str "$(target_label)")"
  printf '  "recordedAt": %s,\n  "runId": %s,\n  "runUrl": %s,\n' "$(json_str "$recorded_at")" \
    "$(json_str "$RUN_ID")" "$(json_str "$RUN_URL")"
  printf '  "services": [\n'
  for i in "${!entries[@]}"; do
    printf '    %s%s\n' "${entries[$i]}" "$( ((i + 1 < ${#entries[@]})) && printf ',')"
  done
  printf '  ]\n}\n'
} >"$OUT/deployment-record.json"

{
  printf '## Deployment record (NFR-094)\n\n'
  # shellcheck disable=SC2016 # backticks are Markdown code spans, not command substitution
  printf -- '- Environment: `%s` (%s)\n- Recorded: %s\n- CI run: %s (%s)\n\n' "$ENVIRONMENT" "$(target_label)" \
    "$recorded_at" "$RUN_ID" "$RUN_URL"
  printf '| Service | Image | Digest | Revision label | /health/version revision | Build run |\n'
  printf '|---|---|---|---|---|---|\n'
  printf '%s\n' "${rows[@]}"
} >"$OUT/deployment-record.md"

if [[ -n "$SUMMARY" ]]; then cat "$OUT/deployment-record.md" >>"$SUMMARY"; fi
cat "$OUT/deployment-record.md"
