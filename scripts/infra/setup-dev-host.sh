#!/usr/bin/env bash
# Idempotent setup of a dev host for deploy/stack/dev.yml (NFR-097, MET-145). Run on the dev VM as a user that can
# use Docker. Re-running it changes nothing that already exists. Secret values are never printed.
#
#   bash scripts/infra/setup-dev-host.sh [--dry-run] [--stack-file PATH] [--advertise-addr ADDR]
#                                        [--secret-file NAME=PATH ...]
#
# Steps:
#   1. Prerequisites: docker CLI and daemon, Docker server >= 20.10 (deploy-dev runs a Swarm replicated-job).
#   2. Swarm: `docker swarm init` when this node is not in a Swarm (nothing when it is already a manager).
#   3. Networks: create every top-level network of the stack file marked `external: true` (overlay, attachable).
#   4. Secrets: create every top-level external secret of the stack file that does not exist yet.
#      - NAME=PATH given with --secret-file: created from that file (for example JWT keys or a value shared with
#        another system).
#      - *jwt_private_key / *jwt_public_key without a file: a new RSA 2048 key pair (openssl), created only when both
#        halves are missing, so an existing pair is never split.
#      - *tls_cert / *tls_key without a file (NFR-052): a self-signed certificate and key for the dev host, valid
#        TLS_DAYS (365) days, SANs TLS_SANS (DNS:metro.dei.uc.pt,IP:10.17.0.81), created only when both are missing.
#        Replace them with a real certificate by passing --secret-file web_tls_cert=PATH --secret-file web_tls_key=PATH
#        on a host where they do not exist yet (rotation: docs/testing/nfr-052-tls.md).
#      - any other name: 32 random bytes, base64 (generated and piped straight to `docker secret create`).
#   5. Registry: `docker login ghcr.io` when GHCR_USER and GHCR_TOKEN are set (token passed on stdin).
#   6. Prints the manual steps that remain (docs/deploy/dev-host-setup.md).
set -euo pipefail

MIN_DOCKER_MAJOR=20
MIN_DOCKER_MINOR=10
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STACK_FILE="$ROOT/deploy/stack/dev.yml"
DRY_RUN=0
ADVERTISE_ADDR=""
declare -A SECRET_FILES=()
CHANGES=0

usage() {
  sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

die() {
  echo "ERROR: $*" >&2
  exit 1
}

while (($#)); do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --stack-file)
      STACK_FILE="${2:?--stack-file needs a path}"
      shift
      ;;
    --advertise-addr)
      ADVERTISE_ADDR="${2:?--advertise-addr needs an address}"
      shift
      ;;
    --secret-file)
      pair="${2:?--secret-file needs NAME=PATH}"
      [[ "$pair" == *=* ]] || die "--secret-file expects NAME=PATH, got a value without '='"
      SECRET_FILES["${pair%%=*}"]="${pair#*=}"
      shift
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
  shift
done

# Run a state-changing command (its output discarded), or only describe it with --dry-run.
act() {
  local description="$1"
  shift
  if ((DRY_RUN)); then
    echo "would    $description"
  else
    "$@" >/dev/null
    echo "created  $description"
  fi
  CHANGES=$((CHANGES + 1))
}

# Top-level block of the stack file (`secrets:` or `networks:`): names of entries with `external: true`.
external_names() {
  # Strip a trailing CR: a checkout with CRLF line endings (Windows) must give the same names.
  awk -v block="$1" '
    { sub(/\r$/, "") }
    $0 ~ "^" block ":" { in_block = 1; next }
    /^[^[:space:]#]/ { in_block = 0 }
    in_block && /^  [A-Za-z0-9_.-]+:/ { name = $1; sub(/:$/, "", name); next }
    in_block && name != "" && /^    external:[[:space:]]*true/ { print name }
  ' "$STACK_FILE" | sort -u
}

check_prerequisites() {
  echo "== Prerequisites"
  [[ -f "$STACK_FILE" ]] || die "stack file not found: $STACK_FILE"
  command -v docker >/dev/null || die "docker CLI not found; install Docker Engine (docs/deploy/dev-host-setup.md)"
  local version major minor
  version="$(docker version --format '{{.Server.Version}}' 2>/dev/null)" ||
    die "cannot reach the Docker daemon (is it running, and may this user use it?)"
  major="${version%%.*}"
  minor="${version#*.}"
  minor="${minor%%.*}"
  if ((major < MIN_DOCKER_MAJOR || (major == MIN_DOCKER_MAJOR && minor < MIN_DOCKER_MINOR))); then
    die "Docker server $version is older than ${MIN_DOCKER_MAJOR}.${MIN_DOCKER_MINOR} (Swarm replicated-job)"
  fi
  echo "ok       Docker server $version (>= ${MIN_DOCKER_MAJOR}.${MIN_DOCKER_MINOR})"
  echo "ok       stack file ${STACK_FILE#"$ROOT"/}"
}

ensure_swarm() {
  echo "== Swarm"
  local state
  state="$(docker info --format '{{.Swarm.LocalNodeState}} {{.Swarm.ControlAvailable}}')"
  case "$state" in
    "active true") echo "exists   this node is a Swarm manager" ;;
    "inactive "*)
      if [[ -n "$ADVERTISE_ADDR" ]]; then
        act "swarm (docker swarm init --advertise-addr $ADVERTISE_ADDR)" \
          docker swarm init --advertise-addr "$ADVERTISE_ADDR"
      else
        act "swarm (docker swarm init)" docker swarm init
      fi
      ;;
    *) die "this node is in a Swarm but not a manager (state: $state); run on a manager node" ;;
  esac
}

