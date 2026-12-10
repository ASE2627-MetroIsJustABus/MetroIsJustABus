# NFR-095: separate environments and self-hosted runner — evidence

Linear: MET-143. Design and rules: [docs/deploy/environments.md](../deploy/environments.md). Tasks:
[.ai/sdd/specs/environments/tasks.md](../../.ai/sdd/specs/environments/tasks.md).

## What is verified, and where

| Claim | How it is verified | Status |
|---|---|---|
| Self-hosted jobs run only after a merge to `main`, only on `[self-hosted, dev]` with environment `dev`, and the workflow has no privileged triggers | `test_nfr095_environment_separation.py` on every PR (`deployed-contracts`) | 19 passed locally, 2026-12-09 |
| `integration-dev` checks the runner first and uses no secret except `GITHUB_TOKEN` | same file | passed locally |
| The guard refuses a pull-request event, a non-Swarm host, a missing label, a `prod` label and the argument `prod` | same file, with a fake `docker` on PATH | passed locally |
| The JUnit gate fails on a skip, a failure, an empty run and a missing report | same file | passed locally |
| The integration tests pass against real, throw-away PostgreSQL 17, RabbitMQ 4 and payment-sim, with no skip, and leave nothing behind | `scripts/ci/run-dev-integration.sh`, run locally on a plain Docker host (no Swarm) | passed locally, see below |
| The same on the dev VM, plus the four system tests | `integration-dev` after merge | **not run yet**: needs the merge and the one-time node label |
| Prod is separate from dev | — | **not verifiable**: prod is not provisioned (MET-141) |

## Local integration run (2026-12-09)

Environment: the agent's container (Docker 29.9.3, no Swarm, so the runner guard was not part of this run).
payment-sim image: built locally from `simulators/payment-sim/Dockerfile` at the branch base, with the container's
proxy CA added for `pip`/`uv` (local network workaround only; CI pulls the GHCR image built by `build-images`).

```text
$ PAYMENT_SIM_IMAGE=metro-ci/payment-sim:local OUT_DIR=<new dir> bash scripts/ci/run-dev-integration.sh
== Run metro-ci-local-0-9f2fada6: starting throw-away dependencies
postgres ready.
rabbitmq ready.
payment-sim ready.
== ticketing-service: pytest -m integration
=============== 150 passed, 161 deselected, 3 warnings in 8.44s ================
== notification-service: pytest -m integration
================= 2 passed, 179 deselected, 1 warning in 1.56s =================
== occupancy-service: pytest -m integration
================= 4 passed, 40 deselected, 2 warnings in 5.15s =================
== Summary (a skip counts as a failure: it is not integration evidence)
ok   notification-service: tests 2, failures 0, errors 0, skipped 0
ok   occupancy-service: tests 4, failures 0, errors 0, skipped 0
ok   ticketing-service: tests 150, failures 0, errors 0, skipped 0
Integration tests passed on throw-away dependencies.
Removed run metro-ci-local-0-9f2fada6: containers, anonymous volumes and generated credentials.
```

After the run: `docker ps -aq` and `docker volume ls -q` printed nothing, and no `metro-ci-*` credentials directory
was left.

The 150 ticketing tests include `outbox/tests/test_outbox_rabbitmq.py` and
`purchases/tests/test_reconciler_payment_sim.py`. Both skip in the GitHub-hosted `test-ticketing` job, which has no
broker or payment-sim. The 2 notification tests (`test_purchase_relay_rabbitmq.py`, the PostgreSQL concurrency
test in `test_ticket_purchased.py`) are excluded from GitHub-hosted CI (`-m "not integration"`).

An earlier run used RabbitMQ's `guest` user. It failed as intended: `metro_common.broker_auth` rejects `guest`. The
script therefore creates a non-guest user.

## Not verified here

- **System tests.** `tests/system/run_distributed_architecture.py` did not run in the agent's container:
  - the first attempt hit Docker Hub's pull rate limit (HTTP 429) on the web image's base;
  - the image builds also need PyPI and npm from inside build containers, which the container's network proxy
    does not allow.

  GitHub-hosted runners already run the same script in `deployed-contracts` (`--verify-service-auth`). Its first
  run on the dev VM is pending.
- **The dev VM.** It is not reachable from the agent. Still to check there: the node label, the guard, Compose
  system tests running alongside the `metro` stack, and the run time against the job's 90-minute timeout.

Record the first `integration-dev` run here: run URL, the uploaded `nfr095-dev-runner-tests` artifact and its
results.
