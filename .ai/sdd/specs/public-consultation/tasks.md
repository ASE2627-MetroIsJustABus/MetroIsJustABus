# Public consultation in the passenger web app: tasks (FR-024)

Requirement: FR-024 (Should), "Consulting network information (FR-001 to FR-014) shall not require an account."
Linear: [MET-23](https://linear.app/metroisjustabus-ase/issue/MET-23). Status: proposed with MET-23 (approval in PR
review).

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

Out of scope: published schedule browsing per line (FR-004 `GET /lines/{id}/schedule`), trip detail and expected
crowding (FR-009, occupancy), notification subscriptions. They are recorded as limitations.
