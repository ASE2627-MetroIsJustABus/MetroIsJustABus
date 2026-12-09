# Validation Latency Benchmark (NFR-041)

- **Requirement:** NFR-041 ("A ticket validation shall return its result in under 1 s for the 95th percentile, since it happens while a passenger boards.")
- **Priority:** S — Should (Source: Validation `(A)`)
- **Linear Issue:** [MET-109](https://linear.app/metroisjustabus-ase/issue/MET-109)
- **Components:** `apps/ticketing-service`, `simulators/validator-sim`
- **Related Requirements & Decisions:** `FR-040`–`FR-046`, `NFR-030`, `NFR-087`, `A-05`, `A-10` (`MET-163`, PR #94, merged on `main`), `A-13`

---

## 1. Measurement Boundaries

Per `MET-109` acceptance criteria, two explicit measurement boundaries are supported and reported separately:

1. **Ticketing Service API Response Time (`api_response_time`)**
   - **Measured interval:** Monotonic `time.perf_counter()` duration around `POST /api/ticketing/v1/validations` from request dispatch in `apps/ticketing-service/tickets/benchmarks.py` until the HTTP response is returned.
   - **Correctness checks under load:** Verifies HTTP `200`, `result`, `reason`, `ticketId`, `validatorId`, `stopId`, `ValidationAttempt` row counts, and `Ticket.remaining_journeys` state transitions in the same run.

2. **Simulator-to-Service Round Trip (`simulator_to_service_round_trip`)**
   - **Measured interval:** Monotonic `time.perf_counter()` duration around `ValidatorSimClient.validate_ticket(...)` in `simulators/validator-sim/validator_sim/benchmark.py`, covering payload serialization, HTTP transport, and response parsing.
   - **Correctness checks under load:** Verifies `result`, `reason`, and `ticketId` for every request in the workload.

---

## 2. Workload Profile & Team-Confirmed Target

- **Load mix (aligned with `A-10` / `MET-163` proposal):**
  - `80%` accepted validations (`ISSUED` 10-journey tickets)
  - `10%` rejected unknown-ticket validations (`UNKNOWN_TICKET`)
  - `10%` rejected exhausted-ticket validations (`NO_JOURNEYS_LEFT`)
- **Team-Confirmed Target:** `p95 < 1.0 s` (`1000.0 ms`) for `NFR-041`.
- **Target & Assumption Status:** **Confirmed by the team (2026-12-09, `MET-109` / PR #107).** During `MET-109` review, the team confirmed `1.0 s` (`1000.0 ms`) as the `p95` validation latency target based on the observed baseline (`p95 = 8.475 ms` on clean `postgres:17` `api_response_time`). Note that `A-10` (`MET-163`) approved the dataset and offered-load profile without fixing numerical targets, and teaching staff did not specify a number in the course brief. Meeting `p95 < 1.0 s` does not imply every individual request is under `1.0 s`.

---

## 3. Reproducible Benchmark Commands

### Ticketing Service API Benchmark & Tests
```bash
cd apps/ticketing-service
uv run --locked --group contracts --with pytest --with pytest-django pytest --no-migrations -m "not system" tickets/tests/test_validation_latency.py
uv run python manage.py measure_validation_latency --requests 100 --target 1.0
```

### Validator Simulator Round-Trip Benchmark Tests
```bash
cd simulators/validator-sim
uv run --group dev pytest -m "not integration and not system" tests/test_validation_benchmark.py
```

---

## 4. Observed Results & Unresolved Limitations

- **Target Decision Recorded (`2026-12-09`):** Team confirmed `p95 < 1.0 s` (`1000.0 ms`) as the `NFR-041` validation latency target (PR #107 / `MET-109`).
- **Observed `api_response_time` Results (clean `uv` + throw-away `postgres:17` container, Python 3.13.18, seed `163`):**
  - Command: `uv run --locked --group contracts python manage.py measure_validation_latency --requests 100 --target 1.0 --json`
  - **Requests & correctness:** `100` total (`80` `ACCEPTED`, `10` `UNKNOWN_TICKET`, `10` `NO_JOURNEYS_LEFT`, `0` unexpected errors; `correctnessPassed: true`, including `ValidationAttempt` count and `Ticket.remaining_journeys` checks).
  - **Observed latency & throughput:** `p50 = 7.269 ms`, `p95 = 8.475 ms`, `p99 = 10.097 ms`, `max = 14.572 ms`, `mean = 7.302 ms`, elapsed `0.735125 s`, throughput `136.03 req/s` (`meetsP95Target: true` against `< 1000.0 ms`).
  - **Ticketing latency test suite:** `uv run --locked --group contracts --with pytest --with pytest-django pytest --no-migrations -m "not system" tickets/tests/test_validation_latency.py -v` — `5 passed` in `0.66s`.
- **Observed `simulator_to_service_round_trip` Results (clean `uv`, Python 3.13.18):**
  - Command: `uv run --group dev pytest -m "not integration and not system" tests/test_validation_benchmark.py -v`
  - **Result:** `3 passed` in `0.06s` using an in-memory `httpx.MockTransport` stub (verifies `ValidatorSimClient.validate_ticket` serialization, transport parsing, percentile summary, and `80/10/10` correctness without live network or database latency).
- **Unresolved limitations:**
  - `api_response_time` was measured sequentially via Django DRF `APIClient` against a local throw-away `postgres:17` container rather than across an HTTP ingress/gunicorn worker pool; `simulator_to_service_round_trip` unit tests used `httpx.MockTransport` rather than a live `ticketing-api` container.
  - Sustained multi-actor offered-load (`A-10` nominal/peak concurrency) against the full Docker Compose / dev-VM deployment (`postgres:17` + `rabbitmq:4` + `ticketing-api`) remains unexecuted.
