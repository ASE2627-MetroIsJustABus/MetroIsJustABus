# Public consultation in the passenger web app: tasks (FR-024)

Requirements: FR-024, FR-008, FR-014 (Should); FR-009 (Must).
Requirement: FR-024 (Should), "Consulting network information (FR-001 to FR-014) shall not require an account."
Linear: [MET-23](https://linear.app/metroisjustabus-ase/issue/MET-23). Status: proposed with MET-23 (approval in PR
review).
PC-T9 to PC-T12 (FR-008, FR-014; Linear MET-12, MET-18): approved by xia on 2026-12-10 in the PR #144 review.
PC-T13 to PC-T15 (FR-009; Linear MET-13): approved by xia on 2026-12-10 in the PR #146 review.

**The backend already serves these routes publicly.** The NFR-050 endpoint inventory
(`apps/core-backend/common/tests/test_nfr050_endpoint_inventory.py`, `PUBLIC`) lists them. This slice only adds the
web screens and their tests.

**Scope rule:** screens use only public core routes. Account, tickets and notifications stay behind sign-in. Times
come from the API in UTC and are shown in the operating time zone `Europe/Lisbon` (NFR-033). Errors are shown from
the app's own catalogue (NFR-063). All text is in `en.json`.

| Task | Requirements | Done when |
|---|---|---|
| PC-T1 | FR-024 | `scripts/generate-api.mjs` adds the public routes to the generated core client. Templated paths are supported by `contracts/generate_openapi.py`. No handwritten wire types. |
| PC-T2 | FR-024 | A top-level nav (Network, Departures, Disruptions, Account) is visible without signing in, and Network is the start view. Account features (purchase, tickets, inbox) appear only after sign-in. |
| PC-T3 | FR-001, FR-002, FR-010, FR-012 | Lines list → line detail with each direction's ordered stops and the disruptions the API reports for the line and its stops. Uses `GET /lines`, `GET /lines/{id}/stops`. |
| PC-T4 | FR-003, FR-005, FR-007, FR-011, FR-010, FR-013 | Stop detail: the lines serving it, and a departure board for a chosen date and time window, with operational status and delay. Disrupted, cancelled and diverted trips are marked. Uses `GET /stops`, `GET /stops/{id}/lines`, `GET /stops/{id}/departures?serviceDate&fromTime&toTime`. |
| PC-T5 | FR-010, FR-012 | Disruptions list with type, status, period and scope (lines and stops), filterable by status (active, planned). Uses `GET /disruptions?status`. |
| PC-T6 | FR-024, NFR-033, NFR-063 | Pure helpers (local date and time in `Europe/Lisbon`, departure status) have `node --test` unit tests. There are loading, empty and error states. |
| PC-T7 | FR-024 | Playwright as a visitor on the MET-83 stack with seeded network data, on desktop and phone: browse a line, open a stop, see departures with a delayed trip, see a disruption; purchase and tickets need sign-in, and the ticketing API rejects an anonymous purchase. A core test shows every route the web uses answers 200 to an anonymous request. |
| PC-T8 | FR-024 | `docs/testing/fr-024-public-consultation.md`: screens → FR ids → routes → tests, screenshots, limitations. |
| PC-T9 | FR-008 | `GET /lines` and `GET /stops` accept `q` (2–100 characters, trimmed): name contains `q` or code starts with `q`, both case-insensitive. It combines with the existing period parameters and pagination (the page size is the result cap). A shorter or longer `q` gives 400 in the standard error shape. Tests cover both entity types by name and by code, case, no match, the length bounds, anonymous 200, and a query count independent of the result size. |
| PC-T10 | FR-014 | `GET /disruptions` gains `match=any\|all` (default `any`, unchanged: the FR-091 union of line, stop and trip). With `all`, each given `lineId`/`stopId`/`tripId` must be in the disruption's scope; unscoped (network-wide) disruptions still match. Existing `status`, `periodFrom`/`periodTo` (overlap) and `type` AND with it. Tests cover each filter alone and combined, touching and open-ended periods, `status=ACTIVE` excluding ended and planned, invalid parameters giving 400, and anonymous 200. |
| PC-T11 | FR-008, FR-014 | Typed client regenerated. Web: a search box on Network finds lines and stops together, each result labelled Line or Stop and linking to its screen, with an empty state. Disruptions gains line, stop and date-period filters (combinable with `match=all`, kept in the URL hash, with a reset). Text in `en.json`; helpers unit-tested. |
| PC-T12 | FR-008, FR-014 | Visitor browser tests on the MET-83 stack (seed: a second line and stop, and an ended disruption) and an evidence section in `docs/testing/`. |
| PC-T13 | FR-009, FR-011, FR-013 | Core `GET /api/core/v1/trips/{trip_id}?serviceDate=` (public): line, direction, service date, ordered stop times (scheduled and, when delayed, expected), operational status, delay and disruptions. Built from the same helpers as the line schedule and the departure board (`_trip_impact`, `_serialize_trip_for_date`), so they cannot disagree. 404 for an unknown trip or one not running that date; 400 for a bad date. Tests prove it matches `/stops/{id}/departures` for the same trip and date. |
| PC-T14 | FR-009, A-11 | Web nginx proxies only the public occupancy route `/api/occupancy/v1/trips/{id}/expected-crowding` (no staff occupancy routes). Typed core and occupancy clients regenerated. |
| PC-T15 | FR-009, A-11, NFR-024 | Web trip screen (from the departure board and the line view; address with trip id and service date): line, direction, stop times, status/delay, disruptions, and "Expected crowding (historical estimate)": LOW/MEDIUM/HIGH, "Not available" or "Out of date", never a number. If occupancy fails, the trip still shows, with a "crowding unavailable" note. Unit tests for the label and status helpers. |

