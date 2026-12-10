# Individual Defence Preparation Guide (DEL-06)

- **Linear Issue:** [MET-193](https://linear.app/metroisjustabus-ase/issue/MET-193)
- **Related Planning Key:** `DEL-05` (`MET-192` — defence slot registration)
- **Final Report Rehearsal Status:** **Pending** (awaiting `MET-190` / `DEL-03` final merge and `MET-192` booked date)

---

## 1. Whole-System Rehearsal Matrix (All Members)

| Topic | Key Takeaway | Authoritative Evidence |
|---|---|---|
| **Requirements & Assumptions** | Distinguish Brief v1.0 obligations from v0.2 (A) assumptions and A-01..A-14 ADRs. | `.ai/steering/product.md`, `.ai/steering/decisions/`, `docs/decisions/` |
| **Architecture** | 4 Django/DRF services + React web + 3 simulators; sync vs async boundaries. | `docs/testing/nfr-001-distributed-architecture.md`, `docs/testing/nfr-010-sync-async.md` |
| **Data Ownership** | Database-per-service; UUID references only; no cross-service foreign keys or DB reads. | `docs/architecture/entity-ownership.json`, `docs/testing/nfr-004-private-interfaces.md` |
| **APIs & Events** | Versioned OpenAPI (/api/*/v1/*) and AsyncAPI/JSON Schema events on metro.events. | `contracts/`, `docs/testing/nfr-083-interface-contracts.md` |
| **Consistency** | Strong row-locked validation/purchase transactions + cross-component outbox/inbox. | `docs/decisions/nfr-030-ticket-validation-consistency.md`, `docs/testing/nfr-013-retry-safety.md` |
| **Tests** | @pytest.mark.req traceability across unit, integration, contract, and system suites. | `docs/testing/nfr-080-unit-tests.md`, `docs/testing/nfr-055-security.md` |
| **Pipeline** | ci.yml & scripts/ci-check.sh: ruff, contracts, gitleaks, bandit/Trivy, trailers, tests. | `.github/workflows/ci.yml`, `scripts/ci-check.sh` |
| **Infrastructure** | Docker Swarm dev stack (16 services), idempotent host setup, secrets via *_FILE. | `deploy/stack/dev.yml`, `docs/deploy/dev-host-setup.md`, `docs/deploy/dev-environment.md` |
| **Failure Recovery** | Outbox/inbox deduplication, payment reconciler, DLQ handling, and 503 degradation. | `docs/testing/nfr-022-duplicate-effects.md`, `docs/testing/e2e-06-notification-outage-recovery.md` |

---

## 2. Core Defence Q&A Themes

### 2.1 Concurrency vs Idempotency
- **Question:** How do concurrency control and idempotency differ in ticket validation and purchase?
- **Answer:** Concurrency control (SELECT FOR UPDATE inside transaction.atomic(), FR-046/NFR-030) prevents two parallel requests from spending the same ticket journey twice. Idempotency (Idempotency-Key UUID with DB UniqueConstraint + payload hash, FR-045/NFR-013) ensures safe network retries replay the first terminal outcome without re-charging or re-validating.
- **Evidence:** `docs/decisions/nfr-030-ticket-validation-consistency.md`, `docs/testing/nfr-013-retry-safety.md`

### 2.2 Estimated Occupancy Limitations
- **Question:** Why is bus occupancy an estimate and what are its limitations?
- **Answer:** Entrance validators record stop-level boardings without line or trip IDs (A-13), so occupancy-service attributes boardings probabilistically across candidate departures (A-03). Per Principle 9, occupancy is always presented as an estimate—never real-time telemetry or proof of over-capacity.
- **Evidence:** `.ai/steering/decisions/A-03-boarding-attribution.md`, `docs/decisions/a05-a13-validation-input-context.md`

### 2.3 Source-Mandated vs Team-Derived Requirements
- **Question:** How do you separate teaching-staff requirements from team-derived refinements?
- **Answer:** Course Project Brief v1.0 defines core functional/architectural/verification obligations without fixing numerical SLOs (such as 500 ms, 1 s, 30 s, or 80% coverage). Requirements v0.2 marks team assumptions with (A) and preserves M/S/C priorities, while A-01..A-14 ADRs document team choices.
- **Evidence:** `.ai/steering/decisions/`, `docs/testing/a12-ticket-scope-review.md`

### 2.4 Actual AI Successes and Failures
- **Question:** Where did AI agents succeed, where did they fail, and which controls caught issues?
- **Answer:** Agents accelerated boilerplate, tests, contracts, and local DinD verification, but human PR review caught multi-defect domain gaps (e.g., MET-41, MET-46), nginx upstream caching (MET-84), and unrun gates (addressed by scripts/ci-check.sh). CI gates (ruff, gitleaks, commit-trailers) and planted-fault tests caught regressions; human_minutes remains unknown across log.csv.
- **Evidence:** `docs/ai-evidence/lifecycle.md`, `docs/ai-evidence/human-intervention.md`, `docs/ai-evidence/log.csv`

---

## 3. Per-Member Rehearsal & Attendance Tracking

| Member (GitHub Handle) | Whole-System Rehearsal | Final Report Review | Actual Defence Attendance |
|---|---|---|---|
| `Eevuskha` | Pending | Pending | Pending (slot via `DEL-05`) |
| `Lostirsan` | Pending | Pending | Pending (slot via `DEL-05`) |
| `alexwfaustino` | Pending | Pending | Pending (slot via `DEL-05`) |
| `jpx2026` | Pending | Pending | Pending (slot via `DEL-05`) |
| `judigive-prog` | Pending | Pending | Pending (slot via `DEL-05`) |

---

## 4. Preparation Gaps & Resolution

- **Gap 1 — Final report & system freeze:** Joint rehearsal of the complete final report depends on `MET-190` (`DEL-03`) and upstream `In Review` PRs merging to `main`.
- **Gap 2 — Booked defence date:** Actual attendance tracking remains `Pending` until `DEL-05` (`MET-192`) confirms the Inforestudante defence slot.
