# FR-008 and FR-014: search, and filtered active disruptions

- **FR-008 (Should):** search lines and stops by name or identifier. Linear:
  [MET-12](https://linear.app/metroisjustabus-ase/issue/MET-12).
- **FR-014 (Should):** list currently active disruptions, filterable by line, stop and period. Linear:
  [MET-18](https://linear.app/metroisjustabus-ase/issue/MET-18).

MET-12/MET-18, 2026-12-10. Built on MET-23 (public consultation, FR-024); see
[fr-024-public-consultation.md](fr-024-public-consultation.md). Spec:
[public-consultation/tasks.md](../../.ai/sdd/specs/public-consultation/tasks.md), PC-T9 to PC-T12.

## What existed and what was added

| | Existed (MET-23 and earlier) | Added here |
|---|---|---|
| Backend, search | `GET /lines` and `GET /stops` listed everything, with no search parameter | `q` on both routes |
| Backend, disruption filters | `GET /disruptions` already had `status` (ACTIVE excludes ended and not-yet-started), `lineId`, `stopId`, `tripId`, `type`, `periodFrom`/`periodTo` (overlap) and `at`. Entity filters combine as a **union** (FR-091, tested). | `match=any\|all`. The default `any` is unchanged; `all` makes every given line, stop or trip required (**user decision 2026-12-10**). |
| Web | The stops screen filtered the loaded list by text; Disruptions had an active/planned selector | Search box on Network (lines and stops, typed results). Line, stop and date-period filters on Disruptions, in the URL hash, with "Clear filters". |
| Tests | — | 9 core FR-008 tests, 10 core FR-014 tests, 4 web unit tests, 2 visitor browser tests × 2 devices |

## Routes and parameters (public, no account, standard pagination)

| Route | Parameter | Meaning |
|---|---|---|
| `GET /api/core/v1/lines`, `GET /api/core/v1/stops` | `q` | **Name contains, or code starts with,** `q`, case-insensitive. 2–100 characters; outside that range gives 400 `VALIDATION_ERROR`. Combines with `limit`/`cursor` (the page size is the result cap: 50 by default, 200 at most) and with the period parameters. Inactive lines and stops are never returned. |
| `GET /api/core/v1/disruptions` | `status=ACTIVE` | In effect now: started, not ended, not closed. Ended and planned disruptions are excluded. |
| | `status=PLANNED` | Starting later |
| | `lineId`, `stopId` (, `tripId`) | Entity filters |
| | `match=any` (default) | A disruption matches if it affects **any** given entity. FR-091 behaviour, unchanged. |
| | `match=all` | A disruption matches if it affects **every** given entity. Unscoped (network-wide) disruptions match either way. |
| | `periodFrom`, `periodTo` | Overlap: starts before `periodTo` and ends after `periodFrom` (or has no end). Touching boundaries do not overlap. |
| | invalid values | 400 `VALIDATION_ERROR` (malformed UUID, `match`, `status` or date) |
| | `periodTo` ≤ `periodFrom` | 422 `INVALID_DISRUPTION_PERIOD`, unchanged. Conventions: "422 business rule". |

All filters AND together: status, period, type and the entity filters. Under `match=all`, the entity filters AND
with each other too.

The web always sends `match=all`. A date range is read as whole days in `Europe/Lisbon` (NFR-033):
`periodFrom` is the start of the first day and `periodTo` the start of the day after the last.

## Tests and results

| Test | Where | Result |
|---|---|---|
| `apps/core-backend/network/tests/test_fr008_search.py` | core, `@pytest.mark.req("FR-008")` | **9 passed**: lines and stops by name and by code, case-insensitive; an inactive line hidden; one result when both name and code match; no match gives an empty list; unchanged without `q`; `q` too short, blank or too long gives 400; works with pagination; query count does not grow with the results |
| `apps/core-backend/disruptions/tests/test_fr014_filters.py` | core, `@pytest.mark.req("FR-014")`, anonymous client | **10 passed**: ACTIVE excludes ended and planned; line, stop and period each alone; line + stop with `match=all` (one result) and with the default union; entity + period; period boundaries (touching windows do not overlap; open-ended disruptions match far periods); five malformed parameters give 400; a reversed period gives 422 |
| Core suite | `uv run --group dev pytest -m "not integration and not system"` | **295 passed**, including the NFR-050 endpoint inventory and the FR-024 visitor test |
| `apps/web/tests/unit/search-filters.unit.ts` | `npm run test:unit` | **4 new, 19/19 passed**: Lisbon day starts (winter, summer, the switch day); filters to query (`match=all`, period order); filtered address round-trip with bad values dropped; typed search results |
| `apps/web/tests/consultation.spec.ts` | `uv run tests/system/run_public_consultation.py`, MET-83 stack, desktop and Pixel 7 | **8/8 passed** (2026-12-10 19:14 UTC): the 2 FR-024 tests from MET-23 plus the 2 new ones below on both devices |

**FR-008 browser test:**
- "central" finds the stop Central Station, labelled Stop, and no line;
- "fr2" finds both lines (FR24, FR25) labelled Line, and the stops whose codes start with FR2, labelled Stop;
- "harbour" finds line FR25 Harbour Shuttle and stop Harbour Quay in one list; the link opens the stop;
- "qqqzzz" shows "No lines or stops match.".

**FR-014 browser test:**
1. The active list excludes "FR24 ended works" and the planned diversion.
2. Line FR24 narrows it to two.
3. Line FR24 + Central Station narrows it to one ("FR24 Central platform change").
4. Reloading the filtered address gives the same list.
5. "Clear filters" restores the full list.
6. The stop filter alone gives two.
7. Planned + the planned day finds "FR24 planned diversion", and another day shows the empty state.

**Seed** (`run_public_consultation.py`, through core's staff API): the MET-23 data plus:
- a second line, FR25 (Harbour Quay → Central Station);
- "Central Station lift out of service", scoped to the stop only;
- "FR24 Central platform change", scoped to line FR24 and Central Station together;
- "FR24 ended works", which ended two days ago.

### Defects found by the runs (fixed)

- **App bug, filter race:** two quick filter changes (status, then a date) lost the first one, because each change
  started from the last rendered filters. Each change now starts from the address. Found by the browser test.
- **Accessibility:** a `<select>` inside its `<label>` got the selected option's text in its accessible name ("Line
  All lines"). The selects now carry `aria-label`. Found by the browser test.
- **Test and seed mistakes, my own:**
  - the "FR24" search text also matched the stop codes `FR24-…`;
  - title checks did not wait for the list to reload;
  - a variable was used before it was declared;
  - the line+stop disruption was first a DIVERSION, which turned the delayed trips into diverted ones.

## Screenshots

In [`fr-024-public-consultation/`](fr-024-public-consultation/), refreshed on this run:
- **New:** `consultation-{desktop,mobile}-search.png` and `consultation-{desktop,mobile}-disruptions-filtered.png`.
- **Refreshed:** the network screens (now with the search box) and the disruptions screens (now with filters).

## Limitations

- **`match=all` is opt-in.** The API default stays the FR-091 union, so a client that sends line + stop without
  `match=all` gets disruptions affecting either one. Only the web sends `match=all`.
- **Search matches code prefixes, not code substrings.** "CEN" does not find `FR24-CEN`; "FR24-C" does. Names match
  anywhere.
- **Search is a plain database filter,** with no ranking, accent folding or typo tolerance. With many results it
  returns the first page: 20 per type in the web, at most 200 per request.
- **Line and stop filters list the first 200 of each** (the page size).
- **The period filter covers whole days only,** not times of day.
- **The browser tests ran on one stack (MET-83),** with desktop Chromium and Pixel 7 emulation only.
