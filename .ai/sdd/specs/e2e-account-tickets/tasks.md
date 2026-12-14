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

## Account layout: bounded ticket list (FR-034, NFR-060)

The two `.columns` cards ("Choose a ticket", "Your tickets") stretched to the same height, and "Your tickets" listed
every ticket, so both cards grew with each purchase. Decisions given with the task: no backend, API, ticket data or
purchase-flow change.

| ID | Requirements | Task | Done when |
|---|---|---|---|
| E2T-09 | FR-034, NFR-060, NFR-061 | `.columns { align-items: start; }`. "Your tickets" lists every ticket, usable (ISSUED, ACTIVE) first and each group newest first (`orderTickets` in `src/tickets.ts`), always inside a scroll box; "Your notifications" puts its `aria-live="polite"` item list in the same kind of box, with the Refresh button and the empty, loading and error messages outside it. One shared `.scroll-list` class (`max-height: 26rem; overflow-y: auto; overscroll-behavior: contain`, inner padding, visible `:focus-visible` outline); each box has `tabIndex={0}`, `role="region"` and an `aria-label` from `en.json` ("All your tickets", "All your notifications"). The tickets box wraps the `<ul>` so the list keeps its list semantics. No limit and no toggle. FR-034 unit tests for the order; e2e02: buy 4, all 4 in a focusable scroll box, no "Show all" button, the notifications box the same | lint, typecheck, unit, `test:e2e02`, `test:responsive` and `test:a11y` pass |
