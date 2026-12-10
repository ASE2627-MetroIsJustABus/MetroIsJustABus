# MET-93 approved ordering decision

Status: technical direction approved by the human requester on 2026-12-09; personal identity unknown. No team-wide/A-03 approval is inferred.

## Observed human direction

The human approved core-authoritative reconciliation for cross-disruption conflicts and explicitly required a trip-scoped authoritative revision or equivalent concurrency guard, no timestamps to select a winner, preserved last confirmed state and durable bounded-backoff pending work on core outage. It must not be marked reconciled or lost after inbox deduplication. Service authentication must remain intact, with reordered events, stale responses, outage and recovery tested.

## Selected implementation

Trip* payload counters are scoped to disruptionId; schema versions and unrelated disruption counters are not a total order. A uniquely constrained line/date coordination row is acquired before authoritative HTTP reads and held through projection commits by all schedule/operational/periodic writers. It is an equivalent concurrency guard, not a fictional trip business revision. Local PostgreSQL tests observe a competing backend actually waiting on the row lock before issuing its authoritative read, preventing an older in-flight response from committing after newer confirmed state.

A successful canonical pull enables authoritative mode for subsequent operational deliveries; conflicts and retirement do so too. A pre-upgrade projection with no coordination row starts in reconciliation mode, protecting its previously confirmed state from stale raw payloads. In direct/bootstrap snapshot mode, same-disruption counters apply atomically: older ignored, equal projected status/delay no-op, conflicting equal version poison. In authoritative mode, the canonical response decides state instead of incoming payload status.

Core failures roll back inbox consumption and projection work. Existing confirmed bounded TTL retry and isolated DLQ paths retain pending delivery; exhausted DLQ retention is not successful reconciliation or an automatic replay product. Missing trip projections also remain pending. Metadata retention, broker/storage availability and separate manual recovery remain explicit prerequisites.

The lock is held during bounded authenticated HTTP calls, limiting concurrency per line/date in exchange for ordering correctness. This does not claim distributed linearizability of every core pagination read or any performance target. A-03 allocation rules, FR-068 event-time targeting and historical retention policy are unchanged.

See [contract semantics](../../../../contracts/events/consistency.md), [task scope](tasks.md) and [verification report](../../../../docs/testing/nfr-014-message-ordering.md).
