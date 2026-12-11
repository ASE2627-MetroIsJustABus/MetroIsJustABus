# NFR-082: system acceptance scenario across the deployed components (MET-131)

NFR-082 (Must): automated system/E2E tests exercise complete scenarios across the deployed components: consultation,
purchase, validation and notification flows, passenger and staff workflows, and failure and recovery. Scenarios are
traceable to requirements and execution results are retained. Tasks: SE-T1 to SE-T4 in
[system-e2e/tasks.md](../../.ai/sdd/specs/system-e2e/tasks.md). Recorded 2026-12-10.

## How to run

```
uv run tests/system/run_acceptance_e2e.py --evidence <new.json>
```

**What it reuses:** `demonstrate()` from `run_distributed_architecture.py`.
- It builds the images from an isolated source snapshot and starts a task-owned Compose project from
  `tests/system/distributed-architecture.compose.yml`.
- It generates throw-away secrets and removes the project with `down --volumes`, also on failure.
- The DATA-01 seed (`tests/system/data01.py`) provides the network, schedules, staff account, ticket types and
  validator, and is checked against `tests/fixtures/data01/v1/expectations.json` before the steps start.
- The runner also starts both outbox relays.

**How it checks:** every step calls the containers over real HTTP, then checks the persisted effect in the owning
service with `manage.py shell` in that container. Tokens and passwords stay in memory; the evidence holds neither.

**CI:** a step in the self-hosted `integration-dev` job, next to the NFR-001/010/012/071 system runners. Its evidence
is uploaded with theirs (`nfr095/system/nfr082.json`), and the NFR-095 guard now requires the step.

## Scenario

| Step | Requirements | Components | Assertions: response | Assertions: persisted effect | Result (2026-12-10) |
|---|---|---|---|---|---|
| A1 visitor consultation | FR-001, FR-002, FR-005, FR-009, FR-024 | core-api | lines list D01-A; its stops in the seeded order; the CEN departure board on 2026-03-16 is time-ordered; the trip detail answers anonymously | trip detail equals the board for the same trip and date (status, scheduled departure at CEN) | **passed** (2 departures, 3 trip stops) |
| A2 passenger purchase | FR-020, FR-021, FR-031, FR-032, FR-033, FR-034, FR-037 | core-api, ticketing-api, payment-sim | register 201 as passenger; sign-in; catalogue; purchase 201 COMPLETED; the same `Idempotency-Key` replays the same purchase and ticket; ticket listed | ticketing stores 1 purchase (COMPLETED) and 1 ticket for the passenger; payment-sim stores exactly 1 charge | **passed** |
| A3 validation | FR-040, FR-042, FR-045, NFR-013, NFR-053 | ticketing-api (validator token) | ACCEPTED, stop derived from the validator; the same key replays the same attempt; a second distinct use is REJECTED `NO_JOURNEYS_LEFT`; the ticket shows 0 journeys | exactly 2 validation attempts stored (ACCEPTED, REJECTED): the retry added none | **passed** |
| A4 occupancy | FR-050, FR-051, NFR-031 | — | — | — | **not covered**: occupancy-service is not in the Compose file (see Limitations) |
| A5 staff disruption → notification | FR-060, FR-064, FR-069, FR-090, FR-101 | notification-api, core-api, core-relay, RabbitMQ, notification-consumer | subscription to the line; staff signs in with the staff role; staff creates the disruption (201); the public disruption detail shows it | core's `DisruptionCreated` outbox event is PUBLISHED; the passenger inbox holds exactly one item with that `eventId` (also checked after a further 2 s); one inbox row stored | **passed** (delivered in 2.1 s) |
| A6 outage and recovery | NFR-020, NFR-021, NFR-023, NFR-025, FR-066 | notification stopped; core, ticketing still up | with notification-api and the consumer stopped, consultation and the ticket list still answer; staff's change is accepted | `DisruptionUpdated` published and retained in `notification-service.events` during the outage; after restart it is delivered exactly once; the queue drains to 0/0; the earlier notification is not delivered again | **passed** (delivered 0.3 s after recovery) |
| A7 authorisation | FR-101, FR-102, NFR-050 | core-api, ticketing-api, notification-api | B's ticket list and inbox are empty; A's ticket is 404 for B; a passenger gets 403 on a staff write route and the staff ticket lookup | the refused staff write stored no disruption | **passed** |

**Evidence:** [nfr-082-system-e2e/run-2026-12-10.json](nfr-082-system-e2e/run-2026-12-10.json). It holds:
- revision `f4ae5951` plus the uncommitted working tree listed in it;
- the image id of every container, and the source snapshot digest;
- every command with its exit code;
- each step's checks, result and timings.

gitleaks 8.30.1 found no leaks in it. The run took about 2 minutes on Docker 29.9.3 (images partly cached).

## Complementary runners and specs

| What | Covers |
|---|---|
| `run_distributed_architecture.py` (NFR-001) | purchase → outbox → AMQP → inbox; browser screenshot |
| `run_data01.py` (DATA-01) | seeded calendar variants, entitlements, three ticket types, redelivery dedup, isolated environments |
| `run_e2e02_account_tickets.py` + `apps/web/tests/e2e02-account-tickets.spec.ts` | the web account and tickets flow in a browser |
| `apps/web/tests/consultation.spec.ts`, `purchase.spec.ts`, `responsive.spec.ts` | the web UI for consultation, purchase and mobile layouts |
| `run_duplicate_effects.py` (NFR-022), `run_component_isolation.py` (NFR-020), `run_call_timeouts.py` (NFR-012), `run_persistence_recovery.py` (NFR-027), `run_propagation_delay.py` (NFR-031), `run_rolling_update.py` (NFR-098) | deeper failure, timing and deployment scenarios |
| `scripts/test/run-failure-recovery.sh` (NFR-025, MET-101; on its own branch) | component-level crash, timeout, duplicate and restart scenarios |

## Limitations

- **Docker Compose, not the Swarm stack.** No ingress, TLS or replica behaviour; dev and prod use Swarm.
- **A4 not covered.** occupancy-service is not part of `distributed-architecture.compose.yml`, and DATA-01 records
  occupancy as `PROVISIONAL_EXCLUDED`. The validation → occupancy → expected-crowding path is covered only by
  occupancy's integration tests (`test_nfr031_propagation.py`, `test_idempotency.py`) against real RabbitMQ and
  PostgreSQL. Adding occupancy to the Compose file would close it.
- **No web UI.** The runner uses the APIs; the web UI is covered by the Playwright specs above, which were not run here.
- **DATA-01's fixed service date.** Consultation uses 2026-03-16. Purchases, validations and disruptions use the real
  clock.
- **One run.** The retained run is the only one. It has not run in CI yet; the new `integration-dev` step runs on the
  next push to `main`.
