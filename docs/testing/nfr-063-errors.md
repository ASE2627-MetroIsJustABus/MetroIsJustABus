# NFR-063 — Understandable errors (MET-124)

Linear: [MET-124](https://linear.app/metroisjustabus-ase/issue/MET-124). Design and tasks:
[.ai/sdd/specs/understandable-errors/tasks.md](../../.ai/sdd/specs/understandable-errors/tasks.md).
Branch `MET-124-understandable-errors`, base `origin/main` `c59dae5`, 2026-12-08.

## Error cases

Every response body is `{"error": {"code", "message", "correlationId"}}`, except the dependency rows, which keep their
documented shape. The tests assert that the body contains none of: `Traceback`, `File "`, `django.`, `psycopg`,
`sqlite`, `SELECT`, the exception class name, a planted secret, or `SECRET_KEY`.

| Case | Status | Code | Message shown | Where details are logged |
|---|---|---|---|---|
| Invalid request body | 400 | `VALIDATION_ERROR` | "The request is not valid." (submitted values not echoed) | — (client error) |
| Missing or invalid token | 401 | `NOT_AUTHENTICATED` | "Please sign in to continue." | — |
| Wrong role | 403 | `PERMISSION_DENIED` | "You are not allowed to do this." | — |
| Unknown path (`/api/...` or other), Django's router | 404 | `NOT_FOUND` | "The requested item was not found." (JSON, not HTML) | — |
| Unhandled exception in a DRF view | 500 | `INTERNAL_ERROR` | "Something went wrong. Please try again later." | `unexpected_failure` with `correlation_id` and the traceback |
| `DatabaseError` (with SQL in its text) in a DRF view | 500 | `INTERNAL_ERROR` | same | same |
| Unhandled exception outside DRF (plain Django view) | 500 | `INTERNAL_ERROR` | same (JSON, not HTML) | `unexpected_failure` with `correlation_id`, `path`, `method` and the traceback |
| Database unavailable (`/health/ready`) | 503 | — | `{"status": "unavailable", "dependency": "database"}` (no driver text) | — |
| ticketing → payment-sim timeout | 202 | — | `PENDING` + `Retry-After` (documented, pending OQ-01; no timeout or host text) | `payment_outcome_uncertain` |
| nginx cannot reach a backend | 502/503/504 | `DEPENDENCY_UNAVAILABLE` | "A required service is unavailable. Please try again later." | nginx error log (MET-91) |
| Web app, any failed request | — | — | its own texts only: `error`, `unauthorized`, `duplicateAccount`, `stale` | — |

## Tests (`@pytest.mark.req("NFR-063")`)

| Component | Module | Tests |
|---|---|---|
| core-backend | `common/tests/test_nfr063_errors.py` | 7 |
| ticketing-service | `purchases/tests/test_nfr063_errors.py` | 8 |
| notification-service | `common/tests/test_nfr063_errors.py` | 7 |
| occupancy-service | `common/tests/test_nfr063_errors.py` | 7 |
| web | `tests/unit/error-messages.unit.ts` (`npm run test:unit`) | 3 |

Python tests in each module:
- `test_unknown_api_path_is_a_json_404`;
- `test_exception_outside_drf_is_a_json_500_and_logged_with_correlation_id`;
- `test_failure_inside_a_drf_view_is_a_json_500_and_logged[unhandled-exception|database-error]`;
- `test_database_unavailable_is_reported_as_the_dependency_not_the_error`;
- `test_validation_error_is_plain_and_does_not_echo_the_input`;
- `test_missing_token_is_401_and_wrong_role_is_403`;
- ticketing only: `test_payment_timeout_keeps_its_documented_result`.

Mutation check: with the new `handler404`/`handler500` removed from core-backend's URLconf, the 404 and
outside-DRF tests fail (Django's HTML pages); restored afterwards.

## Limitations

- payment-sim keeps its contracted non-standard error shape (`{"error": {"code"}}`, DRF `{"detail"}`), accepted in MET-118.
- Validation errors carry no field names: the existing shape has a fixed message only. Adding per-field details
  would be an API change.
- An exception's own text (and the traceback) goes to the logs. `redact_secrets` blanks secret-named fields but cannot
  scrub free text, so code must not put secret values into exception messages.
- Django's `django.request` logger also writes 5xx tracebacks to stderr without `correlation_id`; the structured
  `unexpected_failure` line is the one with it.
- No live stack run (not required); covered by unit and integration tests.
