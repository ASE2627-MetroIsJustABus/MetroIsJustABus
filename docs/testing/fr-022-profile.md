# FR-022: passenger profile and contact data (MET-21)

FR-022 (Should): a passenger views their profile and updates the contact data used for notifications. Identity data is
not freely editable, as decided in [A-14](../../.ai/steering/decisions/A-14-identity-edit-limits.md).

- **Tasks:** [passenger-profile/tasks.md](../../.ai/sdd/specs/passenger-profile/tasks.md).
- **Date:** 2026-12-10, on the MET-12/18 branch.

## Route

`GET` and `PATCH /api/core/v1/me/profile`, for passengers only. The profile is always the caller's own (FR-102); a
visitor gets 401 and staff get 403.

| Field | GET | PATCH | A-14 |
|---|---|---|---|
| `id` | yes | refused | immutable |
| `email` (login) | yes | refused | read-only in v1 |
| `fullName` | yes | refused | read-only after registration |
| `contactEmail` | yes | **editable**: email format, ≤ 254 characters, required when sent | where email notifications go |
| `phone` | yes | **editable**: ≤ 32 characters (digits, spaces, `+ - ( ) .`), may be blank | optional |
| `role`, `status` | not shown | refused | server-managed (A-07) |

**What PATCH refuses:** an identity field, an unknown field or an empty body gives 400 `VALIDATION_ERROR` (A-14 §2.3,
"rejected explicitly") and nothing is stored. Only the given contact fields are updated, under a row lock.

## Tests

| Test | Result |
|---|---|
| `apps/core-backend/accounts/tests/test_fr022_profile.py`, `@pytest.mark.req("FR-022")` | **15 passed**. View own profile; update contact email and phone, then clear phone; 5 invalid inputs (bad or empty email, bad or long phone, empty body) give 400 and nothing changes; 6 protected or unknown fields (`email`, `fullName`, `id`, `role`, `status`, an unknown key) give 400, with name, contact email, status and role unchanged; a passenger cannot read or change another's profile; visitor 401, staff 403. |
| Accounts and common suites, including the NFR-050 endpoint inventory and the FR-024 visitor test | **172 passed**. The inventory classifies `me/profile` as passenger-protected through `IsPassenger`, with no list change. |
| `apps/web/tests/unit/profile.unit.ts` | **2 new, 21/21 passed**: the form checks match the API rules; only changed, trimmed contact fields are sent, never identity |
| Web | `npm run lint`, `npm run build` (with typecheck) pass. The typed client was regenerated with the profile route; `email` and `fullName` are read-only in the type. |

**Web:** under Account, after sign-in, "Your profile" shows the login email and full name as text. A form edits the
email for notifications and the phone, with checked, success and error messages from `en.json`.

## Limitations

- **Nothing propagates the change, because nothing holds a copy:**
  - notification-service keeps no copy of the contact email;
  - its email channel is still a logging stub (`default_email_dispatcher`) that reads no address.

  When real email delivery is built, it must read `contactEmail` from core at send time (A-14: "an explicit core
  contract"), since no event carries it.
- **Not audited:** contact changes leave no audit record. Core's `audit` helper is the NFR-057 staff trail, and it drops
  `email`/`phone` keys from its diffs by design.
- **No contact-email verification step:** whatever valid address the passenger enters is saved.
- **No browser test:** this ticket ran no Playwright or stack run (speed rules). The screen is covered by lint, build
  and unit tests only.
