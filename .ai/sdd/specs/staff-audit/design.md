# Design — Staff audit trail (`MET-120`, `NFR-057`)

## Model (one `audit` app per service: core-backend, ticketing-service)

`AuditRecord` (table `audit_records`), append-only:

| Field | Type | Notes |
|---|---|---|
| `id` | UUID | `BaseModel` |
| `occurred_at` | timestamptz | server time of the change |
| `actor_id` | UUID | user id from the verified JWT (`request.user.id`) |
| `actor_role` | text | role claim (`staff`) |
| `action` | text | `<entity>.<verb>`, e.g. `line.created`, `schedule.published`, `ticket_type.retired` |
| `entity_type`, `entity_id` | text, UUID | the changed entity |
| `changes` | JSON | `{field: {"before": …, "after": …}}` for changed fields only (all fields on create); keys that look like credentials or contact data are dropped |
| `correlation_id` | text | from the request (`X-Correlation-Id`, NFR-070) |

Indexes: `(entity_type, entity_id, occurred_at)`, `(actor_id, occurred_at)`, `occurred_at`.
Append-only like `DisruptionChange`: `save()` on an existing row, `delete()`, `QuerySet.update()/delete()` and
`bulk_update()` raise `ValueError`.

## Writing

One helper, `audit.services.audited(request, action=…, entity_type=…, model=…, entity_id=…)`, a context manager used
by every staff write view around its existing service call:

1. open `transaction.atomic()`;
2. snapshot the entity's model fields by primary key (before; nothing for a create);
3. run the service call; the view sets `scope.entity_id` for a create;
4. snapshot again (after), diff, and insert the `AuditRecord`;
5. commit both, or roll both back.

Line patterns are snapshotted as the ordered stop ids of the changed direction. Service signatures do not change.

## Read API

`GET /api/core/v1/staff/audit` and `GET /api/ticketing/v1/staff/audit`, `IsStaff`, query `entityType`, `entityId`,
`actorId`, `from` (inclusive), `to` (exclusive); limit/cursor pagination ordered by `-occurred_at`; invalid query →
400. Disruptions: `GET /api/core/v1/staff/disruptions/{id}/history` (FR-095).

## Privacy

Actor is a UUID and a role. Audited entities (lines, stops, holidays, schedules, variants, trips, ticket types) hold
no personal data; the diff drops any key containing `password`, `token`, `secret`, `email` or `phone`.
