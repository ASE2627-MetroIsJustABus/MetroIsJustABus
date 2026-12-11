# Ticketing and Validation Service test coverage

The [Linear component view](https://linear.app/metroisjustabus-ase/team/MET/issue-label/ticketing%20and%20validation%20service) is the source for the 41 issue IDs below. The [purchase scenarios](ticket-purchase/requirements.md#8-acceptance-scenarios) and [validation test tasks](ticket-validation/tasks.md#validation-tasks) define the detailed acceptance cases.

## Run the suites

CI runs each suite in its own environment with Python 3.13. The ticketing suite uses PostgreSQL, including the concurrent purchase test. The payment simulator uses its SQLite backend. Both use Django's test databases. Use disposable database credentials and test-only secret files. The [CI jobs](../../../.github/workflows/ci.yml) list the environment variables for each service.

Run from the repository root after preparing those environment variables:

```sh
uv run --locked --directory apps/ticketing-service --group contracts --with pytest --with pytest-django pytest --no-migrations
uv run --locked --directory simulators/payment-sim --with pytest --with pytest-django pytest --no-migrations
```

Use `-m unit` for the ticketing HTTP client tests without connecting to PostgreSQL. The applications currently have models and empty migration packages. `--no-migrations` creates the test tables from the models. Once the application migrations are committed, run these suites through the migrations and remove the flag from the commands and CI.

## Linear issues and acceptance cases

**Automated** means an executable case exercises the current service behavior. **Partial** lists what runs and what remains. **Planned** records the acceptance case for an unimplemented flow. **Decision** records evidence to gather when the team confirms the assumption.

| Linear | Requirement | Status | Verification |
| --- | --- | --- | --- |
| MET-24 | FR-030 | Partial | Seed and list two offers with different prices and conditions. Add validity periods, usage rules and journey-limit fixtures when the rule model exists. |
| MET-25 | FR-031 | Automated | The public catalogue exposes prices and conditions, excludes retired types and returns the next page by cursor. |
| MET-26 | FR-032 | Automated | Buy an active offer. Check the issued ticket and reject unknown, retired and repriced offers before contacting payment. |
| MET-27 | FR-033 | Automated | Replay completion after retirement, reject changed payloads under the same key and race ten requests on PostgreSQL. Assert one purchase, ticket, state change and outbox event. |
| MET-28 | FR-034 | Planned | Seed two passengers, tickets and validation attempts. Assert each passenger sees only their tickets and their own newest-first history. |
| MET-29 | FR-035 | Partial | Assert one purchase-to-issued history record. Exercise subsequent lifecycle transitions and verify append-only storage once implemented. |
| MET-30 | FR-036 | Partial | Read PENDING via GET, explicitly finalize the purchase and read COMPLETED. Exercise the reconciler and asynchronous notification once wired. |
| MET-31 | FR-037 | Partial | Exercise simulator approval, decline, slow response, transient error and replay through its API. Verify the HTTP client and pending behavior on uncertain payment. Add the live cross-service recovery scenario when the reconciler is available. |
| MET-32 | FR-040 | Planned | An authenticated validator submits a ticket, validator and use time. Resolve the stop and exercise missing and unknown inputs under the agreed API. |
| MET-33 | FR-041 | Planned | Evaluate validity from rules, ticket state and usage history with a fixed clock. Cover expiry and exhausted journeys. |
| MET-34 | FR-042 | Planned | Return a reason for a rejected validation. Verify that rejection leaves entitlement unchanged. |
| MET-35 | FR-043 | Planned | Accept a valid tap and persist the validation record with the agreed stop, device and timestamp fields. |
| MET-36 | FR-044 | Planned | Accept a validation and assert the state change and remaining journeys are consistent with the validated ticket type. |
| MET-37 | FR-045 | Planned | Replay the same validator request and assert one validation record and one entitlement change. |
| MET-38 | FR-046 | Planned | Race distinct requests for the last journey on PostgreSQL. Assert one acceptance and no negative entitlement. |
| MET-39 | FR-047 | Planned | Reject a validation and verify an audit record exists while the ticket and success-event outbox stay unchanged. |
| MET-40 | FR-048 | Automated | Configure validity rules for two types and verify their differing results and boundary times under the approved rule table. [`test_fr048_configurable_validity.py`](../../../apps/ticketing-service/tickets/tests/test_fr048_configurable_validity.py): two new types created through the staff API, half-open boundaries, snapshot after an edit; 10 passed on PostgreSQL (2026-12-09). Gap: unknown terms keys are accepted ([fr-048-configurable-validity.md](../../../docs/testing/fr-048-configurable-validity.md)). |
| MET-42 | FR-051 | Planned | Deliver a successful validation for a shared stop. Verify estimated boarding attribution across candidate trips and the fallback for missing history. |
| MET-65 | FR-080 | Automated | Create, edit, and retire a ticket type through the staff API. Verify validation, RBAC, catalogue visibility, and audit-safe preservation. |
| MET-66 | FR-081 | Automated | Preserve original terms, price, and currency across staff edits and retirement for PENDING purchases, issued/active tickets, and subsequent validations. |
| MET-67 | FR-082 | Planned | Seed usage and validation records across several dates and outcomes. Exercise each supported filter and verify matching results. |
| MET-68 | FR-083 | Automated | Compare the staff stop-by-hour boarding (`/api/occupancy/v1/staff/usage/stop-hours`) and ticket-sales per type (`/api/ticketing/v1/staff/usage/sales`) indicators with independently counted fixture records over all-time and bounded `[from, to]` windows, verifying preserved issued prices (`FR-081`), excluded `PENDING`/`FAILED` purchases, `0`-sale `ACTIVE`/`RETIRED` types, and explicit `period`/`grouping` metadata. |
| MET-69 | FR-084 | Automated | Verify a staff support lookup can find a ticket and its validation history. Check authorization and record visibility. [`test_staff_ticket_lookup.py`](../../../apps/ticketing-service/tickets/tests/test_staff_ticket_lookup.py): `GET staff/tickets/{id}` and `/validations`, staff only (401/403/404), history equal to the database, no personal data, bounded queries; 11 passed on PostgreSQL (2026-12-09). [Evidence](../../../docs/testing/fr-084-staff-ticket-lookup.md). |
| MET-78 | FR-101 | Planned | Call each staff endpoint as unauthenticated, passenger and staff identities. Verify only authorized staff can act. |
| MET-79 | FR-102 | Partial | Verify another passenger's purchase returns 404 and each passenger has their own idempotency scope. Extend the isolation checks to tickets and validation history. |
| MET-92 | NFR-013 | Partial | Retry purchases and simulated charges, including timeouts and transient errors. Add validation and broker redelivery cases once the consumers exist. |
| MET-98 | NFR-022 | Partial | Inject an outbox write failure and verify transactional rollback and a single issuance on retry. Add connection-loss and message redelivery cases across components. |
| MET-102 | NFR-026 | Partial | Target 99.5 %/month **still proposed** ([decision record](../../../docs/decisions/nfr-026-availability-target.md)). Probe and calculation in [`availability.py`](../../../tests/system/availability.py), 30 unit tests in [`test_nfr026_availability.py`](../../../tests/system/tests/test_nfr026_availability.py); short local monitoring exercise ([evidence](../../../docs/testing/nfr-026-availability.md)), not a monthly result. Remaining: team confirmation, a probe off the production host and an observed calendar month in production. |
| MET-104 | NFR-030 | Planned | Observe the ticket and validation from separate PostgreSQL connections during success, rollback and concurrent use. Verify committed state and its record agree. |
| MET-109 | NFR-041 | Planned | Measure validation latency under the [approved A-10 offered-load profile](../../steering/decisions/A-10-network-size-and-performance-load.md); metric/threshold confirmation is still pending. No performance pass claimed. |
| MET-156 | A-03 | Decision | Record expected allocations for shared stops, departure boundaries and missing history, then use those cases for FR-051. |
| MET-157 | A-04 | Decision | Confirm simulator outcomes and scope. Match approval, decline, retry and delayed-response expectations to the executable simulator suite. |
| MET-158 | A-05 | Decision | Confirm the validator interface and device model. Capture an accepted request and a rejected request through the agreed simulator. |
| MET-161 | A-08 | Decision | Confirm network-wide validity. Exercise the same type at validators on different lines under equivalent ticket state. |
| MET-165 | A-12 | Decision | Human-approved release exclusions recorded in [ADR A-12](../../steering/decisions/A-12-ticket-transfers-and-refunds.md), sourced to brief v1.1. Reuse behavioural owner-spoofing/isolation, immutable-terms and recovery checks; do not infer physical presenter verification or remove cancellation semantics. No new feature or contract change required. |
| MET-166 | A-13 | Decision | Confirm the entrance validation context. Use a shared-stop fixture to verify a request can be resolved without line or trip IDs. |
| MET-179 | E2E-02 | Automated | Browser journey [`e2e02-account-tickets.spec.ts`](../../../apps/web/tests/e2e02-account-tickets.spec.ts) (register, buy, lost response retried with the same key, reload, My tickets, second passenger isolated) and runner [`run_e2e02_account_tickets.py`](../../../tests/system/run_e2e02_account_tickets.py) reconciling ticketing and payment-sim records: 9/9 checks passed on a disposable full stack, run locally on 2026-12-10, not in CI ([evidence](../../../docs/testing/e2e-02-account-tickets.md)). |
| MET-180 | E2E-03 | Planned | From the validator simulator, exercise accepted and rejected taps, retry, and concurrent use. Check ticket state and the recorded history. |
| MET-181 | E2E-04 | Planned | Validate a boarding and verify how its attributed trip estimates appear in passenger and staff capacity views. |
| MET-184 | E2E-07 | Partial | Verify purchase ownership and reject staff-only tokens on the passenger purchase API. Add cross-component staff operations and account isolation. |
| MET-185 | E2E-08 | Automated | Staff journeys through the real staff APIs: core-backend [`test_e2e08_staff_edits_history.py`](../../../apps/core-backend/common/tests/test_e2e08_staff_edits_history.py) (consistency rejections, edits to references in use, superseded schedule, disruption lifecycle with events, history and audit) and ticketing [`test_e2e08_ticket_type_edits.py`](../../../apps/ticketing-service/tickets/tests/test_e2e08_ticket_type_edits.py) (type edited and retired after issuance, old terms kept, new purchase on new terms, audit). Notifications via E2E-05. Per-service, not a full-stack run; FR-076 pending (MET-64) ([evidence](../../../docs/testing/e2e-08-staff-edits-history.md)). |