ensure_networks() {
  echo "== External networks named in the stack file"
  local name found=0
  while IFS= read -r name; do
    [[ -z "$name" ]] && continue
    found=1
    if docker network inspect "$name" >/dev/null 2>&1; then
      echo "exists   network $name"
    else
      act "network $name (overlay, attachable)" \
        docker network create --driver overlay --attachable "$name"
    fi
  done < <(external_names networks)
  ((found)) || echo "none     (the stack creates its own networks)"
}

secret_exists() {
  docker secret inspect "$1" >/dev/null 2>&1
}

create_random_secret() {
  # 32 random bytes, base64: generated inside the pipe and never stored or printed.
  head -c 32 /dev/urandom | base64 | tr -d '\n' | docker secret create "$1" - >/dev/null
}

create_jwt_pair() {
  local private_name="$1" public_name="$2" dir
  command -v openssl >/dev/null ||
    die "openssl not found: install it, or pass --secret-file $private_name=PATH --secret-file $public_name=PATH"
  dir="$(umask 077 && mktemp -d)"
  # shellcheck disable=SC2064  # expand $dir now: the trap must remove this directory
  trap "rm -rf '$dir'" EXIT
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$dir/private.pem" 2>/dev/null
  openssl pkey -in "$dir/private.pem" -pubout -out "$dir/public.pem" 2>/dev/null
  docker secret create "$private_name" "$dir/private.pem" >/dev/null
  docker secret create "$public_name" "$dir/public.pem" >/dev/null
  rm -rf "$dir"
  trap - EXIT
}

TLS_SANS="${TLS_SANS:-DNS:metro.dei.uc.pt,IP:10.17.0.81}"
TLS_DAYS="${TLS_DAYS:-365}"

create_tls_pair() {
  # NFR-052: self-signed certificate for the web nginx. The CN is the first SAN; nothing is printed.
  local cert_name="$1" key_name="$2" dir cn
  command -v openssl >/dev/null ||
    die "openssl not found: install it, or pass --secret-file $cert_name=PATH --secret-file $key_name=PATH"
  cn="${TLS_SANS%%,*}"
  cn="${cn#*:}"
  dir="$(umask 077 && mktemp -d)"
  # shellcheck disable=SC2064  # expand $dir now: the trap must remove this directory
  trap "rm -rf '$dir'" EXIT
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days "$TLS_DAYS" -subj "/CN=$cn" \
    -addext "subjectAltName=$TLS_SANS" -keyout "$dir/key.pem" -out "$dir/cert.pem" 2>/dev/null
  docker secret create "$cert_name" "$dir/cert.pem" >/dev/null
  docker secret create "$key_name" "$dir/key.pem" >/dev/null
  rm -rf "$dir"
  trap - EXIT
}

