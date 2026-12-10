# MET-96 / NFR-020 — Isolate component failures

**Source:** Requirements Specification v0.2, section 3.3 (NFR-020, Must, Resilience); principle 5;
project brief "partial failures" and "Testing and Verification".

> A temporary failure of one component shall not make the whole system unavailable. In particular, if
> notifications are down, passengers shall still consult lines, stops and schedules and use unrelated functions.

## Acceptance criteria (from MET-96)

| ID | Criterion | Verified by |
|---|---|---|
| ISO-01 | A notification-component outage does not prevent public consultation of lines, stops and schedules. | Deployed run (`run_component_isolation.py`), step `outage` |
| ISO-02 | Failure tests identify the affected functions and show that unrelated functions keep working. | Deployed run, `function_matrix`; static guard `tests/architecture/test_nfr020_failure_isolation.py` |
| ISO-03 | In a deployed scenario the notification application boundary (API and consumer) is disabled; passengers can still consult lines, stops and schedules and perform a chosen unrelated function (register, sign in, buy a ticket). | Deployed run, steps `outage` and `recovery` |

## Scope

- In: notification-service outage (both `notification-api` and `notification-consumer` stopped) on the disposable
  MET-83 Docker Compose stack, reached through the passenger ingress (`web` nginx), plus recovery after restart.
- In: a static guard that non-notification runtime code and deployment configuration hold no dependency on the
  notification service, and that the web ingress resolves the notification upstream at request time.
- Out: occupancy-service outage (MET-99 / NFR-023 covers supporting-service fallback in general; occupancy is
  not in the MET-83 stack), broker or database outages (NFR-012, NFR-021), host loss (documented recovery
  procedure), the UI stale-data banner (NFR-024), and any latency target (NFR targets are open, principle 11).

## Assumptions

No open assumption (A-xx) is needed. A-06 (channels) is approved; only the in-app inbox is observed.
