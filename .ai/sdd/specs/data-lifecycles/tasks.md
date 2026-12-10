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
