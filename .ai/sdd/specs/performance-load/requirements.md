# Peak-load behaviour (NFR-043) — Requirements

**Status:** draft for team review (MET-111, 2026-12-09). Written with an AI assistant. Every item marked *Proposed* needs team confirmation. Nothing here is approved until a human records approval in [tasks.md](tasks.md).
**Component:** cross-cutting (core-backend, ticketing-service, notification-service, occupancy-service, payment-sim, RabbitMQ). Test tooling lives under `tests/performance/`.
**Sources:** requirements specification v0.2, section 3.5 (NFR-040 to NFR-043, all *Should / proposed*); the [A-10 decision](../../../steering/decisions/A-10-network-size-and-performance-load.md) and its [authoritative profile](../../../../docs/benchmarks/a10-profile.json); [principles](../../../steering/principles.md) 1–3 and 5; [conventions](../../../steering/conventions.md) (Events, Tests); ticket-validation and ticket-purchase specs.

## 1. Feature description

> As the **team**, we run a reproducible peak-load test on an isolated stack under the approved A-10 offered load, so that we can show, or disprove, that a rush-hour peak causes no data loss, no ticket overspending and no incorrect validation results. We record the latency and failure behaviour we observe, without asserting thresholds nobody has approved.

NFR-043 has two parts:

1. **Correctness under load:** no data loss and no incorrect validation results. This is already required by FR-045, FR-046, NFR-013, NFR-015, NFR-030 and principles 1–3. NFR-043 adds the condition "during and after a peak". It needs no new threshold: zero is the only acceptable count for each correctness invariant in section 5.
2. **Target load figures, set and verified by a performance test:** A-10 set the figures on 2026-12-08 (dataset and offered load only). *Verified* here means the offered load was actually generated and measured. It does not mean a latency or error-budget pass: neither has been approved.

### In scope
- A-10 baseline and peak runs against an isolated stack, driven through the real external HTTP APIs.
- Post-run reconciliation of stored business totals against the generator's ledger of expected effects, after the drain window.
- Recording of latency distributions, failures, broker and outbox backlog, and environment metadata. Recorded only, with no pass/fail.

### Out of scope
- Latency thresholds (NFR-040, NFR-041, NFR-042), the error budget and the backlog recovery deadline: all unresolved in A-10.
- Purchase latency SLO (PUR-NFR-10 / OQ-08).
- Capacity or production claims. A local or co-located run demonstrates only that environment.
- Horizontal scaling, autoscaling and resource tuning.
- Changing business rules, schemas or deployment to make a run pass.
- Real SMTP delivery. The current dispatcher logs EMAIL intents (A-10 infrastructure note).

## 2. Actors, inputs, outputs

| | |
|---|---|
| Actor | Operator (team member) running the benchmark on an authorised isolated environment |
| Inputs | `docs/benchmarks/a10-profile.json`; a seeded A-10 dataset (recorded seed, namespace UUID, digest, service dates, T0); environment metadata |
| Load generator | k6 ([tech-stack](../../../steering/tech-stack.md)), open-model arrivals |
| Outputs | Raw k6 results; the generator's ledger of every logical operation and its expected effect; reconciliation report; run report under `docs/benchmarks/` |
| Depends on | All services and workers of the stack, PostgreSQL ×4, RabbitMQ, payment-sim, authentication |

## 3. Assumptions and decisions

