# FR-024: public network consultation without an account (MET-23)

> **FR-008 and FR-014** (search, and filtered active disruptions) build on these screens: see
> [fr-008-fr-014-search-and-filters.md](fr-008-fr-014-search-and-filters.md). The screenshots in
> `fr-024-public-consultation/` were refreshed by that run.

Requirement: FR-024 (Should), "Consulting network information (FR-001 to FR-014) shall not require an account."
Tasks: [.ai/sdd/specs/public-consultation/tasks.md](../../.ai/sdd/specs/public-consultation/tasks.md) (PC-T1 to PC-T8).

The backend already served these routes publicly (NFR-050 inventory,
`apps/core-backend/common/tests/test_nfr050_endpoint_inventory.py`). This change adds the passenger web screens that
use them, the typed client for them, and tests.

## Screens, requirements, routes and tests

All screens are reachable from the top-level nav (Network, Departures, Disruptions, Account) without signing in.
Network is the start view. Purchase, tickets and the notification inbox appear only under Account after sign-in.

| Screen | Requirements | Core routes (all `/api/core/v1`, anonymous) | Tests |
|---|---|---|---|
| Lines list | FR-001, FR-024 | `GET /lines` | browser (visitor), core anonymous-route test |
| Line detail: ordered stops per direction, line disruptions | FR-002, FR-010, FR-012 | `GET /lines/{line_id}/stops` | browser, core test |
| Stops list with search | FR-001, FR-024 | `GET /stops` | browser, core test |
| Stop detail: lines serving the stop | FR-003 | `GET /stops/{stop_id}/lines` | browser, core test |
| Departure board for a date and time window, with status, delay, cancelled/diverted/disrupted marks | FR-005, FR-007, FR-011, FR-013, FR-010 | `GET /stops/{stop_id}/departures?serviceDate&fromTime&toTime` | browser, unit (status/time helpers), core test |
| Disruptions, active or planned, with type, period and scope | FR-010, FR-012 | `GET /disruptions?status` | browser, core test |

Times come from the API in UTC and are shown in `Europe/Lisbon` (NFR-033). Errors use the app's own catalogue
(NFR-063). All text is in `apps/web/src/en.json`.

## Tests

- Unit (`npm run test:unit`, `apps/web/tests/unit/consultation.unit.ts`): local date/time formatting and departure
  status helpers; 15/15 unit tests pass in total.
- Core (`apps/core-backend/common/tests/test_fr024_public_consultation.py`):
  `test_every_consultation_route_of_the_web_app_answers_a_visitor` (every route above answers 200 without
  credentials) and `test_account_routes_still_need_a_session`.
- Browser (`apps/web/tests/consultation.spec.ts`, projects `consultation-desktop` and `consultation-mobile`,
  `npm run test:consultation`), run on the MET-83 stack by `tests/system/run_public_consultation.py`, which seeds a
  line, stops, trips with a delay and a cancellation, and active and planned disruptions through core's staff API:
  - a visitor browses line FR24 and its ordered stops, opens a stop, sees departures with a 5-minute delay and a
    cancelled trip, sees active and planned disruptions with their scope, and searches stops; no request sends
    credentials and nothing is stored in the browser;
  - account features stay behind sign-in, and the ticketing API rejects an anonymous purchase.
- The existing browser tests (NFR-001 purchase, E2E-02 account tickets, NFR-060 responsive) now start at
  `/#/account`; their assertions are unchanged.

Results of the stack run: [fr-024-public-consultation/summary.json](fr-024-public-consultation/summary.json).

## Screenshots

Desktop and phone (Pixel 7 emulation) for each screen, in `fr-024-public-consultation/`:
`consultation-{desktop,mobile}-network.png`, `-line.png`, `-stops.png`, `-stop-departures.png`, `-disruptions.png`.

## Limitations

- Not built: per-line published schedule browsing (FR-004 `GET /lines/{id}/schedule`), trip detail and expected
  crowding (FR-009, occupancy), notification subscriptions and preferences.
- Departure filtering covers date and time window; other FR-007 filters are not exposed in the UI.
- Browser coverage: Chromium desktop and Chromium phone emulation for these tests; the WebKit project of NFR-060 does
  not include them.
- Seeded demo data only; no real network import.
