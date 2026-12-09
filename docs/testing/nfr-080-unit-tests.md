# NFR-080: automated unit tests per component

NFR-080 says: "Automated unit tests shall exist for each component." This page records, for each component,
the CI job that runs its tests, the documented command, the test count, two or three core rules mapped to existing
tests, and one check where a rule was broken on purpose to see a test fail (MET-129, 2026-12-08).

CI run: [GitHub Actions runs of branch MET-129-unit-tests](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/actions?query=branch%3AMET-129-unit-tests) (repository-triggered on push and on the pull request; the PR "Checks" tab shows the run for the merged head).

## How to run

Each command runs inside the component folder. It is the same command as the component's CI job in
`.github/workflows/ci.yml`. Components marked "env" need the throw-away secret files and environment variables
that their CI job creates; ticketing-service and occupancy-service also need PostgreSQL.

"Unit" means the tests left after `-m "not integration and not system"` (no database server, no broker).
ticketing-service, payment-sim and occupancy-service run `-m "not system"` in CI, so their CI jobs also run the
tests marked `integration`.

## Inventory

Counts were taken on 2026-12-08 with `--collect-only` (pytest) or from the test run (web).

| Component | CI job | Command | Unit tests | Tests in CI job | Gap found / change |
|---|---|---|---|---|---|
| core-backend | `test-core` | `uv run --group dev pytest -m "not integration and not system"` | 244 | 244 | none |
| ticketing-service | `test-ticketing` | env: `uv run --locked --group contracts --with pytest --with pytest-django pytest --no-migrations -m "not system"` | 144 | 287 | none |
| notification-service | `test-notification` | `uv run --group dev pytest -m "not integration and not system"` | 166 | 166 | none |
| occupancy-service | `test-occupancy` | env: `uv run --locked --group dev pytest --no-migrations -m "not system"` | 26 | 30 | none |
| payment-sim | `test-payment-sim` | env: `uv run --locked --with pytest --with pytest-django pytest --no-migrations -m "not system"` | 10 | 39 | none |
| disruption-sim | `test-disruption-sim` | `uv run --group dev pytest -m "not integration and not system"` | 3 | 3 | none |
| validator-sim | `test-validator-sim` (new) | `uv run --group dev pytest -m "not integration and not system"` | 5 | 5 | Tests existed, but no CI job ran them, and one test failed whenever the suite ran in order (see below). Added a job in the disruption-sim style and fixed the test isolation. |
| packages/metro_common | `test-metro-common` | `uv run --with pytest pytest -m "not integration and not system"` | 11 (new) | 11 | No tests; the job passed on "no tests collected" (`\|\| [ $? -eq 5 ]`). Added `tests/test_metro_common.py` and removed the tolerance. |
| apps/web | `test-web` (new) | `npm ci`, then `npm run lint` and `npm run test:unit` | 4 | 4 | Unit tests existed, but no CI job ran lint or unit tests. Added a job on Node 24, the version in `apps/web/Dockerfile`. |

The new jobs are not in `build-images.needs` and are not required checks.

## Rules mapped to tests