| ID | Decision | Basis | Status |
|---|---|---|---|
| D-01 | Dataset, operation mix, rates, peak multiplier (×3) and phase windows are exactly those in `a10-profile.json` | A-10 | Approved 2026-12-08 (dataset and load only) |
| D-02 | Correctness invariants (section 5) have zero tolerance. A single violation fails NFR-043 regardless of latency | NFR-043 wording "without data loss or incorrect validation results"; principles 1–3 | Proposed: confirms an interpretation, adds no number |
| D-03 | Latency, error rates and backlog are **recorded, not asserted**. The run report states "no threshold approved" | A-10 "Measurement guidance and explicitly unresolved acceptance" | Proposed (follows A-10) |
| D-04 | A run in which the generator cannot offer the profile (dropped iterations, or unscheduled arrivals above 1 % of the planned starts in any phase) is **inconclusive**, not a pass at lower load | A-10 measurement guidance. The 1 % figure is a tooling tolerance, not a service error budget | Proposed |
| D-05 | Reconciliation runs after the drain window, and then again after a bounded settle period that only the operator extends. Residual backlog after drain is reported. It is a failure only if it never settles (data loss), not because it was slow | A-10: no recovery deadline approved | Proposed; the settle period length is OQ-03 |
| D-06 | Transport failures (timeouts, 5xx, missing responses) on writes are retried by the generator with the **same** Idempotency-Key, up to 3 times (conventions). Every retry counts as an extra request. The logical operation counts once | Conventions (Calls between components); A-10 purchase note | Proposed |
| D-07 | The A-10 dataset generator does not create trips that cross midnight until the A-01 overnight representation is decided. Until then, the timetable part of the dataset is blocked (see OQ-01) | A-10 detected prerequisite | Open |

## 4. Requirements

| ID | Requirement | Source | Pri |
|---|---|---|---|
| PL-REQ-01 | The test shall offer the A-10 baseline and peak profiles as open-model arrivals over the real external HTTP endpoints listed in `a10-profile.json`, with authentication enabled, and record offered, started and completed requests per operation and phase | NFR-043, D-01 | Should |
| PL-REQ-02 | The generator shall keep a ledger of every logical write (validation, purchase, staff change) with its Idempotency-Key, intended input (ticket draw, account), expected outcome, all request attempts and the final response | NFR-043, D-06 | Should |
| PL-REQ-03 | Validation draws shall follow the A-10 mix (80 % accepted on distinct fresh single tickets, 10 % `UNKNOWN_TICKET`, 10 % `NO_JOURNEYS_LEFT`) with no ticket drawn twice in one run, so the correct outcome of each request is known in advance | NFR-043, A-10 | Should |
| PL-REQ-04 | After drain, the test shall reconcile stored totals in each owning service against the ledger and report every invariant in section 5 with expected count, observed count and difference | NFR-043, NFR-015, NFR-030 | Should |
| PL-REQ-05 | The test shall record per-operation p50/p95/p99 latency (accepted and rejected validations separately), timeouts, 5xx, unexpected 4xx, wrong business outcomes and missing responses, per phase. No threshold is asserted (D-03) | NFR-040–043, A-10 | Should |
| PL-REQ-06 | The test shall sample outbox PENDING counts, RabbitMQ ready and unacked counts per queue, retry and DLQ depths, before, during and after peak, through recovery and drain | NFR-043, A-10 | Should |
| PL-REQ-07 | Each run shall record the environment metadata listed in `a10-profile.json` `infrastructure.required_metadata`. A run with missing metadata is labelled "not comparable" | A-10 | Should |
| PL-REQ-08 | The run shall touch only an isolated, owned environment. Seeding and reset shall refuse any database or broker not marked as the benchmark environment, with the same safeguards as DATA-01 | A-10; DATA-01 safety | Must (safety) |
| PL-REQ-09 | The run report shall state the verdict per D-02 (correctness), D-04 (conclusive or inconclusive) and "latency: recorded, no threshold approved", plus residual backlog and limitations | NFR-043; NFR-087 | Should |

## 5. Correctness invariants (zero tolerance, D-02)

Counts are restricted to entities created by the run (A-10 UUIDv5 namespace, run-specific accounts and keys) and compared after drain or settle.

