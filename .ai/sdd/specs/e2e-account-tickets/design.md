# Design — E2E-02 registration, ticket purchase and account ticket views (`MET-179`)

See [requirements.md](requirements.md) for the checks E2-01 to E2-09.

## 1. Overview

Three parts, all on existing services and contracts:

1. **Web: My tickets view** in `apps/web` (the only product change).
2. **Browser journey**: a Playwright spec that drives the real web app on the disposable MET-83 stack.
3. **System runner**: a Python coordinator that starts the stack, runs the browser journey, and reconciles what the
   browser saw with the ticketing and payment-sim databases, then writes evidence.

No ticketing, core or payment-sim code, schema, migration or contract changes.

## 2. Web: My tickets view

- **Types**: add `/api/ticketing/v1/tickets` to `slices.ticketing` in `apps/web/scripts/generate-api.mjs`;
  regenerate `apps/web/src/api/generated/ticketing.d.ts` with `npm run generate:api`. The path already exists in
  `contracts/openapi/ticketing.v1.json`, so no contract changes. The detail path `/tickets/{ticket_id}` is not added:
  `contracts/generate_openapi.py --path` selects fixed routes only, and the view needs only the list. The browser
  journey calls the detail through `page.request`, which does not use the generated types.
- **Component**: a `Tickets` section rendered by `Passenger` in `apps/web/src/main.tsx`, or a small
  `src/tickets.tsx` if `main.tsx` grows past readability. A `section` labelled by its heading ("Your tickets"), a list
  of tickets with type name, status, price/currency, `validUntil`/`remainingJourneys` when present, the ticket id and
  any returned validation history. Issue, validity and validation timestamps use `Europe/Lisbon` (NFR-033).
- **Server state**: `useQuery({ queryKey: ["tickets", session.user.id], ... GET /tickets })`. The purchase mutation's
  `onSuccess` also invalidates `["tickets", userId]`. Account data stays in memory; logout already cancels queries and
  clears the cache (`App.signOut`).
- **Pure helpers** (unit-tested): formatting of price (`priceCents` → `12.50 EUR`) and of the optional terms
  (`remainingJourneys`, `validUntil`), kept in a small module so `node --test` can import them without React.
- **States**: loading (`role="status"`), empty, error/stale (`role="alert"`, the existing `stale` message, NFR-024).
- **i18n**: new keys in `src/en.json` only; no hard-coded strings.
- **Responsive**: the section reuses the existing `card` layout. `responsive.spec.ts` account flow gains the new
  heading as a content item so NFR-060 covers it.

## 3. Browser journey (`apps/web/tests/e2e02-account-tickets.spec.ts`)

New Playwright project `e2e02-account-tickets` (Desktop Chrome) and npm script `test:e2e02`, so the NFR-001 and NFR-060
runs keep their own projects. Writes JSON evidence to `E2E02_OUT` (default `/tmp/e2e02`), never credentials.

1. **E2-01** Register passenger A with `e2e02-a-<uuid>@example.invalid` and a generated password held only in memory;
   capture the user id from the login response.
2. **E2-02** Assert the seeded catalogue offer's name, price, currency and displayed conditions before buying it.
3. **E2-03** Click Buy; wait for the `POST /purchases` response: 201, `COMPLETED`, `ticketId`; the status region shows it.
4. **E2-07** Lost response: install `page.route("**/api/ticketing/v1/purchases", ...)` once. The handler calls
   `route.fetch()` (the request, with its `Idempotency-Key`, reaches the server and is handled), records the key and
   the response status, then `route.abort("connectionreset")`. The UI shows the error. Remove the route, click Buy
   again; record the second request's `Idempotency-Key` and assert it equals the first and the response is the stored
   `COMPLETED` purchase with the same `ticketId`. This relies on the existing `intent` ref in `Passenger`, which keeps
   the key while a purchase for that type has no terminal response.
5. **E2-04** Reload the page, sign in again as A; My tickets shows exactly 2 tickets (step 3 and the one from the
   retried purchase), each with type, status, terms and price/currency.
6. **E2-06** Sign out; register passenger B; My tickets is empty. Using B's token from its login response,
   `GET /api/ticketing/v1/tickets/{A's ticket id}` returns 404.
7. Write `journey.json`: passenger ids, purchase ids, ticket ids, idempotency keys, statuses and the UI-rendered ticket
   fields, for the runner to reconcile.

A separate check serves a ticket list fixture in a browser configured for Los Angeles and asserts the rendered
validation history and Lisbon timestamps across midnight. It does not submit a validation.

## 4. System runner (`tests/system/run_e2e02_account_tickets.py`)

- Reuses `run_distributed_architecture.demonstrate(stack_evidence, on_stack=...)`, as `run_responsive_web.py` does: the
  stack is built from an allowlisted snapshot of the working tree, started, health-checked and torn down by that
  function.
- `on_stack(project, dc)`:
  1. `dc("run", "--rm", "-T", "-v", f"{raw}:/e2e02", "-e", "E2E02_OUT=/e2e02", "browser", "npm", "run", "test:e2e02",
     "--", "--reporter=list,json")`, then read `journey.json` and the Playwright JSON report.
  2. **E2-05 / E2-08** reconcile with `dc exec -T ticketing-api python manage.py shell -c ...` (code, no secrets, on
     argv; output marked `MET83_JSON=` as in `duplicate_effects.py`): for each purchase id, one `Purchase`, one
     `Ticket` with `passenger_id` = A, terms/price/currency equal to the UI values, one `TicketStateChange` to
     `ISSUED`, one purchase `OutboxEvent`; and A owns exactly 2 tickets, B none.
  3. **E2-08** in `payment-sim`: one `Payment` per purchase id with `charge_count == 1` and `status == "APPROVED"`.
     `request_count` is recorded only: the retry is answered from ticketing's stored response and does not need to
     reach the simulator.
- **E2-09** `summary.json` holds the requirement/issue ids, git commit, snapshot digest and image ids (including the browser), compose
  project, each command with its exit code, the Playwright stats, the reconciliation results, and
  `"payment": "simulated (payment-sim, sim_approve); no real payment"`. Result `pass` requires a zero browser exit
  code and every check to pass.
- **Pytest entry** `tests/system/tests/test_e2e02_account_tickets.py`: calls the runner's `verify(out, stack)` and is
  marked `system`, `integration`, and `req` for FR-033, FR-034, FR-036, FR-037, FR-102. It is not part of the fast CI
  selections (`-m "not system"`), like `test_duplicate_effects.py`.

## 5. Risks and alternatives

- **Lost response at the browser boundary**: `route.fetch()` + `route.abort()` loses the response after the server
  committed, which is what AC3 describes. A proxy that drops the socket (as in MET-98's `post_effect_probe.py`) tests
  the same at the HTTP-client layer and is already covered there; it is not repeated.
- **Second purchase in step 4** makes two tickets for A. This is intended: it proves the retry did not add a third.
- **Flakiness**: the inbox already polls every second; the spec waits on responses and locators, never sleeps.
- **Responsive matrix**: a new section can break NFR-060 on small viewports; T4 re-runs the matrix.