| Component | Rule | Test (file::test) |
|---|---|---|
| core-backend | Staff endpoints refuse visitors and passengers (FR-100, NFR-050) | `common/tests/test_staff_boundary.py::test_all_staff_endpoints_deny_visitors_and_passengers_at_api_boundary` |
| core-backend | A forged or unknown role claim is rejected | `common/tests/test_role_enforcement.py::test_unrecognized_or_mismatched_role_claim_is_rejected` |
| core-backend | Staff writes reject the passenger role (NFR-055) | `common/tests/test_nfr055_input_validation.py::test_staff_writes_reject_the_passenger_role` |
| ticketing-service | An approved purchase issues one ticket and stores its event | `purchases/tests/test_purchase_api.py::test_approved_purchase_issues_ticket_and_stores_event` |
| ticketing-service | A declined payment issues no ticket and is replayed | `purchases/tests/test_purchase_api.py::test_payment_decline_is_replayed_without_issuing_a_ticket` |
| ticketing-service | Reconciler backoff doubles from the base and never exceeds the cap (NFR-015) | `purchases/tests/test_reconciler.py::test_backoff_doubles_from_the_base_applies_jitter_and_never_exceeds_the_cap` |
| notification-service | A redelivered event does not send a duplicate notification | `notifications/tests/test_deduplication.py::test_redelivery_does_not_send_duplicate_notifications` |
| notification-service | Staff cannot read passenger preferences | `preferences/tests/test_api.py::test_staff_cannot_access_preferences` |
| notification-service | A passenger cannot see another passenger's inbox | `common/tests/test_passenger_isolation.py::test_two_passengers_cross_account_notification_inbox_isolation` |
| occupancy-service | Available capacity is derived from total capacity and is never negative (A-03) | `occupancy/tests/test_capacity_and_estimates.py::test_compute_estimated_available_capacity_distinguishes_total_and_available` |
| occupancy-service | At a single-line stop, the whole boarding goes to the next departure | `occupancy/tests/test_boarding_attribution.py::test_single_line_stop_attributes_full_boarding_to_next_departure` |
| occupancy-service | Duplicate events do not change the aggregates | `occupancy/tests/test_idempotency.py::test_duplicate_and_distinct_events_preserve_shared_stop_split_shares_and_aggregates` |
| payment-sim | The same key replays one charge; a different payload conflicts | `payments/tests/test_payment_api.py::test_same_key_replays_one_charge_and_different_payload_conflicts` |
| payment-sim | A declined payment has no charge | `payments/tests/test_payment_api.py::test_declined_payment_has_no_charge` |
| payment-sim | Payments require the service token | `payments/tests/test_payment_api.py::test_payment_requires_service_token` |
| disruption-sim | The lifecycle scenario drives the staff API and checks passenger visibility | `tests/test_disruption_sim.py::test_lifecycle_scenario_drives_staff_api_and_checks_passenger_visibility` |
| disruption-sim | Unauthenticated and non-staff responses raise errors | `tests/test_disruption_sim.py::test_simulator_raises_on_unauthenticated_and_non_staff_responses` |
| validator-sim | The validation payload has no line or trip identifier (A-13) | `tests/test_validator_sim.py::test_entrance_validation_scenario_omits_line_and_trip_ids` |
| validator-sim | A 401 response raises an authentication error | `tests/test_validator_sim.py::test_client_raises_authentication_error_on_401` |
| metro_common | The core event id is deterministic per event key (NFR-013) | `tests/test_metro_common.py::test_core_event_id_is_deterministic_per_event_key` |
| metro_common | `TicketValidated` has no ticket or passenger identifier (NFR-056) | `tests/test_metro_common.py::test_ticket_validated_carries_no_ticket_or_passenger_identifier` |
| metro_common | Broker credentials refuse `guest` or empty values and do not echo them (NFR-053) | `tests/test_metro_common.py::test_broker_credentials_reject_guest_or_missing_without_echoing_them` |
| apps/web | The browser timeout is 15 s, above nginx's 10 s proxy timeout (NFR-012) | `tests/unit/fetch-timeout.unit.ts` "the default timeout is 15 s, above nginx's 10 s proxy read timeout" |
| apps/web | A request with no answer is aborted with a TimeoutError | `tests/unit/fetch-timeout.unit.ts` "a request that gets no answer is aborted with a TimeoutError after the timeout" |

## Broken-rule check

For each component, one rule was broken on purpose in the service code. The tests were run, the failing tests
were recorded, and the file was restored from a copy. Afterwards `git diff` shows no change to service code.

The command was the component's command above, with two exceptions:
- occupancy-service ran with `-m "not integration and not system"`, so no RabbitMQ was needed.
- The Python services that need PostgreSQL used a throw-away `postgres:17` container.

