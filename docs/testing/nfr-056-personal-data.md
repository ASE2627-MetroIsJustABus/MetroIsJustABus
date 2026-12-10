# NFR-056: personal data, and account deletion (FR-023)

NFR-056 (Must): personal data is minimised and protected, and passengers can access, correct and delete it. FR-023
(Should): a passenger deletes their own account. The policy is [A-09](../../.ai/steering/decisions/A-09-history-retention.md);
nothing here adds a retention period or policy. Tasks: PP-T5 to PP-T11 in
[passenger-profile/tasks.md](../../.ai/sdd/specs/passenger-profile/tasks.md). Linear: MET-119, MET-22. Recorded
2026-12-10.

## Personal data per component

A-09 gives two windows: **12 months after closure** for closed operational history, and **30 days from creation**
for backups. "Pseudonymous" means a random UUID that identifies a passenger only together with core's `users` table.

| Component | Field | Purpose | Who can read it | Retention (A-09) | On account deletion |
|---|---|---|---|---|---|
| core | `users.email` (login), `users.password_hash` (Argon2id) | sign-in | the passenger, at login | while the account exists | email replaced by `deleted-<id>@account-deleted.invalid`; hash replaced by the hash of a random secret nobody knows; status `DISABLED` |
| core | `users.id` | the reference that other services' history holds | not shown to other passengers | kept: A-09 keeps "the references needed for required operational history" | kept |
| core | `account_profiles.full_name`, `contact_email`, `phone` | profile and notification contact (FR-022) | the passenger (`GET /me/profile`) | while the account exists | **row deleted** |
| core | `auth_sessions`, `role_assignments` (user id, times) | revocable sessions, roles | server only | history | every open session and the role revoked |
| core | `outbox_event` `PassengerAccountDeleted` (passengerId, deletedAt) | tells other services | server only | outbox | written by the deletion |
| core, ticketing | `audit_log.actor_id` | staff audit (UUID, no name) | staff audit routes | 12 months after closure | unchanged |
| ticketing | `tickets.passenger_id`, `purchases.passenger_id` | ownership of tickets and purchases | the owner (FR-102) | issued terms and closed history kept (A-09, FR-081) | **unchanged**: pseudonymous reference, no name or contact data stored, so no consumer is added |
| ticketing | `purchases.payment_method_token` | payment-sim reference (`sim_approve`-style token, no card data) | server only | purchase history | unchanged |
| ticketing | validations, `TicketValidated` v1 | validation history | staff | 12 months after closure | unchanged; the event carries no ticket or passenger id (D-08) |
| notification | `subscriptions`, `subscription_history` (passenger_id) | what to notify about | the passenger | ended subscriptions kept (A-09) | active subscriptions ended (`cancelled_at = deletedAt`), open periods closed, rows kept |
| notification | `notification_preferences`, `preference_history` (passenger_id) | channels and change types | the passenger | history kept | disabled (`enabled=false`, no types), open history closed |
| notification | `inbox_notifications`, `notification_records` (passenger_id) | inbox and delivery history | the passenger | kept (A-09) | **kept**; no further rows are written |
| notification | `deleted_passengers` (passenger_id, deleted_at, event_id) | suppress delivery; refuse unexpired tokens | server only | kept while replay is possible | written once |
| occupancy | — | aggregates only; consumes `TicketValidated` (no passenger id) | — | — | nothing to do |

Notification-service stores **no email address or phone**. Email delivery is sandboxed (A-06) and logs the passenger
id only.

## Access, correction and deletion

| Right | Route | Who | Tests |
|---|---|---|---|
| Access | `GET /api/core/v1/me/profile` | own account, passengers only | `accounts/tests/test_fr022_profile.py` (MET-21) |
| Correction | `PATCH /api/core/v1/me/profile` (contactEmail, phone; identity read-only per A-14) | same | same |
| Deletion | `DELETE /api/core/v1/me/account`, body `{"password"}` | same; staff 403, visitor 401 | `accounts/tests/test_fr023_account_deletion.py` |

