# FR-104: staff queries of past operational data (MET-81)

FR-104 (Should): staff retrieve past operational data, such as disruptions and validations, for a selected past
period. Results match the retained records and respect access control and the retention policy
[A-09](../../.ai/steering/decisions/A-09-history-retention.md): closed operational history is kept 12 months after
closure, backups 30 days. Tasks: H-1 to H-5 in
[data-lifecycles/tasks.md](../../.ai/sdd/specs/data-lifecycles/tasks.md). Recorded 2026-12-11.

## What existed and what was added

| Need | Existed | Added |
|---|---|---|
| Past disruptions for a period | `GET /api/core/v1/staff/disruptions?periodFrom&periodTo`: operating period overlaps `[from, to)`, closed ones included for staff, `lineId`/`stopId`/`tripId`, `type`, `status`, cursor pagination (`limit`, `cursor`). Change history per disruption: `…/{id}/history` (FR-095) | The A-09 retention notice; FR-104 tests for this route |
| Past validations for a period | The FR-082 selector `list_validation_activity` (period, stop, validator, ticket type, result) with tests, but **no route**. Per ticket: `GET /api/ticketing/v1/staff/tickets/{id}/validations` (FR-084) | **`GET /api/ticketing/v1/staff/validations`** on that selector |
| Retention | No automated expiry; A-09 asks for follow-up tasks before any is built | Notice header only (below) |
| Web | No staff screens in the web app | Nothing (skipped) |

## Routes

**`GET /api/core/v1/staff/disruptions`** (staff only):
- Parameters: `periodFrom`, `periodTo` (ISO 8601; window `[from, to)`), `lineId`, `stopId`, `tripId`, `type`,
  `status`, `match`, `limit`, `cursor`.
- It returns every disruption whose operating period overlaps the window, newest first. A disruption ending exactly at
  `periodFrom`, or starting exactly at `periodTo`, is excluded.
- `periodTo <= periodFrom` gives **422** `INVALID_DISRUPTION_PERIOD`. That is the existing rule of this list
  (FR-014, MET-12/18), which treats an impossible period as a business-rule error; this ticket asked for 400 (see
  Limitations).

**`GET /api/ticketing/v1/staff/validations`** (staff only, new):
- Parameters: `from` and `to`, both required (ISO 8601, UTC); window `[from, to)` on the decision time.
- Optional filters: `result` (`ACCEPTED`/`REJECTED`), `validatorId`, `stopId`, `ticketTypeId`; plus `limit` (default
  50, max 200) and `cursor`.
- It returns accepted and rejected attempts, newest first. Each item:
  - `id`, `decidedAt`, `deviceTime`, `result`, `reason`;
  - `validatorId`, `stopId`;
  - `ticketId` (null for an unknown ticket), `presentedTicketId`, `ticketTypeId`, `ticketTypeCode`.
- **No passenger data:** no `passengerId`, name or e-mail.
- Missing `from`/`to`, `from >= to`, a bad date or an unknown `result` give **400** `VALIDATION_ERROR`. A visitor gets
  401 and a passenger 403. The route is in the ticketing OpenAPI contract
  ([ticketing.v1.json](../../contracts/openapi/ticketing.v1.json)).

## Retention (A-09)

Nothing expires automatically (A-09 leaves the lifecycle timestamps and expiry to follow-up tasks), so both routes
return everything that is retained. When the requested period starts more than 12 months (365 days) before now, the
response also carries:

```
X-Retention-Notice: A-09: closed operational history is kept 12 months after closure; this period starts earlier, so older records may be missing.
```

Backups (30 days) are not queried by these routes.

## Tests

| Test | Result (2026-12-11) |
|---|---|
| `apps/core-backend/disruptions/tests/test_fr104_staff_history.py` (`test-core`) | **8 passed**. Covers: both window edges excluded; closed disruptions included; line and stop filters; pages with `limit=1` together equal the stored records (ids, titles, start times); an empty or reversed window gives 422; visitor 401, passenger 403; retention notice present for a 400-day window (results still returned) and absent for a recent one |
| `apps/ticketing-service/tickets/tests/test_fr104_staff_validations.py` (`test-ticketing`, PostgreSQL) | **14 passed**, on the FR-082 activity fixture: two periods, three validators, two ticket types, accepted and rejected. Covers: both outcomes, newest first; half-open window (`from` included, `to` excluded); ticket, type, validator and stop on each item, no passenger keys, unknown ticket shown by `presentedTicketId`; filters `result`, `validatorId`, `stopId`, `ticketTypeId`; pages with `limit=2` together equal the stored records; 7 invalid queries give 400; visitor 401, passenger 403; retention notice |
| NFR-050 endpoint inventories | Core and ticketing classify routes by their `IsStaff` permission. The new ticketing route is staff-protected and covered by the inventory's visitor-401 and passenger-403 checks. Ticketing tickets, FR-082 and inventory: 21 passed; core disruptions and common: 164 passed |

## Limitations

- **Reversed core period gives 422, not 400.** The core list keeps its existing, tested rule; changing it to 400
  would also change the public FR-014 list. Ticketing uses 400, as the sales-usage route does.
- **No automated retention expiry.** Old history is returned until expiry is built; the header only warns.
- **"12 months" is counted as 365 days.**
- **No web screen.** The web app has no staff screens.
- **Other history not covered here:** occupancy usage history (staff usage analytics) and the per-disruption change
  history (FR-095) already exist and were not changed. No full-stack run was made (speed rules).
