# FR-004 · Show Published Schedules, Trips, and Stop Times (MET-8)

## Implementation Summary

- **Public endpoint:** `GET /api/core/v1/lines/<uuid:line_id>/schedule?serviceDate=YYYY-MM-DD`
  (`LineScheduleView` in `apps/core-backend/schedules/api/views.py`)
- **Selector & SRP helpers:** `line_schedule_body`, `_serialize_trip_for_date`, and
  `_serialize_stop_time_for_date` in `apps/core-backend/schedules/selectors.py`.
- **Published-only filtering:** `resolve_schedule_and_variant` selects only `PUBLISHED`
  schedules covering `serviceDate` under ADR A-01 (`SPECIAL_DATE > HOLIDAY > WEEKLY`).
  `DRAFT` schedules and unpublished revisions are never returned by the public endpoint.

## Acceptance Criteria Verification

Automated tests in `apps/core-backend/schedules/tests/test_published_schedule_api.py`
(`@pytest.mark.req("FR-004")`) verify:

1. **Published trips and stop times:** Every displayed trip (`id`, `publicIdentifier`,
   `patternId`, `directionLabel`, `startTime`) and every stop time (`id`, `patternStopId`,
   `position`, `stopId`, `stopCode`, `stopName`, `arrivalOffsetMinutes`,
   `departureOffsetMinutes`, `arrivalTime`, `arrivalDayOffset`, `departureTime`,
   `departureDayOffset`, `scheduledArrivalAt`, `scheduledDepartureAt`) matches the
   persisted `ScheduledTrip` and `StopTime` fixture, including overnight day offsets.
2. **Unpublished schedule isolation:** Both an initial `DRAFT` schedule and a `DRAFT`
   revision created via `revise_schedule` alongside an active `PUBLISHED` revision are
   excluded from public responses.
3. **Changed service comparison:** Publishing a revised schedule with updated trip start
   times and stop offsets replaces the active published service and every displayed trip
   and stop time matches the newly persisted revision.
4. **Inactive / unknown line handling:** Requests for inactive or unknown lines return `404`.

## Unresolved Limitations

- `MET-8` carries both `Core Backend` and `Web Application` labels. This repository
  (`MetroIsJustABus`) contains backend services (`core-backend`, `ticketing-service`,
  `notification-service`) and does not include a web frontend application; UI rendering
  of the published timetable remains outside this repository's scope.
