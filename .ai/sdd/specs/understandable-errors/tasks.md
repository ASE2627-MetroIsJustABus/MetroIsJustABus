# Understandable errors (NFR-063, MET-124) — design note and tasks

NFR-063: errors are reported in understandable language without exposing technical internals.

**Design.** Every user-facing error in core-backend, ticketing-service, notification-service and occupancy-service uses the one shape of
[conventions.md](../../steering/conventions.md) (API): `{"error": {"code", "message", "correlationId"}}`.
- **DRF views:** `common/errors.py:exception_handler` maps exceptions to fixed codes and plain messages. An unhandled
  exception becomes `INTERNAL_ERROR` and is logged with `logger.exception("unexpected_failure")`.
- **Outside DRF** (unknown path, an exception in a plain Django view or middleware): the Django handlers
  `handler400/403/404/500` in `config/urls.py` point to `common/errors.py`. They return the same JSON instead of
  Django's HTML pages. `server_error_view` logs the exception and traceback with the request's `correlation_id`
  (structlog contextvars from `CorrelationIdMiddleware`). The response never contains exception text.
- **Logging:** the `redact_secrets` processor still blanks password, token and secret keys. `DEBUG` defaults to false
  (`config/env.py`), so Django's debug pages are never served unless explicitly enabled.
- **Web app:** shows only its own texts (`src/api/errors.ts`: status → key, unknown messages → "error"). nginx answers
  its own 502/503/504 with `DEPENDENCY_UNAVAILABLE` JSON (MET-91).
- **payment-sim** keeps its accepted, contracted error shape (out of scope).

## Tasks
1. JSON `handler400/403/404/500` in the four Django services, logging unhandled exceptions with `correlation_id`. Done.
2. NFR-063 tests per service: validation, 401, 403, unknown path, unhandled exception and `DatabaseError` (inside and outside DRF), a mapped dependency failure. Done.
3. Web: `messageKey`/`errorKey` helper with a unit test; no raw bodies rendered. Done.
4. Evidence in `docs/testing/nfr-063-errors.md`. Done.
5. Open: align payment-sim's error shape (follow-up from MET-118).