ensure_secrets() {
  echo "== External secrets named in the stack file (names only)"
  local name partner
  declare -A handled=()
  mapfile -t names < <(external_names secrets)
  ((${#names[@]})) || die "no external secrets found in $STACK_FILE"
  for name in "${!SECRET_FILES[@]}"; do
    printf '%s\n' "${names[@]}" | grep -qxF -- "$name" || die "--secret-file names $name, which the stack file does not use"
    [[ -r "${SECRET_FILES[$name]}" ]] || die "--secret-file $name: file not readable"
  done
  for name in "${names[@]}"; do
    [[ -n "${handled[$name]:-}" ]] && continue
    handled[$name]=1
    if secret_exists "$name"; then
      echo "exists   secret $name"
    elif [[ -n "${SECRET_FILES[$name]:-}" ]]; then
      act "secret $name (from the file given with --secret-file)" \
        docker secret create "$name" "${SECRET_FILES[$name]}"
    elif [[ "$name" == *jwt_private_key || "$name" == *jwt_public_key ]]; then
      if [[ "$name" == *jwt_private_key ]]; then
        partner="${name%jwt_private_key}jwt_public_key"
      else
        partner="${name%jwt_public_key}jwt_private_key"
      fi
      handled[$partner]=1
      if secret_exists "$partner"; then
        die "secret $name is missing but $partner exists: pass the matching key with --secret-file $name=PATH"
      elif [[ -n "${SECRET_FILES[$partner]:-}" ]]; then
        die "only $partner was given with --secret-file: pass both halves of the key pair"
      fi
      if [[ "$name" == *jwt_private_key ]]; then
        act "secrets $name + $partner (new RSA 2048 key pair)" create_jwt_pair "$name" "$partner"
      else
        act "secrets $partner + $name (new RSA 2048 key pair)" create_jwt_pair "$partner" "$name"
      fi
    elif [[ "$name" == *tls_cert || "$name" == *tls_key ]]; then
      if [[ "$name" == *tls_cert ]]; then
        partner="${name%tls_cert}tls_key"
      else
        partner="${name%tls_key}tls_cert"
      fi
      handled[$partner]=1
      if secret_exists "$partner"; then
        die "secret $name is missing but $partner exists: pass the matching file with --secret-file $name=PATH"
      elif [[ -n "${SECRET_FILES[$partner]:-}" ]]; then
        die "only $partner was given with --secret-file: pass both the certificate and the key"
      fi
      if [[ "$name" == *tls_cert ]]; then
        act "secrets $name + $partner (self-signed, SANs $TLS_SANS, $TLS_DAYS days)" create_tls_pair "$name" "$partner"
      else
        act "secrets $partner + $name (self-signed, SANs $TLS_SANS, $TLS_DAYS days)" create_tls_pair "$partner" "$name"
      fi
    else
      act "secret $name (32 random bytes, base64)" create_random_secret "$name"
    fi
  done
}

registry_login() {
  echo "== Registry"
  if [[ -n "${GHCR_USER:-}" && -n "${GHCR_TOKEN:-}" ]]; then
    if ((DRY_RUN)); then
      echo "would    docker login ghcr.io as \$GHCR_USER (token on stdin)"
    else
      printf '%s' "$GHCR_TOKEN" | docker login ghcr.io --username "$GHCR_USER" --password-stdin >/dev/null
      echo "ok       logged in to ghcr.io (credentials stored by Docker for this user)"
    fi
  else
    echo "skipped  GHCR_USER / GHCR_TOKEN not set (deploy-dev logs in with its own GITHUB_TOKEN)"
  fi
}

next_steps() {
  cat <<'EOF'

== Next manual steps (docs/deploy/dev-host-setup.md)
  1. Register this VM as the self-hosted GitHub Actions runner with labels `self-hosted, dev` (MET-143 owner).
  2. First deploy, once (deploy-dev requires an existing stack before it runs migrations):
       REPO=<owner/repo, lowercase> TAG=<commit sha> docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro
     then run the ticketing migration job as in the deploy-dev job of .github/workflows/ci.yml.
  3. Give values that other systems need (for example a validator token) to their owners through the password
     manager; Swarm secrets cannot be read back.
  4. DNS and TLS for the public host name are outside this repository.
EOF
}

check_prerequisites
ensure_swarm
ensure_networks
ensure_secrets
registry_login
echo
if ((DRY_RUN)); then
  echo "Dry run: $CHANGES change(s) would be made."
else
  echo "Done: $CHANGES change(s) made."
fi
next_steps
