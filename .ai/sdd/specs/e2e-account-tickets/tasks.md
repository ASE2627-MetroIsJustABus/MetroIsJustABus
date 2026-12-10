# Tasks — E2E-02 registration, ticket purchase and account ticket views (`MET-179`)

**Status:** Approved by the human on 2026-12-10 (AGENTS.md: no code
without approved tasks).
**Scope:** [requirements.md](requirements.md), [design.md](design.md). Web view, browser journey and system runner
only; no backend, schema or contract changes.

| Task | Req / check | Scope | Done when |
|---|---|---|---|
| E2T-01 | FR-034 (E2-04) | Tests first: `apps/web/tests/unit/tickets.unit.ts` for the price and terms formatting helpers (empty terms, null `remainingJourneys`/`validUntil`, minor units) | Unit tests exist and fail before E2T-04 |
| E2T-02 | E2-01 to E2-08 | Tests first: `apps/web/tests/e2e02-account-tickets.spec.ts`, Playwright project `e2e02-account-tickets`, npm script `test:e2e02` | Spec typechecks and lints; fails against the current UI (no My tickets) |
| E2T-03 | FR-034 | Add `/tickets` to the generate-api slice (the generator selects fixed routes only, see design §2); regenerate `src/api/generated/ticketing.d.ts` | `npm run typecheck` passes; regenerated file matches the script output |
| E2T-04 | FR-034, FR-102, NFR-024, NFR-060, NFR-061 | My tickets section, helpers module, i18n keys, invalidation after purchase; add the section to the `responsive.spec.ts` account flow | E2T-01 passes; lint, typecheck and build pass |
| E2T-05 | FR-033, FR-034, FR-036, FR-037, FR-081, FR-102 (E2-05, E2-08, E2-09) | `tests/system/run_e2e02_account_tickets.py` (on_stack browser run, ticketing and payment-sim reconciliation, `summary.json`) and `tests/system/tests/test_e2e02_account_tickets.py` with `req` markers | Runner passes on the disposable stack; ruff passes |
| E2T-06 | E2E-02 | `docs/testing/e2e-02-account-tickets.md` with the run's evidence; update the MET-179 row of `.ai/sdd/specs/ticketing-tests.md` | Linked; status matches the real result |
| E2T-07 | NFR-110, NFR-111 | Row in `docs/ai-evidence/log.csv` for the implementation | Row present, 18 columns |
| E2T-08 | — | Verification: ruff, web lint/typecheck/unit, verification-policy check, E2E-02 runner, NFR-060 runner, `scripts/ci-check.sh` or the gates not run listed | Exact commands and results reported |
