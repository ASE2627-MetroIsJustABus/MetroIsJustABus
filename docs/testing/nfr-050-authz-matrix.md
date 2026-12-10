# NFR-050 — Authentication and role authorization (MET-113)

Linear: [MET-113](https://linear.app/metroisjustabus-ase/issue/MET-113). NFR-050: users are authenticated, and every
protected operation is authorized by role on the server (FR-100 to FR-102). Detailed core rules:
[apps/core-backend/docs/role-matrix.md](../../apps/core-backend/docs/role-matrix.md). End-to-end evidence:
[e2e-07](e2e-07-staff-auth-and-passenger-isolation.md). Branch `MET-113-authz-matrix`, rebased onto `origin/main` `03f3849`,
2026-12-08.

Every service sets `DEFAULT_PERMISSION_CLASSES = DenyAll`, so a view without a declaration denies everyone.

## Matrix

Visitor = no token. 401 `NOT_AUTHENTICATED`, 403 `PERMISSION_DENIED`, 404 for another passenger's resource (its
existence is not confirmed).

| Service | Endpoint (method) | Visitor | Passenger | Staff | Proved by |
|---|---|---|---|---|---|
| core | public consultation: `lines`, `stops`, schedules, departures, `disruptions` (GET) | 200 | 200 | 200 | `common/tests/test_role_enforcement.py::test_visitor_access_matrix`, inventory `PUBLIC` |
| core | `auth/register`, `auth/login` (POST), `auth/jwks` (GET) | allowed | allowed | allowed | `accounts/tests/test_registration_api.py`, `test_session_api.py` |
| core | `auth/session` (GET), `auth/logout` (POST) | 401 | 200 / 204 | 200 / 204 | `test_role_enforcement.py::test_passenger_access_matrix`, `::test_staff_access_matrix` |
| core | `me/account` (DELETE, own account only, password-confirmed; FR-023) | 401 | 204 (own account; wrong password 401) | 403 | `accounts/tests/test_fr023_account_deletion.py::test_staff_and_visitors_cannot_use_the_route`, `::test_a_passenger_only_ever_deletes_their_own_account` |
| core | every `staff/*` route (lines, stops, holidays, schedules, variants, trips, disruptions) | 401 | 403 | allowed | `common/tests/test_staff_boundary.py` (walks every staff route), `test_e2e_auth_isolation.py::test_e2e_07_visitor_passenger_staff_core_operations` |
| core | forged, mismatched or revoked role claims | 401 | 401 | 401 | `test_role_enforcement.py::test_unrecognized_or_mismatched_role_claim_is_rejected`, `::test_revoking_role_assignment_blocks_active_session_and_login` |
| ticketing | `ticket-types` (GET) | 200 | 200 | 200 | inventory `PUBLIC` |
| ticketing | `purchases`, `purchases/{id}`, `tickets`, `tickets/{id}` | 401 | own only; another passenger's → 404 | 403 | `tickets/tests/test_e2e_auth_isolation.py::test_e2e_07_ticketing_roles_and_two_passenger_isolation`, `purchases/tests/test_purchase_isolation.py::test_two_passengers_cross_account_purchase_isolation_and_spoofed_owner` |
| ticketing | `staff/ticket-types` (GET/POST/PATCH/POST retire) | 401 | 403 | allowed | `ticket_types/tests/test_staff_ticket_types.py`, `common/tests/test_permissions.py::test_all_staff_ticketing_routes_declare_is_staff_permission` |
| ticketing | `validations` (POST) | 401 | 401 (device token only) | 401 (device token only) | `common/tests/test_permissions.py::test_is_validator_device_allows_only_validator_role`, `tickets/tests/test_validation_api.py` |
| notification | `subscriptions`, `preferences`, `inbox` (all methods) | 401 | own only; another passenger's → 404 | 403 | `common/tests/test_passenger_isolation.py` (walks every private route; `test_two_passengers_cross_account_subscription_isolation`, `..._preference_isolation`, `..._notification_inbox_isolation`), `test_e2e_auth_isolation.py::test_e2e_07_notification_roles_and_two_passenger_isolation` |
| occupancy | every `staff/*` route (trips, capacity, vehicle types, usage analytics) | 401 | 403 | allowed | `occupancy/tests/test_capacity_and_estimates.py` (staff/trips), `test_capacity_configuration.py` (capacity writes), `test_staff_analytics.py` |
| payment-sim | `payments` (POST/GET) | 401 | 401 (service token only) | 401 (service token only) | `payments/tests/test_payment_api.py::test_payment_requires_service_token`, `payments/tests/test_service_auth.py` (MET-116) |
| all services | `health/live`, `health/ready`, `metrics`, `*/schema` | allowed | allowed | allowed | inventory `PUBLIC` |

## Endpoint inventory test

`test_nfr050_endpoint_inventory.py` in each service, `@pytest.mark.req("NFR-050")`:
- core-backend, ticketing-service, notification-service, occupancy-service: `common/tests/`;
- payment-sim: `payments/tests/`.

It walks the URL resolver and lists every DRF view and HTTP method, plus every plain Django view. Each endpoint
needs either a role permission class or an entry in the test's `PUBLIC` allowlist with a reason:
- role classes: `DenyAll`, `IsAuthenticatedRole`, `IsPassenger`, `IsStaff`, `IsValidatorDevice`, and payment-sim's
  service-token `IsAuthenticated`;
- `PUBLIC` holds consultation reads, register/login/JWKS, health, metrics and schema.

Each service's `test_nfr050_endpoint_inventory.py` also directly verifies role boundaries and representative protected
endpoints (`FR-100`, `FR-101`, `NFR-050`), and `ticketing-service` and `notification-service` verify two-passenger
cross-account isolation (`FR-102`):

| Test | Checks |
|---|---|
| `test_every_endpoint_is_protected_by_role_or_explicitly_public` | No endpoint without a decision |
| `test_public_allowlist_has_no_stale_entries` | Every `PUBLIC` entry still exists |
| `test_visitor_gets_401_on_every_protected_endpoint` | Every protected route and method, called without credentials, answers 401 |
| Role boundary walk per service (`FR-100`, `FR-101`) | Passenger gets 403 on every `IsStaff`/`DenyAll` route; staff gets 403 on every `IsPassenger`/`DenyAll` route; human tokens get 401 on `IsValidatorDevice` and `payment-sim` service endpoints |
| Representative allowed & cross-account checks (`FR-100`..`FR-102`) | Visitor/passenger/staff allowed operations per service, plus cross-account 404/empty isolation in `ticketing-service` and `notification-service` |

**Prior branch run (`3fbee68`, before rebase and role/cross-account expansion):** 3 inventory tests passed in each of
the 5 services (15 total), public sets matched the role matrix, and a planted view with `permission_classes = []` at
`/api/notifications/v1/planted` failed `test_every_endpoint_is_protected_by_role_or_explicitly_public` with
`GET /api/notifications/v1/planted (permissions: none)`.

No endpoint was missing a decision, so no production code changed. The expanded role-boundary and cross-account tests
run in CI on the rebased commit.

## Limitations

- `metrics` is public on each service port. It is not proxied by nginx, but on the dev VM the API ports are
  published directly; restricting it is an open infrastructure decision (MET-126).
- Service-to-service and device authentication (payment-sim service token, validator device token, RabbitMQ
  credentials) is MET-116, now merged. Here it is verified that those endpoints reject anonymous callers and human
  passenger/staff tokens.
- Hidden UI actions in `apps/web` are not counted; all enforcement is server-side.
