# Requirements — Staff audit trail (`MET-120`, `NFR-057`)

**Status:** proposed with MET-120 (scope from the Linear issue; approval in PR review).
**Source:** NFR-057 (Should): "Staff actions that change network, tickets or disruptions shall be logged (audit trail)."

## Scope

| ID | Requirement |
|---|---|
| AUD-01 | Every staff write in core-backend (network lines, stops and line patterns; holidays; schedules, variants and scheduled trips) and in ticketing-service (ticket types) leaves one audit record: actor, actor role, action, entity type and id, changed fields before/after, server time, correlation id. |
| AUD-02 | The record is written in the same database transaction as the change: a rejected or failed change leaves no record; a failed audit write rolls the change back. |
| AUD-03 | Records are append-only: no update or delete through the application. |
| AUD-04 | Staff can read the trail per service, filtered by entity type, entity id, actor and time range, newest first, paginated. Visitors get 401 and passengers 403, in the standard error shape. |
| AUD-05 | Records and responses hold UUIDs only for people: no name, e-mail, phone, password, token or payment data (FR-102, NFR-056). |
| AUD-06 | Disruptions keep their existing append-only history (`DisruptionChange`, FR-095), which already records actor, action, time, source, correlation id and a snapshot; they are linked, not recorded twice. |

## Out of scope

- A central, cross-service audit view and audit events on RabbitMQ (each service keeps its own trail).
- occupancy-service, which keeps its own `StaffAuditLog` for capacity configuration (FR-054).
- **Retention:** records are kept. See the [A-09 policy](../../../steering/decisions/A-09-history-retention.md)
  for closed operational history and the verification required before enforcement.
