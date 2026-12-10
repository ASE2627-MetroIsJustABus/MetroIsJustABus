# AGENTS.md — MetroIsJustABus

Distributed system for an urban bus network: consultation, tickets, validation, occupancy and notifications (Django/DRF services and simulators; the web UI is planned and not yet in the repository).

This file is a router. The rules live in the files below; read them, do not guess.

## Reading order
1. `.ai/steering/product.md` — what the product is and is not
2. `.ai/steering/principles.md` — non-negotiable rules
3. `.ai/steering/conventions.md` — API, database, code, events, tests, git trailers
4. `.ai/steering/tech-stack.md` — components and tools
5. `.ai/steering/decisions/` — approved assumption decisions (A-xx)
6. `.ai/sdd/specs/<feature>/` — `requirements.md`, `design.md`, `tasks.md`, `review.md` of the feature you work on
7. `docs/process/working-agreement.md` — repository workflow, ownership and definition of done
8. `docs/ai-evidence/agent-context.md` — which context artefacts exist, how to find the version a task used, how they are updated

## Spec-driven flow
spec -> tests -> code -> review.
- No code without approved tasks in the feature's `tasks.md`.
- Write or update the tests for the requirement IDs before the code (`@pytest.mark.req("FR-xxx")`).
- If a requirement depends on an open assumption, stop and ask (principle 11). Do not decide it in code.

## Commands (taken from `.github/workflows/ci.yml`)
Before handing work over, run the CI gates locally: `bash scripts/ci-check.sh` (add `--all` for every component).
It runs ruff, the NFR-084 static-analysis gate self-test (`tests/quality`), the contracts job, the fast `deployed-contracts` pytest guards (`contracts/deployed/tests`,
`tests/system/tests/test_data01_safety.py`, `tests/system/tests/test_nfr095_environment_separation.py`, `tests/system/tests/test_nfr026_availability.py`), the containerisation guards (`tests/deployment`, NFR-096), the pipeline guards and promotion gate tests (`tests/pipeline`, NFR-091, NFR-093), the architecture and pipeline guards (`tests/architecture`, also the CI job `architecture`), commit trailers, gitleaks, the security job (bandit, Trivy),
`makemigrations --check` and the tests of each changed component in a clean environment (`ticketing-service` on a
throw-away PostgreSQL 17 container and `occupancy-service` on throw-away PostgreSQL 17 and RabbitMQ 4 containers,
like CI). All gates must pass. It does not run the full-stack Docker Compose system checks in `deployed-contracts`
(`run_distributed_architecture.py`, `run_data01.py`), the full-environment run in `containerisation`
(`run_containerised_environment.py`), image builds, or deployment (dev deployment runs in GitHub CI; production promotion runs in
`.github/workflows/promote-prod.yml`, see `docs/deploy/production-promotion.md`). Needs uv,
Docker (`ticketing-service`, `occupancy-service`, Trivy fallback) and gitleaks 8.30.1 (`GITLEAKS`) / Trivy 0.77.0
(`TRIVY`) on PATH. A missing scanner is reported as SKIP and fails the run unless `--allow-skip` is given. The table
below is what it runs for tests.

Lint, from the repository root: `uvx ruff@0.16.9 check .` and `uvx ruff@0.16.9 format --check .` (ruff is pinned in CI;
keep the version in ci.yml, `scripts/ci-check.sh` and here in sync). Static-analysis gate self-test (NFR-084), from the
repository root: `uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/quality -o 'markers=req: Requirement traceability' -q`.

Tests, run inside the component folder:
| Component | Folder | Command |
|---|---|---|
| metro_common | `packages/metro_common` | `uv run --with pytest pytest -m "not integration and not system"` |
| disruption-sim | `simulators/disruption-sim` | `uv run --group dev pytest -m "not integration and not system"` |
| payment-sim | `simulators/payment-sim` | `uv run --locked --with pytest --with pytest-django pytest --no-migrations -m "not system"` |
| ticketing-service | `apps/ticketing-service` | `uv run --locked --group contracts --with pytest --with pytest-django pytest --no-migrations -m "not system"` |
| core-backend | `apps/core-backend` | `uv run --group dev pytest -m "not integration and not system"` |
| notification-service | `apps/notification-service` | `uv run --group dev pytest -m "not integration and not system"` |
| occupancy-service | `apps/occupancy-service` | `uv run --locked --group dev pytest --no-migrations -m "not system"` |
| pipeline (artefact guards & dev/prod promotion) | repository root | `uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/pipeline -q` |

Integration tests against real PostgreSQL, RabbitMQ and payment-sim (all throw-away, skips fail the run), as the
self-hosted `integration-dev` job runs them: `PAYMENT_SIM_IMAGE=<image> OUT_DIR=<new dir> bash scripts/ci/run-dev-integration.sh`
(needs Docker). Dev/prod separation rules: `docs/deploy/environments.md`.

payment-sim, ticketing-service and occupancy-service need the environment variables and throw-away secret files set up in their CI jobs; ticketing-service also needs PostgreSQL, and occupancy-service needs PostgreSQL and RabbitMQ. Contract drift and validation commands: see the `contracts` job (`uv sync --locked --project <dir> --group contracts`, then `contracts/*.py --check`).

## Hard rules
- Never read, print or edit `.env` files, `*.env`, secret files or anything under a `secrets` path.
- Never push, merge, or open/approve merges. Humans do that after review.
- Never edit a migration that is already merged; add a new one (expand/contract).
- Never weaken, skip or delete tests to make code pass. A failing test is reported, not hidden.

## Evidence duty (NFR-110 to NFR-114)
- Every commit carries `Req:` and `Agent:` trailers; any `Agent:` other than `none` also carries `Human-Intervention: none | edited | rewritten` (see conventions.md, checked in CI).
- Every delegated task adds one row to `docs/ai-evidence/log.csv`, following `docs/ai-evidence/README.md`. Unknown values are written as `unknown`, never estimated.
