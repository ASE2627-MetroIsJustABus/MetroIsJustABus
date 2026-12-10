# NFR-031: propagation delay of derived data (MET-105)

- **Requirement:** NFR-031 (Must, source (A)): cross-component data may be eventually consistent, with a documented and bounded delay.
- **Spec:** [requirements](../../.ai/sdd/specs/eventual-consistency/requirements.md), [design](../../.ai/sdd/specs/eventual-consistency/design.md), [tasks](../../.ai/sdd/specs/eventual-consistency/tasks.md)
- **Bounds (proposed 2026-12-09, team-approved 2026-12-10):** normal path ≤ **30 s** from the source commit (EC-02); recovery path: retained backlog visible ≤ **60 s** after the consumer starts (EC-03). The brief prescribes neither the bounds nor a mechanism; both are team refinements.
- **Measured on:** 2026-12-09, base commit `2ac2715` plus this change, a 4-CPU x86_64 Linux container with Docker and uv. One run per method. These are not the "agreed nominal load" of product.md, which is still open.

## 1. Results

| Flow | Path | What is measured | Workload | Result | Bound | Verdict |
|---|---|---|---|---|---|---|
| F1 occupancy | relay leg | `TicketValidated` outbox `created_at` → `published_at` (broker confirmed) | 20 accepted validations, 0.2–1.5 s apart | p50 0.37 s, max 0.89 s | — (part of 30 s) | — |
| F1 occupancy | consume leg, normal | confirmed publish → committed `OccupancyEstimate` includes the boarding | 20 events, one at a time; shared stop, 2 trips | p50 0.04 s, max 0.05 s (two runs) | — (part of 30 s) | — |
| F1 occupancy | **normal, legs added** | relay max + consume max | as above | **≈ 0.94 s** | 30 s | **pass** |
| F1 occupancy | normal, worst-case transient failure | publish → visible after 3 failed attempts and retries at 1 s, 5 s, 15 s | 1 event, 4 attempts | 21.06 s (two runs: 21.06, 21.05) | 30 s | **pass** |
| F1 occupancy | **recovery** | consumer start → 500 retained events all in the estimate | 500 events published with the consumer stopped | 14.5 s, 15.1 s (≈ 33–35 events/s) | 60 s | **pass** |
| F2 notification | relay leg | `DisruptionCreated` outbox `created_at` → `published_at` | 20 disruptions | p50 0.35 s, max 0.45 s | — (part of 30 s) | — |
| F2 notification | **normal, end to end** | staff `POST` start → item returned by the passenger's `GET /api/notifications/v1/inbox` (0.2 s polling) | 20 disruptions on a line with 1 subscribed passenger, one at a time | p50 0.47 s, max 0.71 s | 30 s | **pass** |
| F2 notification | **recovery** | consumer process start (incl. Django start-up) → all 500 retained items in the inbox API | 500 disruptions committed and published in 14.9 s with the consumer stopped | 7.26 s; 0 items visible while stopped; 500 items (no duplicate) 5 s later | 60 s | **pass** |

Raw results: [nfr-031-propagation-delay/results.json](nfr-031-propagation-delay/results.json) (F1 relay leg and F2).
The occupancy values come from the test output (`pytest -s`) of the two local runs, quoted above.

## 2. Method

**F1 consume leg** — [`apps/occupancy-service/occupancy/tests/test_nfr031_propagation.py`](../../apps/occupancy-service/occupancy/tests/test_nfr031_propagation.py)
(`integration`, `req("NFR-031")`, runs in the `test-occupancy` CI job on PostgreSQL 17 and RabbitMQ 4). The consumer
runs in its continuous mode (`start_consuming`) in a thread, on an isolated queue bound to the real `metro.events`
exchange, with the production retry delays (`DEFAULT_RETRY_DELAYS_MS` = 1 s, 5 s, 15 s). The test publishes with
publisher confirms, like the relay, and polls the committed estimate every 10 ms. Each test fails when a sample is
over its bound (EC-06).

**F1 relay leg and F2** — [`tests/system/run_propagation_delay.py`](../../tests/system/run_propagation_delay.py).
It starts throw-away `postgres:17` and `rabbitmq:4` containers and runs the services' own code with uv as separate
processes, like the deployed roles: `core-api` and `notification-api` (Django `runserver`), `core-relay` and
`ticketing-relay` (`publish_outbox`, default 1 s poll) and `notification-consumer` (`consume_events`). Validations go
through ticketing's real view and services, with the device authenticated in-process. Disruptions, registration,
login, subscription and inbox reads go over HTTP. To reproduce:

```bash
uv run tests/system/run_propagation_delay.py --out <new folder>
```

```bash
cd apps/occupancy-service && uv run --locked --group dev pytest --no-migrations -s -m integration occupancy/tests/test_nfr031_propagation.py
```

The occupancy command needs the environment variables and throw-away secret files of the `test-occupancy` CI job.

## 3. Outage and recovery behaviour observed

- **Source operations unaffected.** With the notification consumer stopped, all 500 staff disruption `POST`s
  returned 201, and the core relay kept publishing them (NFR-020).
- **Retention.** Nothing reached the inbox while the consumer was stopped. Every retained event was delivered after
  it started, exactly once (FR-066, NFR-021). The occupancy backlog was likewise retained in the durable queue (500
  messages counted before the consumer started) and counted once per `eventId` (`BoardingObservation` = 500).
- **Retries.** A transient occupancy failure is retried at 1 s, 5 s and 15 s and stays within 30 s. A failure
  after the third retry goes to the DLQ, and then no bound applies (design.md §5).

## 4. Limitations

1. **Single run, small workloads, one machine.** These numbers show that the bounds hold for the stated workloads.
   They are not a capacity result. Product.md's nominal load is not approved yet.
2. **F1 is not measured end to end in one run** (design.md G-4). Its relay and consume legs are measured separately
   and added. The leg boundary (confirmed publish) is the same point in both measurements.
3. **Recovery bound depends on backlog size.** At the measured ≈ 33–35 events/s, the occupancy consumer drains
   about 2,000 retained validations in 60 s. A longer outage at peak validation rates can exceed EC-03. The
   notification drain (≈ 70 events/s with one subscriber) slows with fan-out (more subscribers per event).
4. **APIs ran on Django's development server**, not gunicorn behind nginx. This affects request latency, not the
   relay → broker → consumer path that is measured here. The Docker image build of the MET-83 stack could not run in
   this environment (container builds cannot reach a package index here), so it was not used.
5. **Gaps found, not fixed here** (design.md §6): the notification consumer has no retries (G-1); occupancy
   estimates are not labelled stale when the consumer lags (G-2); no alert watches DLQ depth (G-3).
6. **CI.** The occupancy tests run in the existing `test-occupancy` job. `run_propagation_delay.py` is not wired
   into CI, like the other `tests/system/run_*.py` runners.
