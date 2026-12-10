# NFR-057: staff audit trail

NFR-057 (Should) says: "Staff actions that change network, tickets or disruptions shall be logged (audit trail)."

MET-120, 2026-12-09, base `5299882`. Spec: [`.ai/sdd/specs/staff-audit/`](../../.ai/sdd/specs/staff-audit/)
([requirements](../../.ai/sdd/specs/staff-audit/requirements.md), [design](../../.ai/sdd/specs/staff-audit/design.md),
[tasks](../../.ai/sdd/specs/staff-audit/tasks.md)).

## What is audited

| Service | Audited actions (`action`, `entity_type`) | Where |
|---|---|---|
| core-backend, network | `stop.created`, `stop.updated`, `stop.deactivated`, `line.created`, `line.updated`, `line.deactivated`, `line.pattern_set` | `network/api/views.py` |
| core-backend, schedules | `holiday.created/updated/deactivated`; `schedule.created/updated/published/revised/retired`; `schedule_variant.created/updated/deactivated`; `scheduled_trip.created/updated/deactivated` | `schedules/api/views.py` |
| core-backend, disruptions | Already audited by the append-only `DisruptionChange` (FR-095): actor, action (`REGISTERED`, `UPDATED`, `CLOSED`), source, correlation id, time and a snapshot. Read via `GET /api/core/v1/staff/disruptions/{id}/history`. **Not recorded twice**; the core audit API description links it. | `disruptions/` |
| ticketing-service | `ticket_type.created`, `ticket_type.updated`, `ticket_type.retired` | `ticket_types/api/views.py` |
| occupancy-service | Out of scope: it keeps its own `StaffAuditLog` for capacity configuration (FR-054) | — |

Totals: 21 core actions, 3 ticketing actions, and the 3 disruption actions already covered by FR-095. Ticketing has
no other staff write endpoint; the staff ticket lookup is read-only.

## Record shape

`AuditRecord` (table `audit_records`, a new `audit` app in each service; migrations `audit/0001_initial` in
core-backend and in ticketing-service, and no existing migration changed):
- `occurred_at` (server time);
- `actor_id` (user UUID from the JWT) and `actor_role`;
- `action`, `entity_type`, `entity_id`;
- `changes`: `{field: {"before": …, "after": …}}` holding only the changed fields, or every field on a create. For a
  line pattern, the value is the ordered stop ids per direction;
- `correlation_id`.

How it is written:
- One helper, `audit.services.audited(...)`, wraps every staff write call in a single `transaction.atomic()`. It
  snapshots the entity before and after the call and inserts the record in the same transaction.
- If the change fails, no record is written; if the record fails, the change is rolled back.
- Records are append-only: `save()` on an existing row, `delete()`, `QuerySet.update()`/`delete()` and
  `bulk_update()` all raise.

**Privacy:** the actor is a UUID plus a role. The audited entities hold no personal data, and the diff drops any key
containing `password`, `token`, `secret`, `email` or `phone` (FR-102, NFR-056).

## Read API

`GET /api/core/v1/staff/audit` and `GET /api/ticketing/v1/staff/audit`:
- **Filters:** `entityType`, `entityId`, `actorId`, `from` (inclusive) and `to` (exclusive). An invalid value gives
  400.
- **Order and paging:** newest first, with limit/cursor pagination.
- **Access:** `IsStaff`. A visitor gets 401 and a passenger 403, in the standard error shape.

The ticketing contract `contracts/openapi/ticketing.v1.json` was regenerated; the change is additive only. core-backend
has no committed OpenAPI contract.

## Tests

`@pytest.mark.req("NFR-057")`.

| File | Tests | Covers |
|---|---|---|
| [`apps/core-backend/audit/tests/test_staff_audit.py`](../../apps/core-backend/audit/tests/test_staff_audit.py) (SQLite, `test-core`) | 8 | One journey through all **21** write paths: each request adds exactly one record with the right action, entity, actor, role and correlation id; changed-field diffs (`stop.updated` name and version, `line.pattern_set` stops, `schedule.published` status). Also: rejected edits (404, 400, invalid pattern) record nothing; a failed audit insert returns 500 and rolls the change back; append-only; a disruption creates its `DisruptionChange` but no `AuditRecord`; read API filters, pagination, 400, visitor 401, passenger 403; no personal data; read query count independent of record count (at most 6, including authentication) |
| [`apps/ticketing-service/audit/tests/test_staff_audit.py`](../../apps/ticketing-service/audit/tests/test_staff_audit.py) (PostgreSQL, `test-ticketing`) | 10 | create, update (changed fields only) and retire each give one record; rejected or failed edits record nothing; rollback on audit failure; append-only; read API filters, pagination and 400; 401 and 403; no personal data; query count at most 2 and constant |

Results:
- core-backend: full unit suite **264 passed**, 8 of them audit.
- ticketing-service: full suite **320 passed, 2 skipped** on PostgreSQL 17, 10 of them audit.
- `makemigrations --check`: clean in both.

The staff-route lists in `apps/ticketing-service/common/tests/test_permissions.py` and
`apps/core-backend/common/tests/test_staff_boundary.py` gained the new audit routes. The NFR-050 endpoint inventories
classify them as staff-protected automatically.

## Limitations

- **Retention:** records are kept. The retention period is **Pending A-09** (MET-162, history retention), a team
  decision.
- **No central view:** there is no central audit view and no audit event on RabbitMQ; each service keeps its own
  trail.
- **Occupancy** keeps its own `StaffAuditLog`.
- **Append-only is enforced in the application,** like `DisruptionChange`. There is no database trigger, so a
  database administrator could still change rows.
- **One entity per record:** a schedule publish that supersedes another schedule, or a trip update that replaces stop
  times, records the main entity's fields only. Related rows changed by the same service call are not diffed.
