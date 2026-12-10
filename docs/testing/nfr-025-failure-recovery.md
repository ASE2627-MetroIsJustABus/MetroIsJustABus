# NFR-025 / NFR-085: failure and recovery scenarios (MET-101, MET-134)

NFR-025 (Must): failure and recovery scenarios (component crash, timeout, duplicate message, restart) are reproducible
and covered by automated tests. Each scenario defines its setup, expected invariants and recovery checks, and is
reproducible from documented commands. NFR-085 (Must): the tests assert recovery and the preserved business
invariants, retries and duplication included. Tasks: FR-T1 to FR-T5 in
[failure-recovery/tasks.md](../../.ai/sdd/specs/failure-recovery/tasks.md). Recorded 2026-12-10.

## How to run

```
OUT_DIR=<new dir> bash scripts/test/run-failure-recovery.sh --fast   # no Docker, about 1 minute
OUT_DIR=<new dir> bash scripts/test/run-failure-recovery.sh --all    # also throw-away PostgreSQL 17, RabbitMQ 4, payment-sim
```

**What `--all` sets up:**
- PostgreSQL 17 and RabbitMQ 4 containers on random `127.0.0.1` ports, removed with their volumes on exit;
- payment-sim from source;
- generated throw-away credentials, deleted on exit.

**How results are judged:** each scenario writes a JUnit report, and `scripts/ci/junit_gate.py` fails it on any
failure, error or skip, or when no test ran. Without Docker, `--all` fails instead of skipping.

**Report:** `OUT_DIR/report.txt` lists scenario id, category, component, result and command, with the source revision
and timestamps.

**Where it also runs:**
- The fast tier runs in CI as a step of the `architecture` job.
- The two new container-backed tests also run in `scripts/ci/run-dev-integration.sh` (CI `integration-dev`) and in
  `scripts/ci-check.sh`. Both now pass the broker container name to the ticketing tests.

**Retained run:** [run-2026-12-10.txt](nfr-025-failure-recovery/run-2026-12-10.txt), `--all`: 18 scenarios, 18
passed, 113 tests, on revision `f4ae5951` plus this change's uncommitted files.

## Scenario catalogue

Every listed test asserts recovery and a business invariant. "New" marks the gaps filled by this change.

