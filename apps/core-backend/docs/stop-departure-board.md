# Stop Departure Board Ordering Rules (`FR-005` / `MET-9`)

This document records the departure-board selection, expected-time calculation, and ordering policy implemented in `apps/core-backend/schedules/` for `GET /api/core/v1/stops/{stopId}/departures`.

## Selection & Filtering

- Only `ACTIVE` stops return `200`; inactive or unknown stops return `404`.
- Departures are collected across all `ACTIVE` lines serving the requested stop whose active `PUBLISHED` schedule and winning `A-01` variant (`SPECIAL_DATE > HOLIDAY > WEEKLY`) apply to `serviceDate`.
- Trips on other stops (including trips on a serving line whose route pattern does not serve the requested stop) and `DRAFT`/`INACTIVE` schedules, variants, or trips are excluded.
- When no active departure matches (unused stop, draft-only schedule, or unmatched `serviceDate`), the endpoint returns `200` with `departures: []`.

## Expected Time & Disruption Presentation

Each departure includes planned timetable fields (`arrivalTime`, `departureTime`, `scheduledArrivalAt`, `scheduledDepartureAt`), disruption state (`operationalStatus`, `delayMinutes`), and expected arrival/departure fields (`expectedArrivalTime`, `expectedArrivalDayOffset`, `expectedDepartureTime`, `expectedDepartureDayOffset`, `expectedArrivalAt`, `expectedDepartureAt`):

1. **`ON_TIME` / `DIVERTED`:** Zero delay shift (`delayMinutes = null`); `expected*` equals the planned `scheduled*` values.
2. **`DELAYED` with `delayMinutes > 0`:** Both arrival and departure shift forward by `delayMinutes` relative to `serviceDate` in `OPERATING_TIMEZONE` (`Europe/Lisbon`), handling midnight day offsets and DST transitions.
3. **`DELAYED` with `delayMinutes = null`:** Expected times fall back to planned `scheduled*` times (`0` known shift) while preserving `operationalStatus = "DELAYED"`.
4. **`CANCELLED`:** `expectedArrivalAt`, `expectedDepartureAt`, `expectedArrivalTime`, `expectedDepartureTime`, `expectedArrivalDayOffset`, and `expectedDepartureDayOffset` are `null`.

## Ordering Policy

Departures are sorted ascending by:

1. **Effective chronological instant:** `expectedDepartureAt` for active/delayed/diverted trips, or `scheduledDepartureAt` as the chronological slot for `CANCELLED` trips (and `DELAYED` trips without `delayMinutes`).
2. **Active before cancelled:** `operationalStatus == "CANCELLED"` sorts after non-cancelled departures when both share the exact same effective timestamp.
3. **Deterministic tie-breakers:** `(lineCode, publicIdentifier, stopPosition)`.

## Verification

- `apps/core-backend/schedules/tests/test_stop_departure_board.py` (`@pytest.mark.req("FR-005")`) verifies expected-time ordering (including delayed and cancelled trips together), multi-line shared-stop aggregation, same-line pattern exclusion, empty-board handling, and `404` on inactive/missing stops.
