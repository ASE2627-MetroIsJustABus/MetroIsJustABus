# Requirements — E2E-02 registration, ticket purchase and account ticket views (`MET-179`)

**Status:** proposed with MET-179. Approval happens in `tasks.md` before any test or code.
**Source:** Linear MET-179 (original brief v1.0, pp. 3, 5 and 7–10: acceptance/system testing, component interactions
and failures). E2E-02 is an integrated acceptance scenario, not a new FR/NFR. Related keys: FR-036, FR-037.
**Decisions used:** [A-04 simulated payment scope](../../steering/decisions/A-04-simulated-payment-scope.md)
(accepted: only the payment simulator is exercised; no real payment is made or claimed).

## 1. Purpose

Verify the core passenger journey end to end on the real, disposable full stack (core-backend, ticketing-service,
payment-sim, notification-service, web): register, choose a ticket type, buy it, see it in the account and reconcile it
with the stored records, including a retry after a lost response.

The ticketing API already serves the passenger's tickets (`GET /api/ticketing/v1/tickets`,
`GET /api/ticketing/v1/tickets/{ticket_id}`, FR-034). The web app does not show them yet. This feature adds a
**My tickets** view to the passenger web app so the account view can be verified in a browser.

## 2. Acceptance checks

Each Linear acceptance criterion is split into checks that can be verified one by one.

| ID | Check | Linear AC | Req |
|---|---|---|---|
| E2-01 | A new passenger registers through the web UI with a generated address and password and is signed in | AC1 | FR-020, FR-021 (context) |
| E2-02 | The catalogue shows the seeded active ticket type's expected name, price, currency and conditions before the passenger chooses it | AC1 | FR-031 |
| E2-03 | Buying it with the simulated approving payment (`sim_approve`) ends `COMPLETED`; the UI shows the issued ticket id | AC1 | FR-032, FR-036, FR-037 |
| E2-04 | After a page reload and a new sign-in, **My tickets** lists that ticket with its type name, terms, price, currency and status | AC2 | FR-034 |
| E2-05 | The UI and API agree with the stored ticket on ID, type name, terms, price, currency and status. The stored `passenger_id` equals the registered user's ID. | AC2 | FR-034, FR-081 |
| E2-06 | A second passenger sees none of the first passenger's tickets: empty My tickets list, and 404 on the first passenger's ticket detail | AC2 | FR-102 |
| E2-07 | The browser's purchase response is lost after the server handled the request; the passenger clicks Buy again and the client resends the same `Idempotency-Key` and payload | AC3 | FR-033, NFR-013 |
| E2-08 | After the retry: exactly one purchase, one ticket, one `ISSUED` state change and one purchase outbox event for that key; payment-sim records one charge (`charge_count == 1`); My tickets shows one new ticket | AC3 | FR-033 |
| E2-09 | The evidence records the git commit, build snapshot digest, built image ids including the browser, compose project, commands with exit codes and the automated checks run, and states that the payment was simulated. A passing run requires a zero browser exit code. | AC4 | E2E-02 |

## 3. Out of scope

- Real payment providers, refunds and transfers (A-04, A-12).
- Ticket validation journeys and validation history content (E2E-03, MET-180). The view shows the
  `validationHistory` the API returns, but no validation is performed in this scenario.
- Staff views, ticket type editing (E2E-08, MET-185).
- Asynchronous `PENDING` completion through the reconciler (covered by FR-036 / MET-30 tests). E2E-02 uses the
  approving simulator token only.
- Changes to the ticketing API or its contracts: the endpoints exist; only the web's generated type slice grows.
- The shared dev or prod environment: everything runs on the disposable MET-83 Compose stack.

## 4. Non-functional constraints

- Web conventions: strict TypeScript, generated `openapi-typescript` types, TanStack Query for server state, i18n keys
  for all text, semantic and labelled markup, no persistence of account data, cache cleared on logout.
- The new view must keep the NFR-060 browser/viewport matrix (`responsive.spec.ts`) passing.
- Ticket timestamps are displayed in the operating timezone, `Europe/Lisbon` (NFR-033, A-01).
- Generated credentials are never written to argv, evidence, logs or files other than the existing test secret file.
- No personal data in evidence beyond generated `@example.invalid` addresses and UUIDs (NFR-056).

## 5. Open questions

None known. If the stack cannot simulate the lost response at the browser boundary, stop and ask instead of moving
the check to a lower layer.
