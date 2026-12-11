# E2E-01 · Network, schedules and disruption-aware consultation (MET-178)

Status: **draft, written from existing tests and evidence. Review before closing MET-178.**
Related requirements: FR-003, FR-007, FR-008, FR-009, FR-014, FR-024 (plus FR-001, FR-002, FR-010 to FR-013 and FR-093 through the tests below).

This page maps the three acceptance criteria of MET-178 to evidence that already exists, and records what was re-run on 2026-12-11. It adds no new test.

## Criterion 1: lines and ordered stops, date and variant, times compared with a fixture

| Check | Evidence |
|---|---|
| Lines and ordered stops per direction | `apps/web/tests/consultation.spec.ts` (visitor browses line FR24 and its ordered stops), `apps/core-backend/network/tests/test_network_api.py` |
| Date and variant resolution (daily, holiday, inactive higher-tier variant, ambiguous variants rejected) | `apps/core-backend/schedules/tests/test_variant_date_resolution.py` |
| Departure times against the fixture, inclusive time-window bounds, next-day rollover excluded, Europe/Lisbon DST | `schedules/tests/test_schedule_time_window.py` (FR-007, NFR-033) |
| Published schedule shows the expected local departure time | `schedules/tests/test_published_schedule_api.py` |
| Trip detail | `schedules/tests/test_fr009_trip_detail.py` |
| Browser against the real web/core boundary | `tests/system/run_public_consultation.py` seeds a line, stops, a daily variant and six trips through core's staff API, then runs the Playwright consultation tests as a visitor. Result: `docs/testing/fr-024-public-consultation/summary.json`, `"result": "pass"` (disposable MET-83 stack, not shared dev) |

## Criterion 2: a known disruption changes the right views and periods, and leaves the rest unchanged

| Check | Evidence |
|---|---|
| Before and after registering disruptions: lines, stops and line-stop sequences | `network/tests/test_network_disruptions.py::test_passenger_network_views_compare_before_and_after_registering_disruptions` |
| Active and planned disruptions affect only the matching line, stop and period. The unrelated line `LN-10` and stop `SA-10` keep `disruptions == []` in every period | same file, `test_active_and_planned_disruptions_only_affect_matching_services_and_periods` |
| Create, update, extend and close: views show `DELAYED`, the delay and the shifted time, then return to `ON_TIME`. A second line and an unrelated stop are in the fixture | `disruptions/tests/test_fr093_propagation.py`, summarised in `docs/testing/fr-093-disruption-propagation.md` |
| Departure board with a delay and a cancellation, active and planned disruptions with scope, filters by line, stop and period | `consultation.spec.ts` (FR-024, FR-014) |
| Observed on production | `docs/testing/del-02-production-deployment.md`: line S1 delayed 10 minutes showed "Delayed 10 min" on 11 trips and "On time" on trips outside the period. After the disruption was closed every S1 trip showed "On time" |

## Criterion 3: what was recorded

- **Fixtures and clock:** the core tests use fixed dates (for example 2026-12-01 10:00 UTC with a controllable clock). The browser run seeds its own data and records it in `summary.json` (service date, time window, ids).
- **Expected against actual:** asserted inside the tests above, not in screenshots. The browser run also keeps screenshots as extra evidence.
- **Automated result re-run on 2026-12-11** (local, branch `MET-189-production-evidence` at `24c9169`, command run from `apps/core-backend`):

  ```bash
  uv run --group dev pytest network/tests/test_network_disruptions.py \
    disruptions/tests/test_fr093_propagation.py \
    schedules/tests/test_schedule_time_window.py \
    schedules/tests/test_variant_date_resolution.py \
    schedules/tests/test_disruption_adjusted_schedules.py \
    schedules/tests/test_published_schedule_api.py \
    common/tests/test_fr024_public_consultation.py -q
  ```

  Result: **23 passed** in 2.29 s.
- **Running versions:** production reported commit `face1b9469cfd606ac4197235d0827043b73461e` on 2026-12-11 (`del-02-production-deployment.md`). The browser run used a disposable stack built from a snapshot of the working tree, so it does not carry a deployed-version record.

## Not covered, so MET-178 should not claim it

- **Cancellation and diversion on production:** only a delay was exercised there. Cancellation is covered by the tests and the browser run.
- **Fixture comparison on the real network:** the imported Metro Mondego network (MET-200) has no expected-times fixture. Times were checked on the seeded test networks, not against the real timetable.
- **Browser run on the final commit:** `summary.json` is from the FR-024 and FR-008/FR-014 work (service date 2026-12-10). It was not re-run on `face1b9`. Run `tests/system/run_public_consultation.py` again if the issue needs a fresh result.
- **FR-008 and FR-014 are in the related list**, and their evidence is in `fr-008-fr-014-search-and-filters.md`. This page does not repeat it.
- The release review (`docs/release/rel-01-release-candidate-review.md`) listed FR-008 and FR-014 as deferred at an older commit (`789c227`). Check which is current before quoting either.
