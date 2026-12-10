# MetroIsJustABus

Distributed software system for an urban bus network: public network and schedule consultation, passenger accounts, simulated ticket purchase and validation, estimated occupancy, and disruption/purchase notifications.

## Architecture & Repository Layout

- **Backend services (`apps/`):**
  - `apps/core-backend/` — users, roles, lines, stops, schedules, trips, disruptions, JWKS, and `ScheduleChanged` / `DisruptionChanged` / `TripStatusChanged` outbox events.
  - `apps/ticketing-service/` — ticket types, idempotent purchases via `payment-sim`, tickets, concurrency-safe validations, reconciler, and `TicketPurchased` / `TicketValidated` outbox events.
  - `apps/occupancy-service/` — consumes `TicketValidated` and `ScheduleChanged` to maintain boarding and occupancy estimates.
  - `apps/notification-service/` — subscriptions, preferences, deduplicated in-app inbox, and sandboxed SMTP delivery (Mailpit).
- **Web frontend (`apps/web/`):** React, Vite, TypeScript, TanStack Query, and `openapi-fetch` static bundle served via nginx (`apps/web/README.md`).
- **Shared library (`packages/metro_common/`):** Pydantic event contracts and logging/correlation helpers only.
- **Simulators (`simulators/`):** `payment-sim/`, `validator-sim/`, and `disruption-sim/`.
- **Interface contracts (`contracts/`):** OpenAPI schemas (`contracts/openapi/`), JSON Schema event contracts and AsyncAPI (`contracts/events/`), and deployed-contract checks (`contracts/README.md`).
- **Models & steering (`.ai/`, `docs/architecture/`):**
  - Product vision, principles, conventions, tech stack, and assumption decisions (`A-01`..`A-14`): `.ai/steering/`
  - Feature specifications: `.ai/sdd/specs/`
  - Architecture models: `docs/architecture/behaviour-models.md`, `docs/architecture/data-lifecycles.json`, `docs/architecture/entity-ownership.json`
- **Deployment & CI (`.github/workflows/`, `deploy/`, `scripts/`):**
  - CI pipeline and promotion workflow: `.github/workflows/ci.yml`, `.github/workflows/promote-prod.yml`, `deploy/promotion-gates.yml`
  - Local full-stack Compose environment: `deploy/compose/compose.yml` (`deploy/compose/README.md`)
  - Dev and prod Swarm stacks: `deploy/stack/dev.yml`, `deploy/stack/prod.override.yml`
  - Operational and promotion docs: `docs/deploy/dev-host-setup.md`, `docs/deploy/dev-environment.md`, `docs/deploy/production-promotion.md`, `docs/operations/runbook.md`

## Build, Test & Verification

- **Run local CI gates:**

  ```bash
  bash scripts/ci-check.sh
  bash scripts/ci-check.sh --all
  ```

- **Lint & format (pinned `ruff@0.16.9`):**

  ```bash
  uvx ruff@0.16.9 check .
  uvx ruff@0.16.9 format --check .
  ```

- **Static, pipeline, deployment, architecture & release guards:**

  ```bash
  uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/quality tests/pipeline tests/deployment tests/architecture -o 'markers=req: Requirement traceability' -q
  uv run --no-project --python 3.13 --with pytest python -m pytest tests/release -o pythonpath=. -o 'markers=req: Requirement traceability' -o 'markers=unit: Unit tests' -q
  ```

- **Contract checks and component suites:** see `AGENTS.md` and `contracts/README.md` for per-service `uv run` test commands and contract drift checks.
- **Local containerised environment:**

  ```bash
  bash deploy/compose/init-local-secrets.sh
  docker compose -f deploy/compose/compose.yml up -d --build --wait
  ```

## Release Packaging, Traceability & AI Evidence

- **DEL-01 submission packager:** `python3 -m scripts.release.package_submission --check --out-md docs/release/del-01-package-manifest.md --out-json docs/release/del-01-package-manifest.json`
- **REL-01 release candidate review:** `docs/release/rel-01-release-candidate-review.md` (`scripts/release/review_candidate.py`)
- **Requirement traceability matrix:** `docs/traceability/matrix.md` (`scripts/traceability/build_matrix.py --check`)
- **AI engineering evidence:** `docs/ai-evidence/README.md`, `docs/ai-evidence/log.csv`, `docs/ai-evidence/analysis-01.md`, `docs/ai-evidence/contributions.md`
- **Process & working agreement:** `docs/process/working-agreement.md`