| ID | Category | Component | Fault setup | Expected invariants | Recovery check | Test |
|---|---|---|---|---|---|---|
| FR-CRASH-01 | crash | notification consumer | handler commits, then the connection dies before the ack (mocked channel) | one inbox event, notification, delivery record | redelivery recognised by the inbox, acked, no new effect | `notifications/tests/test_nfr015_interrupted_consumption.py` |
| FR-CRASH-02 | crash | notification consumer | the handler fails on an event | failed event kept with its error context; one effect after replay | event dead-lettered, replayed once, no duplicate | `notifications/tests/test_dead_letter_recovery.py` (unit tests) |
| FR-CRASH-03 | crash | metro_common DLQ tooling | dead-lettered messages, broker-side and with context | inspect returns every message; nothing lost on unconfirmed replay | replay moves only the selected events, with a fresh retry budget | `packages/metro_common/tests/test_dead_letter.py` |
| **FR-CRASH-10** (new) | crash | notification + **real RabbitMQ and PostgreSQL** | consumer dies (connection dropped, no ack): (1) mid-transaction before commit, (2) after commit before ack | exactly one inbox event, notification and record; queue empty | broker redelivers (`redelivered=True`) to the restarted consumer: (1) processed, (2) `already_processed` and acked | `notifications/tests/test_nfr025_consumer_crash.py` |
| FR-CRASH-11 | crash | notification + real RabbitMQ | handler failure on the real broker | the failed delivery is retained in the DLQ, never lost | DLQ copy carries context; replay applies once | `notifications/tests/test_dead_letter_recovery.py` (integration test) |
| FR-CRASH-12 | crash | occupancy + real RabbitMQ and PostgreSQL | handler keeps failing until retries are exhausted | retained with context; counted once after replay | DLQ routing; replay once without a duplicate count | `occupancy/tests/test_dead_letter_recovery.py` |
| FR-TIMEOUT-01 | timeout | core outbox relay | broker unreachable, unresolvable, unconfirmed publish, connection lost mid-pass | outbox rows stay PENDING, untouched | relay exits non-zero with one log line (restart policy retries); rows publish later | `apps/core-backend/outbox/tests/test_nfr012_rabbitmq_connection.py` |
| FR-TIMEOUT-02 | timeout | notification consumer | broker unreachable at start, connection lost, host unresolvable | nothing acknowledged that was not processed | bounded attempts, then exit non-zero for the restart policy | `notifications/tests/test_nfr012_consumer_connection.py` |
| FR-TIMEOUT-10 | timeout | ticketing → payment-sim | hung payment-sim (read timeout), refused connection, payment failure | no ticket and no event while uncertain; one purchase per key | 202 PENDING; a retry with the same key replays PENDING without a second charge | `purchases/tests/test_nfr012_payment_timeouts.py` |
| FR-TIMEOUT-11 | timeout | ticketing reconciler + payment-sim | payment timed out, or approved but the response was lost; reconciler crash after claim | one ticket, one event, one charge; original terms kept | reconciler completes with the same key; lease expiry retries an unfinished claim; real payment-sim charged once | `purchases/tests/test_reconciler.py`, `purchases/tests/test_reconciler_payment_sim.py` |
| FR-DUP-01 | duplicate | notification | redelivery after delivery, after a channel failure, after an exception; overlapping passengers | one notification per (event, passenger, channel) | partial retry completes the missing deliveries only | `notifications/tests/test_deduplication.py`, `test_nfr013_retry_safety.py` |
| FR-DUP-10 | duplicate | ticketing purchase | concurrent retries with one key; distinct keys in parallel; declined replay; completion replay | one purchase and one ticket per key; changed payload refused | replay returns the first outcome | `purchases/tests/test_nfr013_retry_safety.py`, three tests of `test_purchase_api.py` |
| FR-DUP-11 | duplicate | ticketing validation | duplicate request, retry after a simulated timeout, later device time, parallel same key, concurrent last journey | at most one record; journeys consumed at most once; never more than remaining | the retry replays the first result | `tickets/tests/test_nfr013_retry_safety.py`, `test_validation_idempotency_hash.py`, four tests of `test_validation_api.py` |
| FR-DUP-12 | duplicate | occupancy | duplicate and distinct boarding events, out of order, eight in parallel on PostgreSQL, real RabbitMQ retries | each event counted once; shares and aggregates preserved | failed trip event retried; poison event isolated in the DLQ without blocking | `occupancy/tests/test_idempotency.py` |
| FR-DUP-13 | duplicate | ticketing outbox relay | failed publish, retry, rows locked by another relay | marked published only after the broker confirms | retry republishes the same `eventId`; locked rows skipped, not waited for | `outbox/tests/test_outbox_publisher.py` |
| FR-RESTART-01 | restart | notification consumer | consumer down while events accumulate; poison message in between | no event lost; no duplicate on redelivery; other functions unaffected | on restart, all retained events are reconciled once; `consume_events` batch mode | `notifications/tests/test_outage_recovery.py`, `test_e2e_outage_recovery.py` |
| FR-RESTART-02 | restart | Swarm stack | host or daemon restart (configuration guard) | every long-running service has `restart_policy: any`; the migrate job does not restart | Swarm restarts tasks stopped cleanly | `tests/deployment/test_nfr099_restart_policy.py` |
| **FR-RESTART-10** (new) | restart | ticketing outbox relay + **real RabbitMQ and PostgreSQL** | event A published and unconsumed; the RabbitMQ application restarts (`rabbitmqctl stop_app` / `start_app`) under a connected relay; purchase B completes | one ticket per purchase; A survives the restart; A and B each reach the queue exactly once | stale relay raises `BrokerUnavailable`, B stays PENDING with its attempt rolled back; the restarted relay publishes B once; a further pass publishes nothing | `outbox/tests/test_nfr025_broker_restart.py` |

**Inventory (tests in the retained run):**

| Category | Scenarios | Tests | Gaps filled |
|---|---|---|---|
| crash | 6 | 17 | FR-CRASH-10 (2 tests) |
| timeout | 4 | 34 | none: the timeout gap the ticket names is already covered by FR-TIMEOUT-10/11 (no half-done purchase; same-key retry gives one ticket) |
| duplicate | 5 | 33 | none |
| restart | 3 | 29 | FR-RESTART-10 (1 test) |

**Full-stack scenarios outside the runner** (Docker Compose or Swarm, not run here): `tests/system/run_rolling_update.py`
(NFR-098), `run_persistence_recovery.py` (NFR-027), `run_failure_detection.py`, `run_component_isolation.py` and
`tests/system/tests/test_component_isolation.py` (NFR-020), `run_duplicate_effects.py` and
`tests/system/tests/test_duplicate_effects.py` (NFR-022), `run_call_timeouts.py` (NFR-012), `run_smoke_rollback.py`
(NFR-073). They have their own documents and CI jobs.

## Limitations

- **Crashes are simulated in-process:** the consumer's AMQP connection is closed without an ack, which is what a
  killed container does to the broker. No container is killed with SIGKILL. Full-stack crash and rolling restarts
  under Swarm are only in `run_rolling_update.py` and CI.
- **The broker restart is an application restart** (`stop_app` / `start_app`), not a container restart. A
  `docker restart` gives the throw-away broker a new random host port, which would strand the rest of the test
  session. Disk recovery of durable queues and persistent messages is exercised; a host or volume loss is not
  (NFR-027 backups).
- **Not covered:** network partitions; PostgreSQL restart or failover under load; clock skew; a restart of the
  notification consumer process against the real broker beyond FR-CRASH-10.
- **The retained run** used the working tree before commit, recorded as `f4ae5951` plus uncommitted files. Its per-test
  JUnit reports were not committed.
- **The CI fast-tier step** was added to the `architecture` job but has not run in CI yet.
