# Dead-letter retention and recovery — requirements (MET-95 / NFR-016)

**Source:** Requirements Specification v0.2, section 3.2, NFR-016 (Pri S, source marker (A): team assumption).
"Events that cannot be delivered or processed after retries shall be kept for inspection (for example a
dead-letter queue)." Linear: [MET-95](https://linear.app/metroisjustabus-ase/issue/MET-95). Related:
[MET-93 ordering decision](../message-ordering/ordering-proposal.md) (left "separate manual recovery" of
dead-lettered events open), [E2E-06](../../../../docs/testing/e2e-06-notification-outage-recovery.md) (MET-183).

**Scope:** the two event consumers, `occupancy-service` and `notification-service`, and their broker queues.
Producer-side delivery is out of this spec's code changes: an event a relay cannot publish stays `PENDING` in its
service's `outbox_event` table and raises `OutboxBacklog` (already implemented, see design.md section 5).

| ID | Requirement | Verified by |
|---|---|---|
| DLR-01 | An event whose processing fails terminally (poison message, or retries exhausted) is kept in its consumer's durable `{queue}.dlq`. It is never dropped and never requeued in a loop. | `occupancy/tests/test_dead_letter_recovery.py`, `notifications/tests/test_dead_letter_recovery.py` (real RabbitMQ) |
| DLR-02 | The retained message keeps the original body unchanged, its AMQP identity (`message_id`, `correlation_id`, type) and its headers, and adds the failure context: error type, a bounded error message that never echoes rejected input values, failure time (UTC), consumer queue, retries attempted, and the original exchange and routing key. | same, plus `packages/metro_common/tests/test_dead_letter.py` |
| DLR-03 | If the copy carrying that context is not confirmed by the broker, the original delivery is rejected without requeue so the queue's own dead-letter arguments still retain the unchanged message. A delivery is acknowledged only after the broker confirms the copy. | unit tests with unconfirmed publish and with a channel without publisher confirms (both services) |
| DLR-04 | An operator can list retained events with their context without removing them. Payloads are shown only on request. | `dead_letters list` in both services |
| DLR-05 | An operator can replay selected retained events (by `eventId` or message id, or all inspected) to that consumer's queue only, with a fresh retry budget. A replay is removed from the DLQ only after the broker confirms the copy. A replayed event that was already applied, or replayed twice, has no further business effect (inbox `eventId` deduplication). A still-unprocessable replay returns to the DLQ once, with its replay count. | real-broker acceptance tests, steps 3 to 5 |
| DLR-06 | Operators are alerted when a DLQ holds messages, and the runbook documents inspection and recovery. | `DeadLetterRetained` rule and its `promtool` test case, `docs/operations/runbook.md#deadletterretained` |

## Not in scope
- Automatic replay or scheduled redrive: recovery is an operator decision after the cause is fixed.
- A DLQ retention period or length limit: none is set, so messages stay until replayed or explicitly purged. Setting
  one is a team decision (and changing queue arguments requires redeclaring the queue).
- Bounded consumer retries in notification-service: it dead-letters on the first failure today. Adding retry queues
  there is a separate change (conventions.md, Events: "retried with backoff, then sent to the DLQ").
- Host or storage loss of the single broker (tech-stack.md, Why RabbitMQ).
