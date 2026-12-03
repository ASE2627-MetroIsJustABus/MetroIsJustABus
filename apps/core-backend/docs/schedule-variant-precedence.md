# Schedule Variant Precedence Rules (`FR-006` / `A-01`)

This document records the binding schedule-variant selection and precedence rules implemented in `apps/core-backend/schedules/` per ADR **A-01** (`MET-154`) and requirement **FR-006** (`MET-10`).

## Precedence Order

When resolving the timetable for an active `Line` on a requested `service_date` (defaulting to today in `OPERATING_TIMEZONE = "Europe/Lisbon"` when omitted):

1. **Active published schedule selection:** Select the active `PUBLISHED` `Schedule` for the line whose inclusive `[valid_from, valid_to]` window covers `service_date`. If none exists (or the line is inactive), return `schedule=None, variant=None`.
2. **Variant tier precedence (highest to lowest):**
   1. **`SPECIAL_DATE`** — Staff-defined single-day or bounded-date range (`start_date <= service_date <= end_date`).
   2. **`HOLIDAY`** — Matches either an explicit ISO date in `variant.holiday_dates` or (when `holiday_dates` is empty) an `ACTIVE` `Holiday` calendar entry for `service_date`.
   3. **`WEEKLY`** — Matches `service_date.isoweekday()` (`1=Monday .. 7=Sunday`) in `variant.weekdays`.
3. **Precedence on simultaneous match:** When `service_date` matches both a `WEEKLY` variant and a special operating condition (`HOLIDAY` or `SPECIAL_DATE`), the higher-priority tier wins strictly:
   - `SPECIAL_DATE > HOLIDAY > WEEKLY`
4. **Inactive variants excluded:** Only `ACTIVE` variants (and `ACTIVE` `Holiday` records) participate in resolution; an `INACTIVE` higher-tier variant does not shadow an `ACTIVE` lower-tier variant.
5. **No fallback invention:** If no active variant matches `service_date`, `variant` is `None` and public schedule/departure queries return empty `trips` / `departures` rather than substituting another day's variant.
6. **Same-tier ambiguity guard (`FR-074`):** Publishing or mutating active variants rejects any overlap between two active variants at the **same** priority tier (`WEEKLY` sharing weekdays, `SPECIAL_DATE` overlapping ranges, or `HOLIDAY` overlapping dates / catch-all).

## Verification

- `apps/core-backend/schedules/tests/test_variant_date_resolution.py` (`@pytest.mark.req("FR-006")`) verifies public line schedule consultation (`/api/core/v1/lines/{lineId}/schedule`), public stop departures (`/api/core/v1/stops/{stopId}/departures`), and `resolve_schedule_and_variant` across weekdays, calendar holidays, explicit holiday dates, single-day/range special dates, inactive variants, missing-variant dates, and same-tier overlap rejection.