| Component | Change made (then reverted) | Result | Failing tests |
|---|---|---|---|
| metro_common | `metro_common/broker_auth.py`: removed the `user == "guest"` check | 1 failed, 10 passed | `test_broker_credentials_reject_guest_or_missing_without_echoing_them[guest-pw-nfr080]` |
| core-backend | `common/permissions.py`: `IsStaff` accepts any human role | 15 failed, 229 passed | among them `test_staff_boundary.py::test_all_staff_endpoints_deny_visitors_and_passengers_at_api_boundary`, `test_role_enforcement.py::test_passenger_access_matrix`, `test_permissions.py::test_is_staff_allows_only_staff_role` |
| ticketing-service | `purchases/services.py`: backoff returns `delay + jitter·delay/2`, which can exceed the cap | 2 failed, 283 passed, 2 skipped | `test_reconciler.py::test_backoff_doubles_from_the_base_applies_jitter_and_never_exceeds_the_cap`, `test_reconciler.py::test_still_uncertain_stays_pending_with_capped_backoff_and_is_never_failed` |
| notification-service | `notifications/services.py`: the already-DELIVERED skip is disabled | 3 failed, 163 passed | `test_deduplication.py::test_redelivery_does_not_send_duplicate_notifications`, `::test_redelivery_after_simulated_channel_response_failure`, `::test_redelivery_after_hard_exception_with_raise_on_failure` |
| occupancy-service | `occupancy/services.py`: removed `max(0, …)` from available capacity | 2 failed, 24 passed | `test_capacity_and_estimates.py::test_compute_estimated_available_capacity_distinguishes_total_and_available`, `test_estimate_presentation.py::test_occupancy_response_presents_estimates_attribution_uncertainty_and_never_claims_over_capacity` |
| payment-sim | `payments/services.py`: a declined payment gets `charge_count=1` | 3 failed, 36 passed | `test_payment_api.py::test_declined_payment_has_no_charge` (both cases), `test_nfr055_input_validation.py::test_sql_text_in_the_token_is_an_ordinary_decline` |
| disruption-sim | `disruption_sim/client.py`: timestamps sent without the UTC `Z` | 1 failed, 2 passed | `test_disruption_sim.py::test_lifecycle_scenario_drives_staff_api_and_checks_passenger_visibility` |
| validator-sim | `validator_sim/client.py`: the payload gains `lineId` | 1 failed, 4 passed | `test_validator_sim.py::test_entrance_validation_scenario_omits_line_and_trip_ids` |
| apps/web | `src/api/timeout.ts`: `REQUEST_TIMEOUT_MS` set to 5 000 | 1 failed, 3 passed | "the default timeout is 15 s, above nginx's 10 s proxy read timeout" |

A first web attempt removed the timeout signal completely. The test that waits for the timeout then hung,
because `node --test` has no default per-test timeout, and that run was stopped by hand. The table above records
the second attempt.

## validator-sim order-dependent failure

On origin/main, `test_client_forwards_optional_idempotency_key_header` failed whenever the whole suite ran with
`ValueError: I/O operation on closed file`. Run alone, it passed. The cause:
- `test_cli_validate_outputs_json_with_derived_stop` calls `cli.main`.
- `cli.main` calls `structlog.configure` with the `sys.stderr` that pytest captured for that test.
- The next test that logs writes to that stream after pytest has closed it.

No CI job ran this suite, so nobody saw the failure. The fix is a new file, `simulators/validator-sim/tests/conftest.py`,
with an autouse fixture that calls `structlog.reset_defaults()` after each test. No assertion and no service code
changed. The first broken-rule run, before this fix, also listed this test as failing. The table above records the run
after the fix.

## Local gate script

`scripts/ci-check.sh` is not in this branch. It exists only on `origin/ci-local-check`. No gate coverage was added
for validator-sim or web there. The gate run for this change used that script from `origin/ci-local-check`.
