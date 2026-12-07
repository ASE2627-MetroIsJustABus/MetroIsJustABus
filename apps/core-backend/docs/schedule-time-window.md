# Schedule Date & Time-Window Filtering Rules (`FR-007` / `MET-11`)

This document records the date and time-window query semantics implemented in `apps/core-backend/schedules/` for:

- `GET /api/core/v1/lines/{lineId}/schedule`
- `GET /api/core/v1/stops/{stopId}/departures`

## Query Parameters & Validation

- `serviceDate` (optional, `YYYY-MM-DD`): Local service date in `OPERATING_TIMEZONE` (`Europe/Lisbon`). Defaults to the current local date when omitted.
- `fromTime` (optional, `HH:MM` or `HH:MM:SS`): Inclusive local start time on `serviceDate` in `OPERATING_TIMEZONE`.
- `toTime` (optional, `HH:MM` or `HH:MM:SS`): Inclusive local end time on `serviceDate` in `OPERATING_TIMEZONE`.
- Either `fromTime` or `toTime` may be omitted to create a one-sided bound (`>= fromTime` or `<= toTime`).
- When both are supplied, `fromTime <= toTime` is required (including equal bounds `fromTime == toTime` for an exact timestamp lookup). Passing `fromTime > toTime` or an invalid date/time format returns `400 Bad Request`.

## Window Bounds & Matching Semantics

1. **Closed inclusive interval `[fromTime, toTime]`:** Entries matching the exact `fromTime` or exact `toTime` bound are included; entries strictly earlier than `fromTime` or strictly later than `toTime` are excluded.
2. **Materialized `Europe/Lisbon` comparison (`NFR-033`):** `fromTime` and `toTime` are materialized on `serviceDate` in `OPERATING_TIMEZONE` and compared as UTC instants (`from_utc <= planned_utc <= to_utc`). This handles DST transitions consistently and prevents overnight stops occurring after local midnight (`departureDayOffset >= 1`) from falsely matching early-morning windows of the preceding `serviceDate`.
3. **Target planned timetable instant:**
   - **Line schedule (`trips`):** Compares each trip's planned `startTime` materialized on `serviceDate` (`offset = 0`), returning all `stopTimes` of matching trips.
   - **Stop departures (`departures`):** Compares each stop departure's planned `scheduledDepartureAt` materialized on `serviceDate` (`trip.start_time + departure_offset_minutes`).
   - Filtering uses the planned timetable slot rather than disruption-adjusted expected time so `CANCELLED` trips (whose `expected*` times are `null`) and `DELAYED` trips remain visible inside their queried schedule window.
4. **Empty results & public access (`FR-024`):** When a valid line/stop has no entries inside the requested window (or no matching published schedule/variant on `serviceDate`), the endpoint returns `200 OK` with `trips: []` or `departures: []`. Both endpoints allow unauthenticated public consultation (`AllowAny`).

## Verification

- `apps/core-backend/schedules/tests/test_schedule_time_window.py` (`@pytest.mark.req("FR-007")`) verifies date + window filtering on both endpoints, one-sided bounds, exact inclusive and `±1 second` boundary cases, empty results, `fromTime > toTime` / malformed `400` validation errors, `DELAYED` / `CANCELLED` / overnight / DST edge cases, and public unauthenticated access.
