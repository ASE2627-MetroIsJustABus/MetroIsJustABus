# MET-82 / FR-105 — Separate stable and operational data lifecycles

Source: Requirements Specification v0.2, section 2.11, p. 8. Priority M (Must).

> Stable network data (lines, stops) shall be managed separately from fast-changing operational data (trips,
> disruptions, tickets, validations, subscriptions, notifications), since they have different lifecycles.

Acceptance (MET-82 proposed criteria):
- **FR-105-AC1** The model and interfaces distinguish stable lines and stops from changing operational entities.
- **FR-105-AC2** Lifecycle tests show that routine operational changes do not incorrectly overwrite stable network
  definitions or required history.

Out of scope: retention enforcement and historical query functions. The
[A-09 decision](../../../steering/decisions/A-09-history-retention.md) sets the retention policy.
No schema, API or event contract changes.
Depends on MET-106 (NFR-032 entity ownership map), which this work builds on.

---

# MET-80 / FR-103 — Retain historical entities and operations

Source: Requirements Specification v0.2, section 2.11, p. 8. Priority M (Must).

> The system shall retain historical data for schedules, trips, disruptions, tickets, validations, subscriptions and
> notifications.

Policy: [A-09](../../../steering/decisions/A-09-history-retention.md) keeps closed operational history for 12 months
after closure (backups 30 days).

Acceptance (MET-80 proposed criteria, split into checks):
- **FR-103-AC1** The retained entity set and the A-09 policy are recorded in machine-readable form
  (`docs/architecture/data-lifecycles.json`, `retention`).
- **FR-103-AC2** No service code path hard-deletes or cascades away a retained entity. The only exceptions are
  allowlisted rows whose history is kept elsewhere or that were never published, each with its reason.
- **FR-103-AC3** Subscription periods survive cancellation and re-activation: every subscribed period is kept with
  its start and end. A repeated cancel of an already-cancelled subscription changes nothing: `cancelled_at` keeps
  the first cancel time, so the closed period is not moved (previously the timestamp moved forward).
- **FR-103-AC4** A representative historical query still answers after each relevant lifecycle change: a retired
  schedule, a closed disruption, a deactivated line, a retired ticket type and a cancelled subscription.

Decided with the requester (2026-12-10): retention only. Out of scope, for follow-up work:
- expiry or disposal of history older than 12 months (with NFR-056 and account deletion, FR-023);
- staff historical query functions (FR-104 / MET-81);
- switching FR-068 event-time subscription matching to the new history table.
Schema change: one new notification-service table only. No API, event or contract changes.
