# Authorised tasks — MET-82 / FR-105

The human's request "Work on Linear issue MET-82" authorises these tasks. Human review remains pending.

1. Classify every NFR-032 entity as stable or operational in `docs/architecture/data-lifecycles.json`.
2. Add AST architecture guards (R1–R4) with negative controls in `tests/architecture/test_fr105_data_lifecycles.py`.
3. Add core-backend lifecycle tests (R5–R8) in `apps/core-backend/common/tests/test_fr105_lifecycle_separation.py`,
   tagged `@pytest.mark.req("FR-105")`; check they fail on an injected stable overwrite.
4. Run lint, architecture and core-backend tests; record review, limitations and the AI-evidence row.
   No push, PR or merge by the agent.

# Authorised tasks — MET-80 / FR-103

The human's request "/implement-issue MET-80" and the approved plan (2026-12-10: retention only, add
`SubscriptionHistory`) authorise these tasks. Human review remains pending.

5. Record the FR-103 retained entity set, A-09 policy and hard-delete allowlist in `docs/architecture/data-lifecycles.json`;
   map `SubscriptionRevision` to `subscriptions.SubscriptionHistory` in `docs/architecture/entity-ownership.json`.
6. Add the AST guard `tests/architecture/test_fr103_history_retention.py` with negative controls.
7. Write `@pytest.mark.req("FR-103")` tests first: core-backend (retired schedule, closed disruption, deactivated
   line), ticketing-service (retired ticket type), notification-service (subscription periods, inbox after cancel).
8. Add `subscriptions.SubscriptionHistory`, migration `0003` with backfill, and write periods in subscription services.
9. Run lint, architecture and component tests and the migration check; record review, limitations and the AI-evidence
   row. No push, PR or merge by the agent.

## Staff historical queries (FR-104)

FR-104 (Should): staff retrieve past operational data (disruptions, validations) for a selected past period; results
match retained records and respect access control and the retention policy (A-09: closed operational history kept
12 months after closure; backups 30 days). Linear: MET-81. Status: approved by xia on 2026-12-11 (PR #157 review);
proposed and implemented in the same pull request.

| ID | Task | Done when |
|---|---|---|
| H-1 | Inventory. Core `GET /api/core/v1/staff/disruptions` already takes `periodFrom`/`periodTo` (overlap with the operating period, `[from, to)`), includes closed ones for staff, filters by line/stop and is paginated; change history is FR-095. Ticketing has the FR-082 selector `list_validation_activity` but no staff route. The web app has no staff screens | recorded in `docs/testing/fr-104-staff-history.md` |
| H-2 | `GET /api/ticketing/v1/staff/validations?from&to` (both required, `from < to` else 400): accepted and rejected attempts decided in `[from, to)`, newest first, cursor-paginated; optional `result`, `validatorId`, `stopId`, `ticketTypeId`; ticket id, ticket type, validator, stop, outcome and reason, no passenger data. Staff only | `@pytest.mark.req("FR-104")` tests pass on PostgreSQL |
| H-3 | A-09 notice, no automated expiry: when the requested period starts more than 12 months (365 days) ago, both routes add `X-Retention-Notice`; they still return everything that is retained | tests for both routes |
| H-4 | Core tests for the existing route as FR-104 evidence: overlap edges (ending exactly at `from`, starting at `to`), closed included, line/stop filters, pagination, staff only, reversed period, equality with stored records. NFR-050 inventory covers the new route as staff-protected | tests pass |
| H-5 | OpenAPI contract regenerated for ticketing; `docs/testing/fr-104-staff-history.md`; evidence row. Web history view skipped (no staff screens) | written |