**Deletion request and responses:**
- 204 on success;
- 400 `VALIDATION_ERROR` when the password is missing;
- 401 `INVALID_CREDENTIALS` when it is wrong, and nothing changes;
- 401 on a repeat call, because the session is revoked.

The route has no id, so it only ever acts on the caller's account.

**Event:** `PassengerAccountDeleted` v1, routing key `core.account.deleted`, producer `core-backend`, deterministic
`eventId` per account. Payload `{"passengerId", "deletedAt"}` only. Schema:
[passenger-account-deleted.v1.schema.json](../../contracts/events/passenger-account-deleted.v1.schema.json),
example in `contracts/examples/`; the contracts job checks the drift and validates the example and 7 rejection cases.

**Web:** Account → Profile → "Delete account" asks for the current password and a tick confirming it can't be undone.
It says what is removed (name, emails, phone, sessions, subscriptions) and what is kept (tickets, validations,
notification history, linked only to an anonymous account number). On success the passenger is signed out.

## Tests

| Test | Requirement | Result |
|---|---|---|
| `apps/core-backend/accounts/tests/test_fr023_account_deletion.py` | FR-023, NFR-056 | **8 passed**. Covers: access ends on every device, login fails, repeat call 401; profile row gone, user id kept, `DISABLED`, login email and password hash replaced, role revoked, email reusable by a new account; one event, routing key, version and producer, payload keys exactly `passengerId` and `deletedAt`, no name, email or phone in the body; missing password 400 and wrong password 401 with nothing changed; staff 403, visitor 401; another passenger untouched, no id route |
| `apps/notification-service/notifications/tests/test_nfr056_account_deleted.py` | NFR-056, FR-023 | **8 passed**. Covers: runtime validator equals the committed contract; subscriptions ended and preferences disabled with history closed and kept, earlier inbox and delivery records kept, others untouched; a duplicate event changes nothing; a delayed disruption from before the deletion reaches only the other subscriber; a later `TicketPurchased` is acknowledged but not delivered; a deletion for an unknown passenger is recorded; an invalid event is refused and not acknowledged; an unexpired token is refused with 401 after the event |
| `contracts/validate_events.py` | NFR-006 | 26 cases, 9 of them for the new event |
| Core accounts and common (incl. NFR-050 inventory) | | 181 passed |
| Notification-service unit suite | | 208 passed |
| metro_common | | 36 passed |
| Web `profile.unit.ts` | FR-023 | 2 new; web unit 26/26; lint and build pass |

## Limitations

- **Backups:** A-09 keeps backups up to 30 days from creation, and a backup taken before a deletion still holds the
  profile and contact data until it expires. The backup script does not enforce the 30-day window, and
  `restore-dev.sh` does not reconcile completed deletions
  ([backup-and-recovery.md](../operations/backup-and-recovery.md)). A restore of an older snapshot would bring
  deleted profiles back until reconciled by hand. The `PassengerAccountDeleted` outbox rows are the record to
  reconcile from.
- **No automated retention expiry:** nothing removes closed history after 12 months. A-09 leaves the lifecycle
  timestamps and the disposition of expired rows to follow-up tasks.
- **Other services' tokens:** core refuses the token at once. notification-service refuses it once the event has
  arrived. ticketing-service verifies tokens locally and still accepts an unexpired token until it expires (the
  configured JWT TTL). It holds no personal data, but in that window it could, for example, list the account's tickets.
- **Delivery timing:** the event goes through core's outbox relay and RabbitMQ. Until notification-service consumes
  it, a notification already in flight can still be delivered.
- **Not run end to end:** no Docker stack run (speed rules), so the relay to RabbitMQ and the consumer were exercised
  only in unit tests.
- **Re-registration:** the login email becomes free again; a new registration is a new account with a new id. A-09
  does not cover re-registration.
- **Not a legal certification:** this is the course project's engineering evidence for NFR-056, not a GDPR
  compliance assessment.
