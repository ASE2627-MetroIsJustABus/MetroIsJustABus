# Passenger profile and contact data: tasks (FR-022)

FR-022 (Should): a passenger views their profile and updates the contact data used for notifications. Identity data is
not freely editable: [A-14](../../../steering/decisions/A-14-identity-edit-limits.md). Linear: MET-21. Status:
proposed with MET-21 (approval in PR review).

| Task | Requirements | Done when |
|---|---|---|
| PP-T1 | FR-022, A-14, FR-102 | `GET /api/core/v1/me/profile` returns the caller's own `id`, `email`, `fullName` (all read-only) and `contactEmail`, `phone`. Passengers only: a visitor gets 401, staff 403. |
| PP-T2 | FR-022, A-14 | `PATCH /api/core/v1/me/profile` accepts only `contactEmail` (email format) and `phone` (≤ 32 characters: digits, spaces, `+ - ( ) .`). Any of `id`, `email`, `fullName`, `role`, `status`, or an unknown field, gives 400 `VALIDATION_ERROR` and nothing is changed. |
| PP-T3 | FR-022, NFR-050 | `@pytest.mark.req("FR-022")` tests (view, update, invalid values, protected fields unchanged, owner isolation, 401/403). The NFR-050 inventory classifies the route as passenger-protected. |
| PP-T4 | FR-022 | Web: Account → Profile, with email and full name read-only and a form for contact email and phone; catalogue texts; typed client regenerated; unit test for the form helper. |

## Account deletion and personal data (FR-023, NFR-056)

FR-023 (Should): a passenger deletes their own account. NFR-056 (Must): personal data is minimised and protected, and
passengers can access, correct and delete it. Policy: [A-09](../../../steering/decisions/A-09-history-retention.md).
Access and correction are PP-T1 and PP-T2. Linear: MET-22, MET-119. Status: proposed with MET-119; PP-T5 to
PP-T11 approved by xia on 2026-12-10 in the PR #147 review.

| Task | Requirements | Done when |
|---|---|---|
| PP-T5 | FR-023, NFR-056, A-09 | `DELETE /api/core/v1/me/account` with body `{"password"}`, passengers only (visitor 401, staff 403), always the caller's own account. A missing password gives 400 `VALIDATION_ERROR`; a wrong one gives 401 `INVALID_CREDENTIALS`, and nothing changes. Success is 204, in one transaction: every open session is revoked, the role is revoked, the user is `DISABLED` with the login email replaced by a non-identifying placeholder and the password hash replaced, and the `AccountProfile` row (full name, contact email, phone) is deleted. The user id stays as the reference for retained history. A repeat call with the old token gives 401. |
| PP-T6 | FR-023, NFR-056, FR-064 | In the same transaction, core enqueues `PassengerAccountDeleted` v1 (`core.account.deleted`) through its outbox. The payload carries only `passengerId` and `deletedAt`. A generated schema and an example sit in `contracts/events/` and `contracts/examples/`; the contracts job checks the drift and validates them. |
| PP-T7 | NFR-056, A-09 | notification-service consumes the event once per `eventId` (inbox): it ends the passenger's active subscriptions and closes their history periods, disables their preferences and closes the preference history, and records the passenger as deleted. Subscription, preference, inbox and notification history is kept. Every later delivery to that passenger is suppressed, including a delayed event whose time is before the deletion and a `TicketPurchased` arriving after it. A duplicate event changes nothing. |
| PP-T8 | NFR-056, A-09 | ticketing-service stores no name or contact data, only the opaque `passengerId` from the token. Tickets, purchases and validations are unchanged (issued terms and history preserved). No consumer is added; `passengerId` is documented as a pseudonymous reference. |
| PP-T9 | FR-023, NFR-056, NFR-050 | `@pytest.mark.req("FR-023")` / `("NFR-056")` tests for PP-T5 to PP-T7. The NFR-050 test classifies the route as passenger-protected, and the authz matrix lists it. |
| PP-T10 | FR-023 | Web: Account → Profile gains "Delete account", with a password field and a warning about what is removed and what is kept (ticket history). On success the passenger is signed out. Catalogue texts; typed core client regenerated; unit test for the form helper. |
| PP-T11 | NFR-056 | `docs/testing/nfr-056-personal-data.md`: personal-data inventory per component (field, purpose, readers, A-09 retention, effect of deletion), the access, correction and deletion routes, tests and limitations. |
