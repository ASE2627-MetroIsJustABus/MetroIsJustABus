# Authorised tasks — MET-82 / FR-105

The human's request "Work on Linear issue MET-82" authorises these tasks. Human review remains pending.

1. Classify every NFR-032 entity as stable or operational in `docs/architecture/data-lifecycles.json`.
2. Add AST architecture guards (R1–R4) with negative controls in `tests/architecture/test_fr105_data_lifecycles.py`.
3. Add core-backend lifecycle tests (R5–R8) in `apps/core-backend/common/tests/test_fr105_lifecycle_separation.py`,
   tagged `@pytest.mark.req("FR-105")`; check they fail on an injected stable overwrite.
4. Run lint, architecture and core-backend tests; record review, limitations and the AI-evidence row.
   No push, PR or merge by the agent.
