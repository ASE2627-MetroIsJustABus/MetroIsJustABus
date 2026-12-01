# disruption-sim (`FR-096`, `ADR A-02`)

Non-production disruption simulator that creates, updates, extends, and closes disruptions exclusively through `core-backend`'s staff HTTP endpoints (`/api/core/v1/auth/login` and `/api/core/v1/staff/disruptions`).

## Boundary Rules (ADR A-02)

- Never writes directly to `core-backend`'s database or publishes raw messages to RabbitMQ.
- Never bypasses `JWTAuthentication` or `IsStaff` (`401`/`403` apply normally).
- Labels every generated disruption and audit entry with `source = "SIMULATOR"`.
- Intended strictly for test, demo, and dev environments (`NFR-095`).

## Usage

```bash
export CORE_BACKEND_URL="http://localhost:8000"
export DISRUPTION_SIM_STAFF_EMAIL="disruption-sim@metro.local"
export DISRUPTION_SIM_STAFF_PASSWORD_FILE="/run/secrets/disruption_sim_staff_password"

uv run --project simulators/disruption-sim disruption-sim run-scenario
```

Single actions (`create`, `update`, `extend`, `close`) are also available:

```bash
uv run --project simulators/disruption-sim disruption-sim create --type DELAY --title "Demo delay" --delay-minutes 10 --effective-to "2026-12-01T18:00:00Z"
```

## Current Scope and Limitation (`NFR-087`)

- Passenger disruption consultation (`GET /api/core/v1/disruptions`) is exercised directly by `run-scenario`.
- Asynchronous notification emission from `core-backend` outbox events to `notification-service` depends on `MET-73` (`FR-093`), which is currently blocked in the backlog; once `MET-73` lands, simulator-created disruptions trigger real `notification-service` deliveries automatically via the same `core-backend` pipeline.
