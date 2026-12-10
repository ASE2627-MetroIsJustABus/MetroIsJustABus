# E2E-02 — Registration, ticket purchase and account ticket views (MET-179)

**Status: Automated, passed locally (2026-12-10).** The full-stack run passed all 9 checks (E2-01 to E2-09) on a
disposable MET-83 stack. The original run is preserved in [summary.json](e2e-02-account-tickets/summary.json)
and [journey.json](e2e-02-account-tickets/journey.json). No CI job runs this scenario yet.

Spec: [requirements](../../.ai/sdd/specs/e2e-account-tickets/requirements.md),
[design](../../.ai/sdd/specs/e2e-account-tickets/design.md),
[tasks](../../.ai/sdd/specs/e2e-account-tickets/tasks.md).
Payment is **simulated** (A-04): payment-sim with `sim_approve`. No real payment is made or claimed.

## What runs

| Part | File | Checks |
|---|---|---|
| My tickets view (web) | `apps/web/src/main.tsx`, `apps/web/src/tickets.ts`, `apps/web/src/en.json` | Shows the passenger's tickets from `GET /api/ticketing/v1/tickets` (FR-034) |
| Helper unit tests | `apps/web/tests/unit/tickets.unit.ts` | Price in minor units, terms entries, optional facts, i18n keys |
| Browser journey | `apps/web/tests/e2e02-account-tickets.spec.ts` (`npm run test:e2e02`) | E2-01 to E2-08 (browser side), writes `journey.json` |
| Full-stack runner | `tests/system/run_e2e02_account_tickets.py` | Runs the journey on the MET-83 stack; reconciles with ticketing and payment-sim records (E2-05, E2-06, E2-08); writes `summary.json` (E2-09) |
| Pytest entry | `tests/system/tests/test_e2e02_account_tickets.py` | Same as the runner; marked `system`, `integration` |
| NFR-060 matrix | `apps/web/tests/responsive.spec.ts` | Purchase flow now also checks the My tickets heading and ticket number |

The lost response (E2-07) is produced at the browser boundary: `page.route` → `route.fetch()` lets the server handle
the purchase, then `route.abort("connectionreset")` drops the response. The retry must resend the same
`Idempotency-Key` and receive the stored `COMPLETED` response, and the stores must hold one purchase, one ticket, one
`ISSUED` state change, one outbox event and one approved charge for it.

The purchase journey checks the seeded offer's name, conditions and price in EUR. The runner compares each
ticket's visible name, terms, price/currency and status with the stored record. A separate Playwright fixture
checks returned validation history and Lisbon date formatting in a browser configured for Los Angeles.

The revised `summary.json` records the browser image ID, browser exit code and build snapshot digest.
The digest is the SHA-256 of the sorted path-to-file-hash manifest captured by the stack runner. A passing result
requires the browser process to exit with code 0.

## PR #131 verification (2026-12-10, local)

The revised full-stack runner passed all 9 reconciliation and journey checks, with 2 Playwright tests passed and
browser and cleanup exit codes of 0. The NFR-060 matrix passed 12 tests. Both runs used the Fedora SELinux
adjustment described in the original run below.

- Source snapshot `b1044b20a8578a3ad1c23d7922408b7f6c16294da8c5c25363766348768820b1`
- Browser image `sha256:8146628433c0656741a9d2b43a6c75cfa32c8dad50414603400f6a9133307426`

## Run

```sh
uv run tests/system/run_e2e02_account_tickets.py --out <new dir> --stack-evidence <tmp>/e2e02-stack.json
```

Needs Docker with the Compose plugin. The runner builds every image from a snapshot of the working tree, starts the
disposable stack, runs the NFR-001 browser purchase, then the E2E-02 journey, and removes the stack. It is not part of
a CI job yet.

## Results (2026-12-10, local)

| Check | Command | Result |
|---|---|---|
| Lint | `uvx ruff@0.16.9 check .`, `uvx ruff@0.16.9 format --check .` | pass |
| Web lint, types | `npm run lint`, `npm run typecheck`, `npm run build` | pass |
| Web unit tests | `node --test tests/unit/*.unit.ts` in `node:24-bookworm-slim` (CI's Node) | 11/11 pass |
| Generated types | `node scripts/generate-api.mjs --check` | pass |
| Verification policy | `python -m scripts.testing.check_verification_policy --check` | pass |
| Guards | `pytest tests/quality tests/architecture tests/pipeline` | 188 passed |
| Full-stack E2E-02 | `uv run tests/system/run_e2e02_account_tickets.py --out <dir> --stack-evidence <file>` | **pass, 9/9 checks**; Playwright 1 passed; stack cleanup exit 0 |
| NFR-060 matrix with the new section | `uv run tests/system/run_responsive_web.py --out <dir> --stack-evidence <file>` | **pass, 12/12** (account, purchase, notifications x 4 projects) |

### Full-stack run

Source `2622ded` (branch `MET-179-e2e02-account-tickets`) plus the uncommitted MET-179 working tree, as listed in
`summary.json` › `source.working_tree`; Docker Engine 29.10.1, Compose 5.8.1; compose project `met83-496e802005ec`.

| Check | Observed |
|---|---|
| E2-01 to E2-04 | Registered, bought (201 `COMPLETED`), reloaded, signed in; My tickets listed the 2 issued tickets |
| E2-07 | Response of purchase `210569c5…` lost after a 201; the retry sent the same `Idempotency-Key` (`57211731…`) and got the same 201 body |
| E2-08 | Each purchase: 1 purchase row, 1 ticket, 1 `ISSUED` state change, 1 outbox event; payment-sim: 1 `APPROVED` payment with `charge_count` 1 per purchase (`request_count` 1: the retry was answered from ticketing's stored response) |
| E2-05 | Both API tickets equal their stored rows (passenger, terms, price, currency, status, type); rendered ids equal stored ids |
| E2-06 | Passenger B owns 0 tickets, gets an empty My tickets and 404 on A's ticket |
| E2-09 | `summary.json`: revision, image ids, compose project, every command with its exit code, the simulated-payment statement |

**Local workaround (not a repository change).** This Fedora host runs SELinux enforcing, which blocked the Postgres
containers from reading the runner's bind-mounted secret files (`Permission denied` on `/run/secrets/core_password`,
first attempt). The runs above were made from a throwaway copy of the working tree whose
`tests/system/distributed-architecture.compose.yml` adds `security_opt: [label=disable]` to every service; that change
shows up in `summary.json` as a modified compose file. Ubuntu CI runners have no SELinux and need no such change.

**Defect found by the NFR-060 run, fixed.** On the tablet and phone projects, the wrapped 36-character ticket number
failed the "not covered" check: an inline `<code>` split over two lines has a bounding box whose centre lies outside
its text. `code` is now `inline-block`, and the matrix then passed 12/12.

On the local Node 22.23, three existing `fetch-timeout.unit.ts` tests are cancelled ("Promise resolution is still
pending"). Those files are unchanged by this work, and they pass on Node 24.

## Limits

- The view lists the first page (up to 50 tickets) of `GET /tickets`; no paging control yet.
- The detail endpoint `/tickets/{ticket_id}` is not in the web's generated types: the generator selects fixed routes
  only. The journey calls it through `page.request`.
- No CI job runs the scenario yet; the pass above is a local run.
