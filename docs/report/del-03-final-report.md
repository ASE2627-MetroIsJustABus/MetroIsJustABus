# MetroIsJustABus — Final Engineering Report (DEL-03)

- **Linear Issue:** [MET-190](https://linear.app/metroisjustabus-ase/issue/MET-190)
- **Report Status:** **DRAFT** (awaiting open blockers: 3)
- **Candidate Source Version:** `4a7a107`
- **Deployed Production Version (`DEL-02`):** **Pending** (awaiting `MET-189` / `DEL-02` production deployment)
- **Baseline Specifications:** Course Project Brief v1.0 (2026-09-29); Requirements Specification v0.2 (2026-10-01)

---

## 1. Problem, Stakeholders, Assumptions & Requirements

- **Problem & Stakeholders:** Urban bus network supporting passengers (consultation, ticket purchase, subscriptions, notifications), fixed entrance validators (ticket validation), and transit staff (network/schedule/disruption/ticket-type administration and audit).
- **Steering & Product Boundaries:** Defined in `.ai/steering/product.md`, `.ai/steering/principles.md`, and `.ai/steering/conventions.md`.
- **Ambiguities, Conflicts & Assumption Decisions (`A-01`–`A-14`):** 12/14 recorded in repo; pending assumptions: `A-08`, `A-09`. `A-10` approves dataset/load profile while leaving latency/peak thresholds open; `A-11` approves coarse public crowding policy with algorithm/UI deferred; `docs/architecture/behaviour-models.md` (§6) records 6 code-vs-spec differences (optional validation idempotency key, uncalled expiry/cancellation transitions, read-computed disruption status, direct-to-DLQ notification failures, 500 vs 503 on DB outage, missing DB-level `TicketStateChange` UPDATE/DELETE blocks).
- **Requirements Baseline (`REL-01` / `TRACE-01`):** 149 original FR/NFRs (113 Must: `Done-with-evidence`=45, `Implemented-no-evidence`=42, `Pending`=10, `Tests-only`=16); optional Should/Could dispositions: `Deferred`=15, `Excluded`=1, `Implemented`=20.
- **Recorded Decision Records (`A-xx` and technical ADRs):**
- `.ai/steering/decisions/A-01-schedule-variants.md`
- `.ai/steering/decisions/A-02-disruption-sources.md`
- `.ai/steering/decisions/A-03-boarding-attribution.md`
- `.ai/steering/decisions/A-04-simulated-payment-scope.md`
- `.ai/steering/decisions/A-06-notification-channels.md`
- `.ai/steering/decisions/A-07-staff-roles.md`
- `.ai/steering/decisions/A-10-network-size-and-performance-load.md`
- `.ai/steering/decisions/A-11-public-expected-crowding.md`
- `.ai/steering/decisions/A-12-ticket-transfers-and-refunds.md`
- `.ai/steering/decisions/A-14-identity-edit-limits.md`
- `docs/decisions/a05-a13-validation-input-context.md`
- `docs/decisions/fr-041-ticket-validity-decision-table.md`
- `docs/decisions/nfr-011-communication-protocols.md`
- `docs/decisions/nfr-030-ticket-validation-consistency.md`

---

## 2. Domain, Data, Behaviour Models & Architecture Trade-offs

- **Distributed Components:** `apps/core-backend`, `apps/ticketing-service`, `apps/occupancy-service`, `apps/notification-service`, `apps/web`, `packages/metro_common`, `simulators/payment-sim`, `simulators/disruption-sim`, `simulators/validator-sim`.
- **Domain, Data & Ownership Models:** Dedicated PostgreSQL schemas per service with UUID-only cross-service references (`.ai/sdd/specs/domain-data-ownership/`, `docs/architecture/entity-ownership.json`) and separated stable vs operational lifecycles (`FR-105`, `docs/architecture/data-lifecycles.json`).
- **Behaviour Models (`docs/architecture/behaviour-models.md`, `DES-02` / `MET-170`):** 5 interaction sequences (consultation, purchase, validation, boarding attribution, disruption-to-notification), 5 state models (`Purchase`, `Ticket`, `Disruption`, `OutboxEvent`, `NotificationRecord`), 4 failure sequences (lost-response retry, concurrent last-journey validation, notification outage/recovery, failed deployment recovery), plus `eventId`/`correlationId`/`Idempotency-Key` identities and consistency boundaries.
- **Interfaces & Communication (`docs/decisions/nfr-011-communication-protocols.md`):** Synchronous REST/JSON for user queries/commands and validation; asynchronous RabbitMQ topic exchange (`metro.events`) with transactional outbox + idempotent inbox (`contracts/events/consistency.md`).
- **Key Architecture Trade-offs:**
  - *Database-per-service (`NFR-004`, `NFR-032`):* Prevents cross-service DB coupling and supports independent deploy/restart (`NFR-003`) at the cost of eventual consistency across projections.
  - *Outbox + inbox vs 2PC/sagas (`NFR-015`, `NFR-022`):* Strong local ACID transactions for purchase and validation (`SELECT ... FOR UPDATE`), plus reconciler and inbox deduplication instead of distributed locks.
- **Architecture Model Artefacts (`docs/architecture/`):**
- `docs/architecture/behaviour-models.md`
- `docs/architecture/data-lifecycles.json`
- `docs/architecture/entity-ownership.json`
- **SDD Feature Specs (`.ai/sdd/specs/`):**
- `call-timeouts`
- `ci-local-check`
- `component-boundaries`
- `component-isolation`
- `containerisation`
- `data-lifecycles`
- `deterministic-fixtures`
- `domain-data-ownership`
- `duplicate-effects`
- `environments`
- `full-system-pipeline`
- `health-metrics`
- `message-ordering`
- `notifications`
- `occupancy`
- `performance-load`
- `pipeline-artefacts`
- `private-interfaces`
- `production-promotion`
- `service-auth`
- `staff-usage-indicators`
- `static-analysis`
- `ticket-purchase`
- `ticket-validation`
- `understandable-errors`
- **Versioned Interface Contracts (`contracts/`):** 39 contract/schema/generator files.

---

## 3. Traceability & Deployed Version Identity

- **Traceability Matrix (`TRACE-01` / `MET-173`):** `docs/traceability/matrix.md` and `matrix.csv` (163 rows at `789c227fbd2b`) map source requirements to Linear issues, decisions/designs, `@pytest.mark.req(...)` tests, `Req:`/`Agent:`/`Human-Intervention:` commit trailers, `docs/testing/` evidence, and `ghcr.io/<repo>/<component>:<sha>` artefacts.
- **Commit & PR Attribution:** Enforced on pull requests via `Req:`, `Agent:`, and `Human-Intervention:` trailers (`commit-trailers` CI job).
- **Release Candidate Review (`REL-01` / `MET-187`):** `docs/release/rel-01-release-candidate-review.md` (candidate `789c227`, verdict **BLOCKED**) and package manifest (`DEL-01` / `MET-188`: `7e1c7d1`, 918 tracked files, 0 forbidden secret paths, 0 PII findings).
- **Candidate & Deployed Version Identity:** Candidate source `4a7a107`; dev CI tags and deploys images by git SHA (`deploy-dev` / `verify-dev`); production deployed version (`DEL-02` / `MET-189`): **Pending** (awaiting `MET-189` / `DEL-02` production deployment).

---

## 4. AI Tools, Context, Autonomy & Verification Coverage

- **Agent Context & Constraints (`NFR-111`):** `AGENTS.md` routes agents to `.ai/steering/`, `.ai/sdd/specs/`, and `docs/process/working-agreement.md`; documented in `docs/ai-evidence/agent-context.md` (`MET-150`) and `docs/ai-evidence/human-intervention.md` (`MET-152`).
- **AI Evidence Log (`docs/ai-evidence/log.csv`):** 115 rows recorded (`2026-12-06` to `2026-12-10`); autonomy: `L3`=98, `unknown`=17; intervention: `edited`=15, `none`=92, `unknown`=8; git trailer snapshot (`ANALYSIS-01`): 210 non-merge commits (112 with `Agent:` trailer, 98 pre-rule).
- **Tools & Models Breakdown (`log.csv`):** Tools: `Codex`=4, `antigravity`=68, `claude-code`=32, `codex`=10, `copilot`=1; Tool/Model pairs: `Codex/GPT-6`=4, `antigravity/gemini-4-carbon`=7, `antigravity/gemini-4-hydrogen`=61, `claude-code/claude-opus-5-5`=27, `claude-code/unknown`=5, `codex/GPT-6`=10, `copilot/unknown`=1.
- **Autonomy Evolution (`docs/ai-evidence/lifecycle.md`, `docs/ai-evidence/analysis-01.md`):** Progressed from single-FR November commits (`notification-service`, no `log.csv` rows) to Dec 7 whole-ticket spec+code+test+CI bundles (where human PR review found 2–11 defects/PR), followed by Dec 7–8 introduction of `scripts/ci-check.sh`, planted-fault/mutation assertions, live stack verification, and delegated merge/rebase syncs. Recorded `log.csv` autonomy values remain `L3` or `unknown`, so evolution is evidenced by task scope and verification rigor rather than L-level changes.
- **Coverage & Verification Policy (`NFR-086`, `docs/testing/nfr-086-verification-policy.md`):** 80% (provisional) Python line-coverage floor enforced via `pytest-cov` across Python services/packages/simulators (80%+ observed in `nfr-086-verification-policy.md`), paired with 6 additional verification techniques (`apps/web` TypeScript tests excluded from `.coveragerc`).
- **Verification Coverage Evidence (`docs/testing/` & `docs/benchmarks/`):** Unit, integration (`postgres:17`, `rabbitmq:4`), contract (OpenAPI/AsyncAPI), deployed-stack system (`DATA-01`, duplicate-effects, isolation, architecture), static/security (`ruff`, `bandit`, `gitleaks`, `Trivy`, OWASP ZAP), and benchmarks (`validation-latency.md`, `notification-latency.md`, `a10-review.md`):
- `docs/testing/a11-public-crowding-review.md`
- `docs/testing/a12-ticket-scope-review.md`
- `docs/testing/data01-deterministic-fixtures.md`
- `docs/testing/e2e-05-subscriptions-disruptions-notifications.md`
- `docs/testing/e2e-06-notification-outage-recovery.md`
- `docs/testing/e2e-07-staff-auth-and-passenger-isolation.md`
- `docs/testing/fr-004-published-schedules.md`
- `docs/testing/fr-093-disruption-propagation.md`
- `docs/testing/nfr-001-distributed-architecture.md`
- `docs/testing/nfr-002-component-boundaries.md`
- `docs/testing/nfr-003-independent-components.md`
- `docs/testing/nfr-004-private-interfaces.md`
- `docs/testing/nfr-010-sync-async.md`
- `docs/testing/nfr-012-timeouts.md`
- `docs/testing/nfr-013-retry-safety.md`
- `docs/testing/nfr-014-message-ordering.md`
- `docs/testing/nfr-015-consistency.md`
- `docs/testing/nfr-020-component-isolation.md`
- `docs/testing/nfr-022-duplicate-effects.md`
- `docs/testing/nfr-032-entity-ownership.md`
- `docs/testing/nfr-050-authz-matrix.md`
- `docs/testing/nfr-053-service-authentication.md`
- `docs/testing/nfr-055-security.md`
- `docs/testing/nfr-063-errors.md`
- `docs/testing/nfr-070-correlated-logs.md`
- `docs/testing/nfr-071-health-metrics.md`
- `docs/testing/nfr-072-failure-detection.md`
- `docs/testing/nfr-080-unit-tests.md`
- `docs/testing/nfr-083-interface-contracts.md`
- `docs/testing/nfr-084-static-analysis.md`
- `docs/testing/nfr-086-verification-policy.md`
- `docs/testing/nfr-090-full-system-pipeline.md`
- `docs/testing/nfr-091-quality-gates-artefacts.md`
- `docs/testing/nfr-095-self-hosted-runner.md`
- `docs/testing/nfr-096-containerisation.md`
- `docs/benchmarks/a10-review.md`
- `docs/benchmarks/notification-latency.md`
- `docs/benchmarks/validation-latency.md`

---

## 5. Pipeline, Infrastructure, Security, Monitoring & Recovery

- **CI/CD Pipeline & Quality Gates (`.github/workflows/ci.yml`, `scripts/ci-check.sh`):** Enforces pinned `ruff@0.16.9` lint/format, `NFR-084` gate self-test, OpenAPI/AsyncAPI contracts (`NFR-006`), 4 parallel `deployed-contracts-*` disposable stacks + aggregator (`NFR-083`), `containerisation` (`NFR-096`), `pipeline-guards` (`NFR-091`/`NFR-093`), `architecture` (`NFR-004`/`NFR-020`/`NFR-032`/`NFR-090`), `secret-scan` (`gitleaks`), `security` (`bandit`, `Trivy`), `commit-trailers`, per-component `pytest` with `--cov-fail-under=80`, `verification-policy`, `test-release`, `test-report`, SHA-tagged 8-image matrix `build-images`, `artefact-manifest`, and `pipeline-gate`.
- **Artefact Promotion (`.github/workflows/promote-prod.yml`, `deploy/promotion-gates.yml`):** Every `main` push runs automatic `deploy-dev` + `verify-dev` + `integration-dev` on `[self-hosted, dev]`. Production promotion runs `gate` (verifying every required CI check succeeded) followed by `deploy-prod` on `[self-hosted, prod]` behind the protected `production` GitHub environment requiring human approval and exact digest verification (`promotion-check.sh verify`).
- **Development & Production Infrastructure (`docs/deploy/environments.md`, `production-promotion.md`):** Production uses `deploy/stack/dev.yml` + `deploy/stack/prod.override.yml` (overriding `JWT_ISSUER=metro-prod` and `ALLOWED_HOSTS` with `PROD_PUBLIC_HOST`). Dev host setup is verified in `docs/deploy/dev-host-setup.md` (16 services, 14 Swarm secrets); production VM/Swarm provisioning remains **Pending** (`MET-141`/`MET-143`/`MET-189`).
- **Configuration, Secrets & Persistence:** Uppercase env vars with `*_FILE` paths and Docker Swarm secrets (never plaintext in git); per-service PostgreSQL volumes; `ticketing-service` runs pre-deploy migrations via `scripts/deploy/run-ticketing-migrations.sh` while other DB services migrate at startup.
- **Monitoring & Failed Build/Deployment Recovery (`docs/operations/runbook.md`, `behaviour-models.md` §3.4):** `/health/live`, `/health/ready`, Prometheus metrics (`NFR-071`), structured correlated logs (`NFR-070`), and alert rules (`ServiceDown`, `HighErrorRate`, `OutboxBacklog`, `OutboxMetricsUnavailable`, `NotificationFailures`, `QueueBacklog`). Failed builds block `build-images`/`pipeline-gate`; failed Swarm updates trigger automatic `failure_action: rollback` or `docker service rollback`; whole-stack rollback re-runs `promote-prod.yml` on an earlier passing commit while keeping expand/contract migrations.
- **Deploy & Operations Evidence (`docs/deploy/` & `docs/operations/`):**
- `docs/deploy/dev-environment.md`
- `docs/deploy/dev-host-setup.md`
- `docs/deploy/environments.md`
- `docs/deploy/production-promotion.md`
- `docs/operations/runbook.md`

---

## 6. Critical Analysis, Contributions, Effort & Limitations

- **Evidence-Based Critical Analysis (`docs/ai-evidence/analysis-01.md`):** Across `log.csv`, `defects_found` sums to 72 across 89 known rows, `rework_iterations` sums to 37 across 87 known rows, and `human_minutes` sums to 62 across 1 known row(s). Human PR review caught major logic/domain gaps in early whole-service delegations (`MET-41`–`MET-46`, `MET-84`), while `scripts/ci-check.sh`, `gitleaks`, `ruff`, contract checks, and planted-fault tests prevented silent regressions before merge.
- **Claim Review Against Linked Data:** `REL-01` (`docs/release/rel-01-release-candidate-review.md`), `DES-02` (`docs/architecture/behaviour-models.md` §6), and `docs/testing/nfr-055-security.md` prevent overclaiming: code-vs-spec differences, unverified `A-10` latency thresholds, `apps/web` non-coverage in `pytest-cov`, and open container/header findings are explicitly retained rather than waived.
- **Per-Member Contributions & Effort (`docs/ai-evidence/contributions.md`, snapshot `b958ae14c712`):**

| Member | Non-merge Commits | First–Last | PRs Merged | `log.csv` Rows | Recorded Effort (`human_minutes`) |
|---|---:|---|---:|---:|---|
| `jpx2026` | 75 | 2026-10-13..2026-12-08 | 31 | 15 | not recorded |
| `Lostirsan` | 36 | 2026-10-13..2026-12-08 | 12 | 19 | not recorded |
| `alexwfaustino` | 23 | 2026-11-10..2026-12-08 | 10 | 7 | not recorded |
| `Eevuskha` | 20 | 2026-12-03..2026-12-05 | 5 | 0 | — |
| `judigive-prog` | 11 | 2026-10-13..2026-11-17 | 3 | 0 | — |

- **Explicit Limitations & Open Blockers:**
  - `human_minutes` is `unknown` in most `log.csv` rows, pre-2026-12-06 commits have no `log.csv` rows, and prompts are not stored in the repository.
  - DEL-02 (`MET-189`) production deployment version is Pending.
  - Pending assumption decisions in repository: A-08, A-09.
  - REL-01 (`MET-187`) gate verdict is BLOCKED.
