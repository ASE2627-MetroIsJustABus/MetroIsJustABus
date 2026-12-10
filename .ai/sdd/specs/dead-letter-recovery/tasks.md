# MET-95 / NFR-016 tasks

Authorisation: human task on 2026-12-09 delegating Linear MET-95. The human chose, when asked, "republish with
error headers": a confirmed copy with diagnostic headers, falling back to broker dead-lettering, accepting that
the existing occupancy test asserting `basic_nack` on exhaustion is updated to the new contract. Personal identity
of the approver is not recorded here. No DLQ retention limit, automatic replay or notification retry policy is
authorised.

1. Shared, client-agnostic helpers in `metro_common.dead_letter`: error summary, failure headers, original route,
   non-destructive inspection and confirmed selective replay. Unit tests.
2. occupancy-service: terminal failures (poison and exhausted retries) publish the confirmed DLQ copy with context,
   falling back to reject-without-requeue; retry hops record the original route. `dead_letters` command.
   Real-broker acceptance test with a deliberately unprocessable event and replay without duplicate effect.
3. notification-service: same terminal path and command; replays are classified by the original routing key.
   Real-broker acceptance test added to the CI integration step.
4. `DeadLetterRetained` alert with a `promtool` test case; runbook section with the recovery procedure.
5. Verification report in `docs/testing/nfr-016-dead-letter-retention.md`, negative control, local CI gates, and
   one `docs/ai-evidence/log.csv` row.
