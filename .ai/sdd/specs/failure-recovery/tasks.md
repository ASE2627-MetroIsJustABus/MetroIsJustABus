# Failure and recovery scenarios: tasks (NFR-025, NFR-085)

NFR-025 (Must): failure and recovery scenarios (component crash, timeout, duplicate message, restart) are
reproducible and covered by automated tests. Each scenario defines its setup, expected invariants and recovery
checks, is reproducible from documented commands, and an actual successful run is kept with its source revision.
NFR-085 (Must): the tests assert recovery and the preserved business invariants, retries and duplication included.
Linear: MET-101, MET-134. Status: **approved** 2026-12-11 by Xia (code owner, not the PR author) in the PR #150
review. FR-T1..FR-T5 were proposed together with the implementation and approved after it, not before.

Existing tests are reused; only categories without a test that asserts both recovery and a business invariant get new
ones.

| ID | Task | Done when |
|---|---|---|
| FR-T1 | Inventory existing failure and recovery tests, mapped to crash / timeout / duplicate / restart × component | catalogue in `docs/testing/nfr-025-failure-recovery.md` |
| FR-T2 | Gap, crash: a notification consumer dies mid-processing on real RabbitMQ and PostgreSQL, before and after its commit; after restart the broker redelivers and the effect exists exactly once | `notifications/tests/test_nfr025_consumer_crash.py` passes against throw-away containers |
| FR-T3 | Gap, restart: RabbitMQ restarts while the ticketing outbox relay holds a connection and an event is pending; the relay fails without losing it, a restarted relay publishes it once, an event published before the restart survives, nothing is published twice | `outbox/tests/test_nfr025_broker_restart.py` passes against throw-away containers |
| FR-T4 | `scripts/test/run-failure-recovery.sh [--fast\|--all]`: `--fast` runs the unit-level scenario tests (no Docker); `--all` also starts throw-away PostgreSQL 17 + RabbitMQ 4 (+ payment-sim built from this checkout) and runs the container-backed scenarios. Fails on Docker missing, on any skip, failure or error. Writes a report (scenario id, category, component, command, result) with `git rev-parse HEAD` and a timestamp to `OUT_DIR` | one `--all` run kept in `docs/testing/nfr-025-failure-recovery/` |
| FR-T5 | `docs/testing/nfr-025-failure-recovery.md`: catalogue (id, category, component, fault setup, invariants, recovery check, test, command) and limitations; evidence log row | written |
