# Tasks — Staff audit trail (`MET-120`, `NFR-057`)

**Status:** proposed with MET-120 (approval in PR review).

| Task | Scope | Done when |
|---|---|---|
| AUD-T1 | This spec (requirements, design, tasks) | reviewed |
| AUD-T2 | Tests first, `@pytest.mark.req("NFR-057")`: one record per audited write path with actor, action, entity, changes and correlation id; rejected edit → none; change and audit roll back together; append-only; read API filters, pagination, 401/403; no personal data; bounded queries | tests exist |
| AUD-T3 | ticketing-service: `audit` app, `AuditRecord`, migration `0001`, `audited` helper on ticket type create/update/retire, `GET staff/audit` | ticketing tests pass on PostgreSQL |
| AUD-T4 | core-backend: same app, migration, helper on all 21 network and schedule write paths, `GET staff/audit`; disruptions linked to FR-095 history | core tests pass |
| AUD-T5 | Regenerate `contracts/openapi/ticketing.v1.json` (core has no committed contract); NFR-050 inventory and staff-route lists classify the new routes as staff-protected | drift check and inventory tests pass |
| AUD-T6 | Evidence `docs/testing/nfr-057-staff-audit.md`; log row | linked |