| ID | Invariant | Where checked | Guards |
|---|---|---|---|
| INV-01 | Every validation in the ledger whose final response was received returned the expected result and reason (accepted fresh ticket → `ACCEPTED`; unknown → `REJECTED/UNKNOWN_TICKET`; exhausted → `REJECTED/NO_JOURNEYS_LEFT`) | ledger | Incorrect validation result |
| INV-02 | `validation_attempts`: exactly one row per (validator, Idempotency-Key) in the ledger, including keys whose response was lost, and no row for a key the ledger never sent | ticketing DB | Data loss; duplicate effect (FR-045) |
| INV-03 | For every drawn fresh single ticket: exactly one `ACCEPTED` attempt, `remaining_journeys = 0`, status `USED_UP`, and `reconcile_ticket_consistency` reports consistent | ticketing DB | Overspending (principle 1, NFR-030) |
| INV-04 | No ticket in the dataset has more accepted validations than its `terms_snapshot.journeys`; no `remaining_journeys < 0` | ticketing DB | Overspending |
| INV-05 | `ticket_state_changes` with reason `VALIDATION` = number of state transitions implied by INV-03 (one per accepted single ticket) | ticketing DB | Lost or duplicate history |
| INV-06 | Purchases: per ledger key exactly one `purchases` row; every `COMPLETED` purchase has exactly one ticket; no ticket without a `COMPLETED` purchase; no `PENDING` purchase left after settle; payment-sim captured payments = `COMPLETED` purchases | ticketing DB, payment-sim | Principle 3; data loss |
| INV-07 | Ticketing `outbox_event`: one `TicketValidated` per accepted validation and one purchase event per completed purchase; all `PUBLISHED` after settle | ticketing DB | Data loss before broker |
| INV-08 | Occupancy: `boarding_observations` and `inbox_event` contain exactly one row per published `TicketValidated` eventId of the run | occupancy DB | Data loss or duplication after broker (FR-055) |
| INV-09 | Notifications: one `notification_records` row per (eventId, passenger, channel) expected by the A-10 fan-out (100 IN_APP + 20 EMAIL per change; 1 IN_APP per purchase), one `inbox_notifications` row per IN_APP record, no extra rows | notification DB | Data loss or duplication (FR-065, FR-066) |
| INV-10 | Core: one disruption, one audit record and one outbox event per ledger staff change; all published after settle | core DB | Principle 8 |
| INV-11 | Every DLQ is empty after settle, or each message in it is listed with its eventId and counted as a violation of the invariant its event belongs to | RabbitMQ | Hidden data loss |

Reads (lines, stops, schedule, departures) have no stored effect. Their correctness under load is checked by comparing a sample of responses with the seeded dataset. A mismatch counts as an incorrect result, reported per endpoint (INV-12, *Proposed*).

## 6. Acceptance scenarios

| ID | Given / When / Then |
|---|---|
| AC-01 | Given a seeded isolated stack, when the peak profile runs to the end of drain plus settle, then the reconciliation report lists INV-01 to INV-12 with expected, observed and difference, and NFR-043 correctness passes only if every difference is 0 |
| AC-02 | Given the generator could not offer the profile (D-04), then the report says "inconclusive" and no correctness pass is claimed for the peak rate |
| AC-03 | Given a write request timed out and was retried with the same key, then the ledger counts one logical effect and INV-02 / INV-06 still hold |
| AC-04 | Given the same run, the report includes p50/p95/p99 per operation and phase, failure counts by class, backlog series and full environment metadata, with the label "no threshold approved" |
| AC-05 | Given the reconciliation tool is pointed at a database or broker that is not marked as the benchmark environment, then it refuses to run (PL-REQ-08) |
| AC-06 | Given a synthetic store with one injected violation per invariant, then the reconciliation tool reports exactly that invariant as failed (tool self-test, no load) |

## 7. Open questions

| ID | Question | Blocks |
|---|---|---|
| OQ-01 | How is the 00:01 next-day arrival of the last weekday trip represented (A-01)? | Dataset generator for the timetable (D-07) |
| OQ-02 | Which environment runs the benchmark (dedicated VM, CI runner, local), with what CPU/RAM, and who authorises it? | Any run; comparability (PL-REQ-07) |
| OQ-03 | How long may the operator wait after drain before unresolved backlog counts as loss (settle period)? This is a test-procedure bound, not a recovery SLO | Final verdict wording (D-05) |
| OQ-04 | Is the D-04 1 % tooling tolerance acceptable? | Inconclusive / conclusive rule |
| OQ-05 | Do MET-179 (E2E-02) and MET-180 (E2E-03) need to be done first, as the Linear "blocked by" relations say, or only their functional paths (purchase, validation via validator-sim)? | Start of implementation tasks |
| OQ-06 | Latency thresholds, error budget and recovery deadline (A-10 unresolved) | Any latency or availability pass claim; **not** the correctness verdict |
