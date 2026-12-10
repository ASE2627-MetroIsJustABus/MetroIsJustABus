# MET-95 / NFR-016 — Retain failed events for inspection and recovery

Linear: [MET-95](https://linear.app/metroisjustabus-ase/issue/MET-95). Branch `claude/determined-mayer-416y4j`, base
`origin/main` `5299882` (2026-12-09). Spec: [requirements](../../.ai/sdd/specs/dead-letter-recovery/requirements.md),
[design](../../.ai/sdd/specs/dead-letter-recovery/design.md), [tasks](../../.ai/sdd/specs/dead-letter-recovery/tasks.md).
Operator procedure: [runbook, DeadLetterRetained](../operations/runbook.md#deadletterretained).

## What was there before

Both consumers already dead-lettered terminal failures with `basic_nack(requeue=False)` into an isolated
`{queue}.dlq` (occupancy after 3 TTL retries or on a poison message; notification on the first failure). That kept
the body and the broker's `x-death` header (reason, queue, time, count), but not the exception, and there was no way
to inspect or replay a DLQ, and no alert when one filled (`QueueBacklog` excludes DLQs). MET-93 recorded manual
recovery as an open prerequisite.

## What changed

| Area | Change |
|---|---|
| `packages/metro_common/metro_common/dead_letter.py` | Client-agnostic helpers: bounded error summary (no Pydantic input values), failure headers, original route, non-destructive `inspect`, confirmed selective `replay` |
| Both consumers | Terminal failure publishes a confirmed copy to the DLX with `x-failure-*` and `x-original-*` headers, then acks; falls back to the previous nack when confirms are off or the copy is not confirmed. Publisher confirms enabled once in `setup_topology` |
| occupancy retry hop | Records `x-original-exchange` / `x-original-routing-key` before the retry queue replaces the routing key |
| notification classification | Uses `x-original-routing-key` when present, since a replay arrives through the default exchange |
| `manage.py dead_letters` (both) | `list [--show-payload]` and `replay (--event-id … \| --all)`, JSON lines, passive queue checks |
| Observability | `DeadLetterRetained` alert (DLQ depth > 0 for 1 min) with a promtool test case; runbook section |
| CI | Notification integration step also runs `test_dead_letter_recovery.py`; occupancy's job already runs all its tests |

One existing assertion changed, by human decision (tasks.md): occupancy
`test_consumer_routes_transient_failures_through_bounded_retries_then_dlq_and_supports_continuous_role` asserted
`basic_nack(delivery_tag=2, requeue=False)` on exhaustion. It now asserts the DLQ copy (exchange, routing key,
unchanged body, `mandatory`, error type/message, retries) and the ack after it, and that nothing was nacked. The
reject-without-requeue fallback is covered by two new tests per service.

## Acceptance scenario (real PostgreSQL and RabbitMQ)

`occupancy/tests/test_dead_letter_recovery.py::test_exhausted_event_is_retained_with_context_and_replayed_once_without_duplicate_effect`:

1. A valid `TicketValidated` event and a malformed body are published to an isolated exchange. The handler fails
   the valid event with a controlled `RuntimeError` (a stand-in for an unavailable dependency); retry TTLs are 100 ms
   and 200 ms. After 3 attempts both messages are in the DLQ, the consumer queue is empty and no boarding or estimate
   change exists.
2. `inspect` and `dead_letters list` show the unchanged body, `eventId`, `message_id`, `correlationId`,
   `errorType=RuntimeError`, the error message, `retries=2`, the original routing key `ticketing.ticket.validated`,
   the failure queue and `failedAt` from the injected clock; the poison message shows `PoisonEventError`,
   `retries=0`. The DLQ still holds 2 messages afterwards; payloads are absent unless asked for.
3. The cause is fixed and `dead_letters replay --event-id <id>` replays only that event: the DLQ keeps the poison
   message, the estimate becomes 0.75 (the shared stop's split) and exactly one `BoardingObservation` exists.
4. A second copy of the same event is delivered: no further change.
5. `replay --all` sends the still-invalid poison message back once; it returns to the DLQ with `replayCount=1` and
   no loop.

`notifications/tests/test_dead_letter_recovery.py::test_failed_event_is_retained_with_context_and_replayed_once_without_duplicate_effect`
runs the same steps for a `DisruptionCreated` event whose in-app dispatch fails: no inbox event, notification or
record is committed while it is dead-lettered; after replay there is exactly one of each, and a second copy adds
none.

**Negative control:** with the confirmed-copy branch disabled (restored afterwards), occupancy's file gives 1 failed,
2 passed and notification's 2 failed, 1 passed. Both acceptance tests fail at the `error_type == "RuntimeError"`
assertion (`None`): the old path keeps the message but not the error context. Notification's confirm-channel unit
test fails because no copy is published. The fallback tests pass in both runs, as they should.

## Results (local, 2026-12-09)

Local services: PostgreSQL 16.15 and RabbitMQ 3.12.1 installed in the container (no Docker available). CI uses
PostgreSQL 17 and RabbitMQ 4.

| Check | Result |
|---|---|
| `uvx ruff check .`, `uvx ruff format --check .` | pass (671 files) |
| metro_common `pytest -m "not integration and not system"` | 19 passed (8 new) |
| occupancy-service `pytest --no-migrations -m "not system"` (real PG + RabbitMQ) | 58 passed (3 new); `makemigrations --check`: no changes |
| notification-service fast suite | 185 passed, 5 deselected (2 new) |
| notification-service integration step (ordering, purchase, dead-letter) | 4 passed (1 new); `makemigrations --check`: no changes |
| ticketing-service (local PG, broker unreachable as in CI) | 310 passed, 2 skipped; `makemigrations --check`: no changes |
| core-backend, payment-sim, disruption-sim | 256, 43, 3 passed |
| contracts job commands, deployed-contracts guards, DATA-01 guards, containerisation guards | pass (4, 5, 44 passed) |
| `tests/architecture`, `tests/infra` | 38 passed |
| bandit | pass |
| mypy on changed files | no new errors (12 pre-existing in `notifications/events/consumer.py`, same count before) |
| `promtool test rules alerts.test.yml` | **not run**: promtool is not installed here; YAML parses and the timing was checked by hand (pending 30 s, firing 90 s, resolved after 125 s). CI does not run promtool either |
| gitleaks, Trivy | **skipped**: not installed; they run in CI |

`scripts/ci-check.sh --allow-skip` itself failed here for environmental reasons: its clean environment drops this
container's proxy CA variables, so `uv` could not reach PyPI, and ticketing/occupancy need Docker. The same gate
commands were run directly with the container environment, as listed above.

## Limitations

- Broker fallback: classic queues dead-letter at most once; if the confirmed copy fails and the broker cannot route
  the dead-letter either, the message is lost. Quorum queues would close this and need a team decision.
- No DLQ retention period, length limit or purge command; recovery is manual by design.
- notification-service still has no retry queues: a transient failure goes to the DLQ after one attempt.
- Not verified on the deployed dev stack (Swarm) or with RabbitMQ 4 locally; CI covers RabbitMQ 4.
- The alert has not fired on a live Prometheus; only its rule test exists.
