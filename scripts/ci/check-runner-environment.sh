#!/usr/bin/env bash
# NFR-095 / MET-143: refuse to run integration or system tests unless this runner's host is the expected environment.
#
#   bash scripts/ci/check-runner-environment.sh dev
#
# The environment is a property of the machine, not of the workflow: the Docker Swarm node of the self-hosted runner
# carries the label `metro.environment=<env>` (one-time setup in docs/deploy/environments.md). A runner that is
# registered with the wrong labels, or a job copied to another runner, fails here before it starts a container.
#
# Checks, in order (exit 1 with the reason on the first failure; prints names only, never values):
#   1. the argument is `dev` (only the development environment runs integration and system tests);
#   2. the job was not started by a pull request (GITHUB_EVENT_NAME), so untrusted code never reaches the VM;
#   3. this Docker host is an active Swarm node;
#   4. its node label `metro.environment` equals the argument.
set -euo pipefail

LABEL_KEY="metro.environment"
expected="${1:-}"

fail() {
  echo "Runner environment check FAILED: $*" >&2
  exit 1
}

[[ "$expected" == "dev" ]] || fail "expected environment must be 'dev' (got '${expected:-<none>}'); production never runs tests"

case "${GITHUB_EVENT_NAME:-}" in
  pull_request | pull_request_target | workflow_run)
    fail "event '${GITHUB_EVENT_NAME}' must not run on the self-hosted runner"
    ;;
esac

state="$(docker info --format '{{.Swarm.LocalNodeState}}' 2>/dev/null || true)"
[[ "$state" == "active" ]] || fail "this Docker host is not an active Swarm node (state '${state:-unknown}')"

actual="$(docker node inspect self --format "{{ index .Spec.Labels \"${LABEL_KEY}\" }}" 2>/dev/null || true)"
[[ -n "$actual" && "$actual" != "<no value>" ]] ||
  fail "node label ${LABEL_KEY} is not set; see docs/deploy/environments.md (one-time setup)"
[[ "$actual" == "$expected" ]] || fail "node label ${LABEL_KEY} is '${actual}', expected '${expected}'"

echo "Runner environment check passed: ${LABEL_KEY}=${actual}, event '${GITHUB_EVENT_NAME:-local}'."
