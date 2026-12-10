# FR-009: details of one scheduled trip (MET-13)

FR-009 (Must): users view the details of one scheduled trip: line, direction, stop times, operational status and
estimated occupancy level.

Tasks: PC-T13 to PC-T15 in [public-consultation/tasks.md](../../.ai/sdd/specs/public-consultation/tasks.md). Built on
MET-23, MET-12/18 and MET-21, on 2026-12-10.

## Fields and where they come from

| Field on the trip screen | Source | Route |
|---|---|---|
| Line (code, name), direction, service date, trip number | core | `GET /api/core/v1/trips/{trip_id}?serviceDate=` (new) |
| Stop times: scheduled, and expected when delayed | core | same |
| Operational status and delay; disruptions | core | same |
| Expected crowding, labelled "historical estimate" | occupancy | `GET /api/occupancy/v1/trips/{trip_id}/expected-crowding?serviceDate=` (existing, A-11) |

**Every field refers to the selected trip and service date.** The screen's address is `#/trips/<id>?date=YYYY-MM-DD`,
and both requests use that id and date. The screen is reached from each departure on a stop's board, and from "Trips
today" on the line screen, which uses the existing public `GET /lines/{id}/schedule`.

## What existed and what was added

| Part | Existed | Added |
|---|---|---|
| core | The line schedule and the departure board, sharing `_trip_impact` (status, delay, disruptions) and `_serialize_trip_for_date` (timings) | `trip_detail_body` and `TripDetailView`, built on **the same two helpers**: the trip must be in the published schedule variant that core resolves for the date |
| occupancy | The public coarse expected-crowding route (A-11) | nothing |
| web nginx | Proxies for `/api/core/`, `/api/ticketing/`, `/api/notifications/` | A proxy for **only** the public expected-crowding route; every other `/api/occupancy/` path, including the staff routes, gets a 404 in the standard error shape. `deploy/stack/dev.yml` gives `occupancy-service` the network alias `occupancy-api`, as the other APIs have. |
| web | — | Trip screen, line "Trips today", a trip link on each departure, and a typed occupancy client (`generate-api.mjs` gains an `occupancy` slice) |

**Crowding provenance:**
- occupancy-service's public route (A-11) answers with a coarse level, `LOW`, `MEDIUM` or `HIGH`, from past boardings
  (`isHistoricalEstimate: true`), or with `UNKNOWN` or `STALE`;
- the web shows that value as a label ("Low", "Medium", "High", "Not available", "Out of date") under "Expected
  crowding (historical estimate)", and never shows a number;
- if the request fails, the screen shows "Crowding unavailable right now" and everything from core still shows
  (NFR-024).

## Tests

| Test | Result |
|---|---|
| `apps/core-backend/schedules/tests/test_fr009_trip_detail.py`, `@pytest.mark.req("FR-009")` | **6 passed**: line, direction, ordered stop times and on-time status; a delayed trip's delay, disruption and expected times; **the trip's status, delay, timing at a stop and disruption ids equal the departure board's for the same trip and date**; an unknown trip or a date it does not run gives 404; a bad date gives 400; query count does not depend on the number of stops |
| NFR-050 inventory and the FR-024 visitor test | `trips/<uuid:trip_id>` listed as public; the anonymous visitor gets 200 |
| Core schedules and common suites | **165 passed** |
| `apps/web/tests/unit/trip.unit.ts` | **3 new, 24/24 passed**: the crowding label mapping, with no number in any label and "estimate" in the title; the trip address round-trip; the trip status shares the board's helper |
| Web | `npm run lint`, `npm run build` (with typecheck) pass; the core and occupancy clients were regenerated |

## Limitations

- **No browser or stack run** (speed rules). The crowding value, the occupancy proxy and the new `dev.yml` alias were
  not exercised end to end.
- **The MET-83 stack has no occupancy service,** so there the crowding request fails and the screen shows the
  unavailable note.
- **Crowding is the trip's whole-trip estimate,** not one per stop.
- **"Trips today" uses the local date only;** other dates are reached through the departure board.