Out of scope: published schedule browsing per line (FR-004 `GET /lines/{id}/schedule`), trip detail and expected
crowding (FR-009, occupancy), notification subscriptions. They are recorded as limitations.

## Degraded consultation (NFR-023, NFR-024)

NFR-023 (Should): network, schedule and disruption consultation keeps working, possibly with saved data, when
services are down; the limitation is visible and recovery restores fresh data. NFR-024 (Should): unavailable or stale
information has a clear visual indicator and a short message. Linear: MET-99, MET-100. Status: proposed with the
implementation in the same pull request.

| Task | Requirements | Done when |
|---|---|---|
| PC-T16 | NFR-023 | Supporting-service outages (notification, ticketing, occupancy) leave core consultation unaffected: the notification outage referenced from the NFR-020 isolation runner and NFR-082 step A6, not rebuilt; ticketing and occupancy unaffected by design (consultation calls only core), not exercised. **Done 2026-12-11** |
| PC-T17 | NFR-023, NFR-056 | `src/degraded.ts` (pure): the browser keeps the last successful answer of allow-listed **public** core consultation routes only (lines, line stops and schedule, stops, stop lines and departures, trip detail, disruptions) in `localStorage` with its fetch time, at most 50 entries and 24 h, oldest evicted. Never tokens, account, tickets, notifications or staff data |
| PC-T18 | NFR-023, NFR-024 | A network error, timeout or 5xx shows the saved copy with a banner (icon + "Showing saved information from <time>. Live information is unavailable right now." + Retry); with nothing saved, the existing error text (NFR-063) behind the same indicator. A 4xx is not degradation. While saved data is shown the query retries every 30 s; a success replaces it and removes the banner |
| PC-T19 | NFR-024 | One `DegradedNotice` (icon, text from en.json, `role="status"`) for consultation, the trip's expected crowding and the passenger inbox |
| PC-T20 | NFR-023, NFR-024 | Unit tests `tests/unit/degraded.unit.ts`; one Playwright spec mocking core with `page.route` against the built web (no backend); `docs/testing/nfr-023-024-degraded-consultation.md`; evidence log row |
