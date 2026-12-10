# Tasks — Staff ticket lookup for support (`MET-69`, `FR-084`)

**Status:** proposed with MET-69 (scope from the Linear issue; approval in PR review).
**Scope:** read-only staff API in ticketing-service. No web view (apps/web has no staff area yet).
**Sources:** [ticket-validation spec](../ticket-validation/), [FR-041 rule table](../../../docs/decisions/fr-041-ticket-validity-decision-table.md),
[conventions](../../steering/conventions.md) (staff paths, errors, pagination), FR-101 (staff role), FR-102/NFR-056
(no personal data beyond UUIDs).

| Task | Req | Scope | Done when |
|---|---|---|---|
| STL-01 | FR-084 | Write `@pytest.mark.req("FR-084")` tests first in `apps/ticketing-service/tickets/tests/test_staff_ticket_lookup.py`: full history after accepted and rejected validations, counts matching the database, visitor 401, passenger 403 (own ticket included), unknown 404, no personal data, bounded query count | tests exist and fail before STL-02 |
| STL-02 | FR-084, FR-101 | `GET /api/ticketing/v1/staff/tickets/{ticketId}` (ticket, state changes, journeys and validity from the validation evaluator) and `GET .../staff/tickets/{ticketId}/validations` (attempts newest first, limit/cursor pagination), `IsStaff`, read-only | STL-01 passes |
| STL-03 | NFR-006, NFR-050 | Regenerate `contracts/openapi/ticketing.v1.json`; the NFR-050 endpoint inventory classifies both routes as staff-protected | contracts drift check and inventory test pass |
| STL-04 | FR-084 | Evidence `docs/testing/fr-084-staff-ticket-lookup.md`; MET-69 row in `ticketing-tests.md` | linked |
