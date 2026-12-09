# Validation Latency Benchmark (NFR-041)

- **Requirement:** NFR-041 ("A ticket validation shall return its result in under 1 s for the 95th percentile, since it happens while a passenger boards.")
- **Priority:** S — Should (Source: Validation `(A)`)
- **Linear Issue:** [MET-109](https://linear.app/metroisjustabus-ase/issue/MET-109)
- **Components:** `apps/ticketing-service`, `simulators/validator-sim`
- **Related Requirements & Decisions:** `FR-040`–`FR-046`, `NFR-030`, `NFR-087`, `A-05`, `A-10` (`MET-163`, PR #94, `In Review`), `A-13`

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

## 2. Workload Profile & Provisional Target

- **Load mix (aligned with `A-10` / `MET-163` proposal):**
  - `80%` accepted validations (`ISSUED` 10-journey tickets)
  - `10%` rejected unknown-ticket validations (`UNKNOWN_TICKET`)
  - `10%` rejected exhausted-ticket validations (`NO_JOURNEYS_LEFT`)
- **Provisional Target:** `p95 < 1.0 s` (`1000.0 ms`).
- **Target & Assumption Status:** **Provisional.** Per `MET-109` and `MET-163` (`A-10`, PR #94 `In Review`), numerical targets and load assumptions are team proposals and have not been approved by teaching staff. Meeting `p95 < 1.0 s` does not imply every individual request is under `1.0 s`.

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

- **Observed results status:** **Pending CI / `uv` environment execution.**
  - On the local Windows authoring host (`2026-12-09`), `uv`, `pytest`, `ruff`, and PostgreSQL 17 are not installed, so `measure_validation_latency` and the `pytest` suites could not be executed locally.
  - Observed `p95`, `p50`, `p99`, `max`, throughput, and correctness counts must be recorded here from a clean `uv` / CI run before moving `MET-109` to `Done` and confirming or revising the provisional `1.0 s` p95 target.
- **Unresolved limitations:**
  - `MET-163` (`A-10`, PR #94) is currently `In Review`; sustained multi-actor offered-load (`10 rps` nominal / `30 rps` peak) against a live Docker Compose / PostgreSQL 17 deployment remains to be executed after `MET-163` merges.
