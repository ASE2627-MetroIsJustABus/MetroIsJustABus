# MetroIsJustABus — Final Engineering Report (DEL-03)

- **Linear Issue:** [MET-190](https://linear.app/metroisjustabus-ase/issue/MET-190)
- **Candidate Source Version:** `548fb1b`
- **Deployed Production Version (`DEL-02`):** **Pending** (awaiting `MET-189` / `DEL-02` production deployment)
- **Baseline Specifications:** Course Project Brief v1.0 (2026-09-29); Requirements Specification v0.2 (2026-10-01)

---

## 1. Problem, Stakeholders, Assumptions & Requirements

- **Problem & Stakeholders:** Urban bus network supporting passengers (consultation, ticket purchase, subscriptions, notifications), fixed entrance validators (ticket validation), and transit staff (network/schedule/disruption/ticket-type administration and audit).
- **Steering & Product Boundaries:** Defined in `.ai/steering/product.md`, `.ai/steering/principles.md`, and `.ai/steering/conventions.md`.
- **Recorded Decision Records (`A-xx` and technical ADRs):**
- `.ai/steering/decisions/A-01-schedule-variants.md`
- `.ai/steering/decisions/A-02-disruption-sources.md`
- `.ai/steering/decisions/A-03-boarding-attribution.md`
- `.ai/steering/decisions/A-04-simulated-payment-scope.md`
- `.ai/steering/decisions/A-06-notification-channels.md`
- `.ai/steering/decisions/A-07-staff-roles.md`
- `.ai/steering/decisions/A-12-ticket-transfers-and-refunds.md`
- `.ai/steering/decisions/A-14-identity-edit-limits.md`
- `docs/decisions/a05-a13-validation-input-context.md`
- `docs/decisions/fr-041-ticket-validity-decision-table.md`
- `docs/decisions/nfr-030-ticket-validation-consistency.md`
- **Pending Decisions on `main`:** `A-08`, `A-09`, `A-10` (PR #94 `In Review`), and `A-11` remain pending final merge/confirmation.

---

## 2. Domain, Data, Behaviour Models & Architecture Trade-offs

- **Distributed Components:** `apps/core-backend`, `apps/ticketing-service`, `apps/occupancy-service`, `apps/notification-service`, `apps/web`, `packages/metro_common`, `simulators/payment-sim`, `simulators/disruption-sim`, `simulators/validator-sim`.
- **Key Architecture Trade-offs:**
  - *Database-per-service & UUID references (`NFR-004`, `NFR-032`):* Prevents cross-service coupling and enables independent deploy/restart (`NFR-003`).
  - *Sync vs Async (`NFR-010`, `NFR-011`):* Validation and purchases are synchronous with row-level locking and idempotency keys (`NFR-030`, `NFR-013`); disruptions, schedule changes, and validated-ticket notifications/occupancy updates propagate asynchronously via transactional outbox + RabbitMQ (`metro.events`).
  - *Transactional Consistency (`NFR-015`, `NFR-022`):* Outbox + inbox deduplication + payment reconciler prevent duplicate tickets, validations, or notifications under retries and crashes.
- **SDD Feature Specs (`.ai/sdd/specs/`):**
- `call-timeouts`
- `ci-local-check`
- `component-boundaries`
- `deterministic-fixtures`
- `domain-data-ownership`
- `duplicate-effects`
- `health-metrics`
- `notifications`
- `occupancy`
- `private-interfaces`
- `service-auth`
- `staff-usage-indicators`
- `ticket-purchase`
- `ticket-validation`
- `understandable-errors`
- **Versioned Interface Contracts (`contracts/`):** 25 contract/schema/generator files.

---

## 3. Traceability & Deployed Version Identity

- **Requirement-to-Test Traceability:** Automated `@pytest.mark.req(...)` markers across services, simulators, and system suites.
- **Commit & PR Traceability:** Enforced via `Req:`, `Agent:`, and `Human-Intervention:` commit trailers (`commit-trailers` CI job).
- **Traceability Matrix & Release Gate:** `MET-173` (`TRACE-01`, `In Review`) and `MET-187` (`REL-01`, `In Review`) consolidate end-to-end requirement coverage; `DEL-02` production deployment identity remains **Pending**.

---

## 4. AI Tools, Context, Autonomy & Verification Coverage

- **Tools, Context & Constraints:** `AGENTS.md` routes agents to `.ai/steering/`, `.ai/sdd/specs/`, and `docs/process/working-agreement.md`; documented in `docs/ai-evidence/agent-context.md` (`MET-150`) and `docs/ai-evidence/lifecycle.md` (`MET-149`).
- **AI Evidence Log (`docs/ai-evidence/log.csv`):** 71 rows recorded (`2026-12-06` to `2026-12-09`; `L3`=57, `edited`=9).
- **Verification Coverage Evidence (`docs/testing/` & `docs/benchmarks/`):**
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
- `docs/testing/nfr-015-consistency.md`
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
- `docs/benchmarks/notification-latency.md`

---

## 5. Pipeline, Infrastructure, Security, Monitoring & Recovery

- **CI/CD & Quality Gates:** `.github/workflows/ci.yml` and `scripts/ci-check.sh` enforce `ruff` lint/format, OpenAPI/AsyncAPI contract checks, `gitleaks`, `bandit`/`Trivy`, `commit-trailers`, per-component `pytest`, and image builds.
- **Infrastructure, Secrets & Recovery Evidence (`docs/deploy/`):**
- `docs/deploy/dev-environment.md`
- `docs/deploy/dev-host-setup.md`
- **Monitoring & Failure Diagnosis:** `/health/live`, `/health/ready`, Prometheus metrics (`NFR-071`), structured correlated logs (`NFR-070`), and single-component failure detection (`MET-127`).

---

## 6. Critical Analysis, Contributions, Effort & Limitations

- **Critical Analysis & Contributions:** Synthesized in `docs/ai-evidence/contributions.md` (`MET-174`), `docs/ai-evidence/human-intervention.md` (`MET-152`), and `MET-175` (`ANALYSIS-01`, `In Review`).
- **Explicit Limitations & Pending Items:**
  - `human_minutes` is recorded as `unknown` across `log.csv`, and pre-2026-12-06 commits carry no `log.csv` entries.
  - `MET-189` (`DEL-02` production deployment), `MET-175` (`ANALYSIS-01`), and `MET-170` (`DES-02`) remain upstream blockers before marking `DEL-03` final.
