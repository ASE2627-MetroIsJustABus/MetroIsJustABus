# Final Release Candidate & Requirement Coverage Review (REL-01)

- **Linear Issue:** [MET-187](https://linear.app/metroisjustabus-ase/issue/MET-187)
- **Candidate Commit:** `789c227`
- **Traceability Matrix Source Commit:** `789c227fbd2b`
- **Gate Verdict:** **BLOCKED**

---

## 1. Requirement & Evidence Coverage Snapshot (Criterion 1)

- **Original FR/NFR rows in traceability matrix:** 149 (expected 149)
- **Requirements with `@pytest.mark.req(...)` tests:** 92
- **Requirements referenced in verification/benchmark/deploy docs:** 89
- **Assumption decisions with repository records:** 12 / 14
- **Must (M) requirements total:** 113
- **Must (M) requirements verified with CI tests + evidence docs:** 37
- **Must (M) requirements lacking full `Done-with-evidence`:** 68
- **Must (M) state breakdown:** Done-with-evidence: 45, Implemented-no-evidence: 42, Pending: 10, Tests-only: 16

### Must (M) Requirements Without Full Passing Evidence

| ID | Linear | State | CI Tests | Evidence Docs | Gap |
|---|---|---|---|---|---|
| FR-001 | MET-5 | Implemented-no-evidence | 2 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-002 | MET-6 | Implemented-no-evidence | 3 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-003 | MET-7 | Tests-only | 2 | 0 | Tests-only: missing docs/testing evidence |
| FR-005 | MET-9 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-006 | MET-10 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-009 | MET-13 | Pending | 0 | 1 | Pending implementation and automated tests |
| FR-011 | MET-15 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-012 | MET-16 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-020 | MET-19 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-021 | MET-20 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-031 | MET-25 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-032 | MET-26 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-033 | MET-27 | Implemented-no-evidence | 4 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-034 | MET-28 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-035 | MET-29 | Tests-only | 2 | 0 | Tests-only: missing docs/testing evidence |
| FR-040 | MET-32 | Tests-only | 2 | 0 | Tests-only: missing docs/testing evidence |
| FR-041 | MET-33 | Implemented-no-evidence | 3 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-042 | MET-34 | Tests-only | 2 | 0 | Tests-only: missing docs/testing evidence |
| FR-043 | MET-35 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-044 | MET-36 | Tests-only | 2 | 0 | Tests-only: missing docs/testing evidence |
| FR-046 | MET-38 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-050 | MET-41 | Implemented-no-evidence | 2 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-051 | MET-42 | Implemented-no-evidence | 4 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-055 | MET-46 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-060 | MET-48 | Implemented-no-evidence | 2 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-061 | MET-49 | Implemented-no-evidence | 2 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-070 | MET-58 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-071 | MET-59 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-072 | MET-60 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-073 | MET-61 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-074 | MET-62 | Implemented-no-evidence | 2 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-075 | MET-63 | Tests-only | 4 | 0 | Tests-only: missing docs/testing evidence |
| FR-080 | MET-65 | Implemented-no-evidence | 2 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-082 | MET-67 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| FR-090 | MET-70 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-091 | MET-71 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-092 | MET-72 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-095 | MET-75 | Implemented-no-evidence | 2 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| FR-105 | MET-82 | Implemented-no-evidence | 0 | 0 | Missing CI tests and docs/testing evidence |
| NFR-001 | MET-83 | Implemented-no-evidence | 0 | 1 | Implemented-no-evidence: missing CI test coverage |
| NFR-002 | MET-84 | Implemented-no-evidence | 0 | 3 | Implemented-no-evidence: missing CI test coverage |
| NFR-005 | MET-87 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-010 | MET-89 | Implemented-no-evidence | 0 | 1 | Implemented-no-evidence: missing CI test coverage |
| NFR-011 | MET-90 | Implemented-no-evidence | 0 | 0 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-025 | MET-101 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| NFR-027 | MET-103 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-030 | MET-104 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| NFR-031 | MET-105 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-032 | MET-106 | Done-with-evidence | 0 | 4 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-051 | MET-114 | Implemented-no-evidence | 4 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| NFR-052 | MET-115 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-054 | MET-117 | Implemented-no-evidence | 0 | 0 | Missing CI tests and docs/testing evidence |
| NFR-060 | MET-121 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-072 | MET-127 | Implemented-no-evidence | 0 | 2 | Implemented-no-evidence: missing CI test coverage |
| NFR-073 | MET-128 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-081 | MET-130 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| NFR-082 | MET-131 | Implemented-no-evidence | 0 | 0 | Missing CI tests and docs/testing evidence |
| NFR-084 | MET-133 | Done-with-evidence | 0 | 2 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-085 | MET-134 | Tests-only | 1 | 0 | Tests-only: missing docs/testing evidence |
| NFR-087 | MET-136 | Implemented-no-evidence | 1 | 0 | Implemented-no-evidence: missing docs/testing evidence |
| NFR-090 | MET-138 | Done-with-evidence | 0 | 1 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-091 | MET-139 | Done-with-evidence | 0 | 2 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-092 | MET-140 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-093 | MET-141 | Done-with-evidence | 0 | 1 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-094 | MET-142 | Implemented-no-evidence | 0 | 2 | Implemented-no-evidence: missing CI test coverage |
| NFR-095 | MET-143 | Done-with-evidence | 0 | 1 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-096 | MET-144 | Done-with-evidence | 0 | 3 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-097 | MET-145 | Done-with-evidence | 0 | 1 | Tests exist outside CI; missing CI test execution and/or evidence doc |
| NFR-098 | MET-146 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-099 | MET-147 | Implemented-no-evidence | 0 | 0 | Missing CI tests and docs/testing evidence |
| NFR-100 | MET-148 | Pending | 0 | 0 | Pending implementation and automated tests |
| NFR-110 | MET-149 | Implemented-no-evidence | 0 | 1 | Implemented-no-evidence: missing CI test coverage |
| NFR-111 | MET-150 | Implemented-no-evidence | 0 | 0 | Missing CI tests and docs/testing evidence |
| NFR-112 | MET-151 | Implemented-no-evidence | 0 | 0 | Missing CI tests and docs/testing evidence |
| NFR-113 | MET-152 | Implemented-no-evidence | 0 | 0 | Missing CI tests and docs/testing evidence |
| NFR-114 | MET-153 | Implemented-no-evidence | 0 | 0 | Missing CI tests and docs/testing evidence |

---

## 2. Should & Could Dispositions (Criterion 2)

- **Optional disposition totals (36 total):** Deferred: 15, Excluded: 1, Implemented: 20

| ID | Priority | Title | Matrix State | Disposition | Rationale | Impact |
|---|---|---|---|---|---|---|
| FR-007 | Should | Filter schedules by date and time range | Implemented-no-evidence | **Implemented** | 1 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for core-backend, web; low residual documentation risk. |
| FR-008 | Should | Search lines and stops by name or identifier | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | Search lines and stops by name or identifier (Should) is unavailable in this candidate for core-backend, web; no mandatory obligation breached. |
| FR-014 | Should | List and filter active disruptions | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | List and filter active disruptions (Should) is unavailable in this candidate for core-backend, web; no mandatory obligation breached. |
| FR-022 | Should | View profiles and edit contact details | Implemented-no-evidence | **Deferred** | Only decision A-14 is recorded; docs/testing/nfr-055-security.md notes the passenger profile endpoint is not implemented in core-backend yet. | Passengers cannot view or edit contact profile details via API/UI in this candidate. |
| FR-023 | Should | Delete a passenger account and handle associated data | Implemented-no-evidence | **Deferred** | A-14 records identity edit constraints and A-09 (history retention) remains open; no deletion endpoint or automated test exists. | Self-service account deletion and cross-service anonymisation remain unavailable. |
| FR-024 | Should | Allow public network consultation without an account | Implemented-no-evidence | **Implemented** | 2 CI test file(s) present (Linear: Backlog); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for core-backend, web; low residual documentation risk. |
| FR-036 | Should | Confirm purchases, including asynchronous completion | Implemented-no-evidence | **Implemented** | 7 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for notification-service, ticketing-service, web; low residual documentation risk. |
| FR-037 | Should | Integrate a simulated payment step | Implemented-no-evidence | **Implemented** | 3 CI test file(s) present (Linear: In Review); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for simulators, ticketing-service, web; low residual documentation risk. |
| FR-047 | Should | Record failed validation attempts for audit | Tests-only | **Implemented** | 1 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for ticketing-service; low residual documentation risk. |
| FR-048 | Should | Configure validity rules by ticket type | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | Configure validity rules by ticket type (Should) is unavailable in this candidate for ticketing-service; no mandatory obligation breached. |
| FR-053 | Should | Show expected crowding based on historical boardings | Implemented-no-evidence | **Deferred** | ADR A-11 approves the coarse public crowding policy, but docs/testing/a11-public-crowding-review.md states historical algorithm, rules, and API/UI implementation remain prerequisites. | Passengers and visitors do not receive historical expected-crowding levels on public views. |
| FR-065 | Should | Expand subscriptions and deduplicate overlapping matches | Done-with-evidence | **Implemented** | 3 CI test file(s) and 1 evidence doc(s) (Linear: Done). | Delivered and verified in notification-service; enhances v1 capability without scope drift. |
| FR-067 | Should | Provide a passenger notification inbox and history | Done-with-evidence | **Implemented** | 2 CI test file(s) and 2 evidence doc(s) (Linear: Done). | Delivered and verified in notification-service, web; enhances v1 capability without scope drift. |
| FR-076 | Could | Schedule changes to take effect in the future | Pending | **Excluded** | Listed under 'Future Features (v2+)' ('Scheduled future-dated network changes') in .ai/steering/product.md; no implementation or tests exist in v1. | Staff network/schedule changes apply directly; future-dated cutovers are out of v1 scope. |
| FR-083 | Should | Show aggregated boarding and ticket-sales indicators | Implemented-no-evidence | **Implemented** | 2 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for occupancy-service, ticketing-service, web; low residual documentation risk. |
| FR-084 | Should | Look up tickets and validation history for support | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | Look up tickets and validation history for support (Should) is unavailable in this candidate for ticketing-service, web; no mandatory obligation breached. |
| FR-094 | Should | Plan disruptions with a future start | Implemented-no-evidence | **Implemented** | 2 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for core-backend, web; low residual documentation risk. |
| FR-096 | Should | Simulate disruptions through the staff interface | Implemented-no-evidence | **Implemented** | 2 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for simulators, core-backend; low residual documentation risk. |
| FR-104 | Should | Allow staff to query historical data | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | Allow staff to query historical data (Should) is unavailable in this candidate for web; no mandatory obligation breached. |
| NFR-016 | Should | Retain failed events for inspection and recovery | Done-with-evidence | **Implemented** | 4 CI test file(s) and 1 evidence doc(s) (Linear: Backlog). | Delivered and verified in cross-cutting; enhances v1 capability without scope drift. |
| NFR-023 | Should | Keep consultation available when supporting services fail | Done-with-evidence | **Implemented** | 1 CI test file(s) and 2 evidence doc(s) (Linear: Backlog). | Delivered and verified in core-backend, web; enhances v1 capability without scope drift. |
| NFR-024 | Should | Display degraded or stale information visibly | Done-with-evidence | **Implemented** | 1 CI test file(s) and 2 evidence doc(s) (Linear: Backlog). | Delivered and verified in core-backend, web; enhances v1 capability without scope drift. |
| NFR-026 | Should | Confirm and measure the proposed availability target | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | Confirm and measure the proposed availability target (Should) is unavailable in this candidate for ticketing-service, core-backend; no mandatory obligation breached. |
| NFR-033 | Should | Store UTC timestamps and display local time | Implemented-no-evidence | **Implemented** | 4 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for cross-cutting; low residual documentation risk. |
| NFR-040 | Should | Measure the proposed read latency target | Implemented-no-evidence | **Deferred** | A-10 defines the dataset and offered-load profile (tests/performance/test_a10_profile.py), but docs/benchmarks/a10-review.md records that read latency targets and benchmarks remain open. | Read latency p95 (<500 ms proposed) is not yet benchmarked under A-10 load. |
| NFR-041 | Should | Measure the proposed validation latency target | Implemented-no-evidence | **Implemented** | 2 CI test file(s) present (Linear: Backlog); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for ticketing-service; low residual documentation risk. |
| NFR-042 | Should | Measure the proposed notification delay target | Implemented-no-evidence | **Implemented** | 1 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for notification-service; low residual documentation risk. |
| NFR-043 | Should | Define and verify peak-load behaviour | Implemented-no-evidence | **Deferred** | A-10 defines the offered-load profile, but docs/benchmarks/a10-review.md states peak-load targets and compliance remain unverified. | System behaviour and headroom under peak-load saturation are unverified. |
| NFR-044 | Could | Support horizontal scaling of stateless components | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | Support horizontal scaling of stateless components (Could) is unavailable in this candidate for cross-cutting; no mandatory obligation breached. |
| NFR-053 | Should | Authenticate inter-component calls | Done-with-evidence | **Implemented** | 10 CI test file(s) and 2 evidence doc(s) (Linear: Done). | Delivered and verified in cross-cutting; enhances v1 capability without scope drift. |
| NFR-057 | Should | Audit staff changes | Implemented-no-evidence | **Implemented** | 1 CI test file(s) present (Linear: Backlog); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for cross-cutting; low residual documentation risk. |
| NFR-061 | Should | Verify WCAG 2.1 Level AA accessibility | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | Verify WCAG 2.1 Level AA accessibility (Should) is unavailable in this candidate for web; no mandatory obligation breached. |
| NFR-062 | Could | Define the interface language and externalise text | Pending | **Deferred** | Portuguese localisation is listed under 'Future Features (v2+)' in .ai/steering/product.md; only English i18n conventions are defined without automated verification. | Multi-language UI switching is deferred beyond v1; UI stays English-only. |
| NFR-063 | Should | Show understandable errors without technical internals | Done-with-evidence | **Implemented** | 8 CI test file(s) and 1 evidence doc(s) (Linear: Done). | Delivered and verified in cross-cutting; enhances v1 capability without scope drift. |
| NFR-086 | Should | Agree coverage thresholds and additional verification | Pending | **Deferred** | No automated tests or runtime implementation verified (Linear: Backlog). | Agree coverage thresholds and additional verification (Should) is unavailable in this candidate for cross-cutting; no mandatory obligation breached. |
| NFR-088 | Should | Manage database changes with versioned migrations | Implemented-no-evidence | **Implemented** | 1 CI test file(s) present (Linear: Done); standalone docs/testing evidence file pending. | Functionality implemented and tested in CI for cross-cutting; low residual documentation risk. |

---

## 3. Assumption Decisions (`A-01` to `A-14`) & Technical Review (Criterion 3)

| Decision | Repo Record | Linear / Matrix | Files |
|---|---|---|---|
| A-01 | Recorded | Done / Pending | `.ai/steering/decisions/A-01-schedule-variants.md` |
| A-02 | Recorded | Done / Pending | `.ai/steering/decisions/A-02-disruption-sources.md` |
| A-03 | Recorded | Done / Pending | `.ai/steering/decisions/A-03-boarding-attribution.md` |
| A-04 | Recorded | Backlog / Implemented-no-evidence | `.ai/steering/decisions/A-04-simulated-payment-scope.md` |
| A-05 | Recorded | Backlog / Pending | `docs/decisions/a05-a13-validation-input-context.md` |
| A-06 | Recorded | Done / Done-with-evidence | `.ai/steering/decisions/A-06-notification-channels.md` |
| A-07 | Recorded | Done / Pending | `.ai/steering/decisions/A-07-staff-roles.md` |
| A-08 | Pending | Backlog / Pending | — |
| A-09 | Pending | Backlog / Pending | — |
| A-10 | Recorded | Backlog / Implemented-no-evidence | `.ai/steering/decisions/A-10-network-size-and-performance-load.md` |
| A-11 | Recorded | Backlog / Implemented-no-evidence | `.ai/steering/decisions/A-11-public-expected-crowding.md` |
| A-12 | Recorded | Backlog / Implemented-no-evidence | `.ai/steering/decisions/A-12-ticket-transfers-and-refunds.md` |
| A-13 | Recorded | Backlog / Pending | `docs/decisions/a05-a13-validation-input-context.md` |
| A-14 | Recorded | Done / Pending | `.ai/steering/decisions/A-14-identity-edit-limits.md` |

### Architecture Trade-offs & Original-Brief Obligations

- **Communication protocols (NFR-011)** (`docs/decisions/nfr-011-communication-protocols.md`): Synchronous REST/JSON over HTTP for user queries/commands; asynchronous RabbitMQ topic exchange (metro.events) for domain events.
- **Cross-component consistency (NFR-015)** (`docs/testing/nfr-015-consistency.md`): Transactional outbox + idempotent inbox tables per service instead of 2PC/sagas; strong consistency inside validation/purchase DBs, eventual consistency across consumers.
- **Private data ownership (NFR-004, NFR-032)** (`docs/architecture/entity-ownership.json`): Dedicated PostgreSQL databases per service with UUID-only cross-service references; no shared schemas or foreign keys.
- **Original brief coverage:** 78 FR + 71 NFR = 149 / 149 requirements; 45 / 113 Musts at `Done-with-evidence`. Unresolved mandatory obligations cannot be waived; A-12 excludes optional v2 extensions only.

### Contract Compatibility, Secrets/Persistence & Monitoring/Recovery

- **Contracts:** 3 OpenAPI spec(s), 3 event contract file(s), consistency rules present=True.
  - Contract gap: core-backend and notification-service OpenAPI schemas are served dynamically rather than committed as static files.
  - Contract gap: payment-sim error responses use its contracted shape rather than the platform correlationId envelope.
- **Secrets & Persistence:** compose=True, dev_stack=True, prod_override=True, gitleaks=True, prod_provisioned=False; pattern: *_FILE / Swarm & Compose file secrets (no plaintext secrets in git).
  - Env/persistence gap: Production VM/Swarm is not provisioned yet (NFR-095 / MET-141).
  - Env/persistence gap: Only ticketing-service runs migrations as a pre-deploy job; other DB services migrate on container startup.
- **Monitoring & Recovery:** prometheus=True, runbook=True, alerts=HighErrorRate, NotificationFailures, OutboxBacklog, OutboxMetricsUnavailable, QueueBacklog, ServiceDown.
  - Ops gap: No centralised log aggregation (e.g., Loki); operators inspect per-container logs by correlation_id.
  - Ops gap: payment-sim does not log X-Correlation-Id (docs/operations/runbook.md).
  - Ops gap: No automated stack-wide rollback (only Swarm per-service rollback on update failure).

### Unresolved Defects & Code-vs-Spec Differences

- **Validation idempotency key** (`docs/architecture/behaviour-models.md`): Spec: TV-REQ-01: a request is sent "with an idempotency key" | Code: The key is optional; without it there is no deduplication (`tickets/api/views.py` (`extract_optional_idempotency_key`))
- **Ticket expiry and cancellation** (`docs/architecture/behaviour-models.md`): Spec: FR-035 lifecycle includes EXPIRED and CANCELLED | Code: Transitions exist (`expire_ticket`, `cancel_ticket`) but nothing calls them; expiry only rejects at validation (`tickets/lifecycle.py`, `tickets/validity.py`)
- **Disruption status over time** (`docs/architecture/behaviour-models.md`): Spec: FR-094: status follows the operating period | Code: The stored status changes only on writes; the effective status is computed on read; no event when a period starts or ends (`disruptions/selectors.py`)
- **Notification consumption failures** (`docs/architecture/behaviour-models.md`): Spec: tech-stack.md: retries and a dead-letter queue (NFR-016) | Code: Any exception is nacked straight to the DLQ: no retry, no replay command (occupancy has retry queues) (`notifications/events/consumer.py`)
- **Errors while a dependency is down** (`docs/architecture/behaviour-models.md`): Spec: conventions.md: 503 for an unavailable dependency | Code: `GET /ticket-types` with the database down answered `500 INTERNAL_ERROR` (MET-127 live run) (ticketing error handling)
- **Append-only ticket history** (`docs/architecture/behaviour-models.md`): Spec: FR-035: append-only `TicketStateChange` | Code: Database-level UPDATE/DELETE blocking is "task T-04, not done yet" (model docstring) (`tickets/models.py`)
- **Open implementation / defect item** (`docs/architecture/behaviour-models.md`): **Not implemented:** ticket expiry and cancellation flows; an event when a disruption period starts or ends; notification retry and DLQ replay; pre-deploy migration jobs for services other than `ticketing-service` and automatic stack-wide rollback in `deploy-dev`.
- **Open implementation / defect item** (`docs/architecture/behaviour-models.md`): **Defects to fix in code:** the 500 instead of 503 during a database outage ([MET-127 finding](../testing/nfr-072-failure-detection.md)) and `payment-sim` not logging `correlationId`.
- **Review of the tested endpoints (Open) — `apps/core-backend/disruptions` (`description`), `apps/ticketing-service/ticket_types` (`description`, `terms`)** (`docs/testing/nfr-055-security.md`): Free-text fields without a maximum length and a free-form JSON field on staff-only endpoints [Deferred]
- **ZAP 20020 (re-run) (High) — nginx 1.31.7** (`docs/testing/nfr-055-security.md`): CVE-2026-113425 (mail proxy), CVE-2026-118899 (request body over TLS 1.3), CVE-2026-123007 (HTTP/2 flow control); fixed upstream in 1.31.9+/1.30.7+, but no `nginx-unprivileged` image newer than 1.31.7 is published [Accepted, follow-up]
- **ZAP 10055 CSP: Failure to Define Directive with No Fallback (Medium) — `apps/web/nginx.conf`** (`docs/testing/nfr-055-security.md`): The CSP lacks directives without a `default-src` fallback (`form-action`, `base-uri`) [Deferred]
- **ZAP 90004 COEP/COOP/CORP missing; 10063 Permissions-Policy not set (Low) — `apps/web/nginx.conf`** (`docs/testing/nfr-055-security.md`): Missing isolation headers [Deferred]
- **ZAP 10036 Server header leaks version (Low) — `apps/web/nginx.conf`** (`docs/testing/nfr-055-security.md`): `Server: nginx/<version>` [Deferred]
- **Trivy image scan (local, not in CI) (1 CRITICAL / 26 HIGH) — web runner base `nginx-unprivileged:1.31.7-alpine` (OS packages)** (`docs/testing/nfr-055-security.md`): Alpine package vulnerabilities; 0 in nginx itself by Trivy's data (before the fix: 9 CRITICAL / 96 HIGH) [Recorded, follow-up (team decision)]
- **Trivy image scan (local, not in CI) (2 CRITICAL / 33 HIGH (24 without a fix yet)) — `python:3.13-slim-bookworm` (core-backend, ticketing-service, notification-service, payment-sim)** (`docs/testing/nfr-055-security.md`): OS and bundled-package vulnerabilities; the base is pinned by tag only, not by digest as conventions.md requires [Recorded, follow-up (team decision)]

---

## 4. Integrated Journeys, Build Artefacts & Limitations (Criterion 4)

| Journey / Check | Kind | Outcome | Evidence Doc | Result Artefact | Details |
|---|---|---|---|---|---|
| E2E-05 | normal | **passed** | `docs/testing/e2e-05-subscriptions-disruptions-notifications.md` | — | Markdown scenario & test references recorded (no standalone JSON artefact). |
| E2E-06 | failure | **documented** | `docs/testing/e2e-06-notification-outage-recovery.md` | — | Markdown scenario & test references recorded (no standalone JSON artefact). |
| E2E-07 | security | **documented** | `docs/testing/e2e-07-staff-auth-and-passenger-isolation.md` | — | Markdown scenario & test references recorded (no standalone JSON artefact). |
| DATA-01 | failure | **passed** | `docs/testing/data01-deterministic-fixtures.md` | `docs/testing/data01-final.json` | result=passed |
| NFR-001 | normal | **documented** | `docs/testing/nfr-001-distributed-architecture.md` | — | Markdown scenario & test references recorded (no standalone JSON artefact). |
| NFR-002 | normal | **passed** | `docs/testing/nfr-002-component-boundaries.md` | `docs/testing/nfr-002-review-fixed-verified.json` | result=passed (2026-12-08T01:14:48.584286+00:00) |
| NFR-003 | deployment | **passed** | `docs/testing/nfr-003-independent-components.md` | `docs/testing/nfr-003-independent-components/results.json` | result=passed (2026-12-08T16:00:02.960630+00:00) |
| NFR-004 | security | **passed** | `docs/testing/nfr-004-private-interfaces.md` | `docs/testing/nfr-004-local.json` | result=passed |
| NFR-010 | normal | **documented** | `docs/testing/nfr-010-sync-async.md` | `docs/testing/nfr-010-sync-async/results.json` | Recorded 3 scenario section(s) (2026-12-08T03:00:05.831729+00:00) |
| NFR-012 | failure | **documented** | `docs/testing/nfr-012-timeouts.md` | `docs/testing/nfr-012-timeouts/final/results.json` | Recorded 4 scenario section(s) (2026-12-07T17:56:38.920820+00:00) |
| NFR-013 | failure | **documented** | `docs/testing/nfr-013-retry-safety.md` | — | Markdown scenario & test references recorded (no standalone JSON artefact). |
| NFR-014 | failure | **documented** | `docs/testing/nfr-014-message-ordering.md` | — | Markdown scenario & test references recorded (no standalone JSON artefact). |
| NFR-015 | failure | **passed** | `docs/testing/nfr-015-consistency.md` | `docs/testing/nfr-015-consistency/results.json` | result=passed (2026-12-08T20:25:30.830784+00:00) |
| NFR-020 | failure | **passed** | `docs/testing/nfr-020-component-isolation.md` | `docs/testing/nfr-020-component-isolation.json` | result=passed (2026-12-09T12:47:02.495383+00:00) |
| NFR-022 | failure | **passed** | `docs/testing/nfr-022-duplicate-effects.md` | `docs/testing/met98-worktree-validation.json` | result=passed |
| NFR-053 | security | **passed** | `docs/testing/nfr-053-service-authentication.md` | `docs/testing/nfr-053-final.json` | result=passed (2026-12-07T14:34:52.736541+00:00) |
| NFR-071 | normal | **documented** | `docs/testing/nfr-071-health-metrics.md` | `docs/testing/nfr-071-health-metrics/results.json` | Recorded 6 scenario section(s) (2026-12-07T20:37:13.952036+00:00) |
| NFR-072 | failure | **passed** | `docs/testing/nfr-072-failure-detection.md` | `docs/testing/nfr-072-failure-detection/final/results.json` | result=passed (2026-12-08T20:11:37.962621+00:00) |
| NFR-083 | normal | **passed** | `docs/testing/nfr-083-interface-contracts.md` | `docs/testing/nfr-083-final.json` | result=passed (2026-12-07T13:41:33.192445+00:00) |
| NFR-096 | deployment | **passed** | `docs/testing/nfr-096-containerisation.md` | `docs/testing/nfr-096-containerisation.json` | pass; 85/85 checks passed (2026-12-09T10:16:33.583571Z) |
| A11-PUBLIC-CROWDING-REVIEW | normal | **documented** | `docs/testing/a11-public-crowding-review.md` | — | Verification report present in docs/testing/. |
| A12-TICKET-SCOPE-REVIEW | normal | **documented** | `docs/testing/a12-ticket-scope-review.md` | — | Verification report present in docs/testing/. |
| FR-004-PUBLISHED-SCHEDULES | normal | **documented** | `docs/testing/fr-004-published-schedules.md` | — | Verification report present in docs/testing/. |
| FR-093-DISRUPTION-PROPAGATION | normal | **documented** | `docs/testing/fr-093-disruption-propagation.md` | — | Verification report present in docs/testing/. |
| NFR-032-ENTITY-OWNERSHIP | normal | **documented** | `docs/testing/nfr-032-entity-ownership.md` | — | Verification report present in docs/testing/. |
| NFR-050-AUTHZ-MATRIX | normal | **documented** | `docs/testing/nfr-050-authz-matrix.md` | — | Verification report present in docs/testing/. |
| NFR-055-SECURITY | normal | **documented** | `docs/testing/nfr-055-security.md` | — | Verification report present in docs/testing/. |
| NFR-063-ERRORS | normal | **documented** | `docs/testing/nfr-063-errors.md` | — | Verification report present in docs/testing/. |
| NFR-070-CORRELATED-LOGS | normal | **documented** | `docs/testing/nfr-070-correlated-logs.md` | — | Verification report present in docs/testing/. |
| NFR-080-UNIT-TESTS | normal | **documented** | `docs/testing/nfr-080-unit-tests.md` | — | Verification report present in docs/testing/. |
| NFR-084-STATIC-ANALYSIS | normal | **documented** | `docs/testing/nfr-084-static-analysis.md` | — | Verification report present in docs/testing/. |
| NFR-090-FULL-SYSTEM-PIPELINE | normal | **documented** | `docs/testing/nfr-090-full-system-pipeline.md` | — | Verification report present in docs/testing/. |
| NFR-091-QUALITY-GATES-ARTEFACTS | normal | **documented** | `docs/testing/nfr-091-quality-gates-artefacts.md` | — | Verification report present in docs/testing/. |
| NFR-095-SELF-HOSTED-RUNNER | normal | **documented** | `docs/testing/nfr-095-self-hosted-runner.md` | — | Verification report present in docs/testing/. |

### Candidate Build Artefacts

- **Promotion gates configured (`deploy/promotion-gates.yml`):** True

| Component | Target Image Reference | Build Status |
|---|---|---|
| core-backend | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/core-backend:789c227` | Defined in ci.yml build-images (built on CI push/PR) |
| notification-service | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/notification-service:789c227` | Defined in ci.yml build-images (built on CI push/PR) |
| occupancy-service | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/occupancy-service:789c227` | Defined in ci.yml build-images (built on CI push/PR) |
| ticketing-service | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/ticketing-service:789c227` | Defined in ci.yml build-images (built on CI push/PR) |
| payment-sim | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/payment-sim:789c227` | Defined in ci.yml build-images (built on CI push/PR) |
| validator-sim | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/validator-sim:789c227` | Defined in ci.yml build-images (built on CI push/PR) |
| disruption-sim | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/disruption-sim:789c227` | Defined in ci.yml build-images (built on CI push/PR) |
| web | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/web:789c227` | Defined in ci.yml build-images (built on CI push/PR) |

### Accepted Limitations

- A-04: Payment processing uses payment-sim rather than a real payment gateway.
- A-06: External notifications use sandboxed Mailpit SMTP; SMTP delivery is at-least-once and not guaranteed deduplicated after uncertain send.
- A-10: Academic dataset and load profile approved, but latency/error thresholds and peak-load compliance remain unconfirmed.
- A-11: Public coarse historical crowding policy approved, but algorithm/freshness rules and public API/UI remain incomplete.
- A-12: Issued-ticket transfers/gifting, business refunds, beneficiary purchase, and new interchange features are excluded from academic v1 scope.
- Production VM/Swarm is not yet provisioned; deployment verification covers local Compose and dev Swarm host exercise only.

---

## 5. Open Blockers & Release Outcome (Criterion 5)

- **BLOCKER:** Unrecorded assumption decisions in repo: A-08, A-09.
- **BLOCKER:** 76 Must (M) requirement(s) lack verified Done-with-evidence coverage (examples: FR-001, FR-002, FR-003, FR-005, FR-006, FR-009, FR-011, FR-012).
- **BLOCKER:** Production environment/VM is not yet provisioned (NFR-093 / NFR-095).
- **BLOCKER:** 15 unresolved code-vs-spec / security follow-up item(s) recorded.
