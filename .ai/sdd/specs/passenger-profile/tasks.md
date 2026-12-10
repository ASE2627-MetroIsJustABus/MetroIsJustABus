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
