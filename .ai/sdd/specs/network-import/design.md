# MET-200: import the Metro Mondego network snapshot — design

Requirements: [requirements.md](requirements.md) (NI-01 to NI-12, decisions D-1 to D-5).
Decision record: [MET-200 borrowed network data](../../../docs/decisions/met-200-external-network-data.md).

The import is a client of the staff API, like a staff member with a script (D-2). It needs one additive API field
(D-6, NI-13) and the web footer (NI-11); both ship in one promotion. No migration.

## 1. Snapshot (numbers checked on 2026-12-11)

| File | Items | Imported | Skipped (start ≥ 24:00) |
|---|---|---|---|
| `stops.json` | 39 stops | 39 | – |
| `trips-DU.json` | 459 trips, 7,461 stop times | 453 trips | 6 |
| `trips-Sab.json` | 302 trips | 295 trips | 7 |
| `trips-Dom.json` | 264 trips | 256 trips (also copied to the HOLIDAY variant) | 8 |

5 lines (`S1`, `S2`, `U1`, `U2`, `U3`); 18 distinct stop sequences over all files, so 18 stop orders. Source
fields used: stop `code`, `name`; trip `id`, `line`, `dayType`, `direction`, `stops[].name`, `stops[].time`
(`HH:MM:SS`, may pass `24:00`). Not used: `coords`, `lines`, `isSuburbanOnly`, `lineType`, `finalDestination`,
`route-shapes.json`.

## 2. Mapping

| Source | Staff API call | Key used to find an existing item (NI-07) |
|---|---|---|
| stop | `POST /api/core/v1/staff/stops` `{code, name}` | stop `code` |
| line | `POST /api/core/v1/staff/lines` `{code, name}`; name = `<code> <first stop> - <last stop>` of the longest sequence | line `code` |
| stop sequence | `PUT /api/core/v1/staff/lines/<id>/patterns` `{directionLabel, stopIds}`; label = `<direction> <first stop> - <last stop>`, e.g. `S-P Serpins - Coimbra B` (the last stop alone is not unique: S1's runs from Corvo, Lousã and Serpins all end at Coimbra B); the response gives each stop's `patternStopId` (NI-13) | line + label, and the same stop ids in order (a different order stops the run) |
| line timetable | `POST /api/core/v1/staff/schedules` `{lineId, name: "Metro Mondego snapshot 2026-12-11", validFrom: <run date>}` | line + schedule name |
| day type | `POST …/schedules/<id>/variants`: `DU` WEEKLY `[1,2,3,4,5]`, `SAB` WEEKLY `[6]`, `DOM` WEEKLY `[7]`, `HOL` HOLIDAY with no dates (matches the holiday calendar) | schedule + variant code |
| trip | `POST …/variants/<id>/trips` `{patternId, publicIdentifier, startTime, stopTimes[]}` | variant + public identifier |
| holiday (D-5) | `POST /api/core/v1/staff/holidays` `{serviceDate, name}` | service date (unique in core) |
| publish | `POST …/schedules/<id>/publish` once every variant and trip of a new schedule exists | only for a schedule this run created |

Stop times: `startTime` = the first stop's time as given; for each stop, `arrivalOffsetMinutes` =
`departureOffsetMinutes` = round((time − first time) / 60 s), half up. The source has one time per stop, so arrival
equals departure. Offsets never decrease because source times never decrease (checked, NI-02).

Holidays (D-5), from 2026-12-11 to 2027-12-31: 2026-12-25; 2027-01-01, 03-26 (Good Friday), 04-25, 05-01, 05-27
(Corpus Christi), 06-10, 07-04 (Coimbra municipal), 08-15, 10-05, 11-01, 12-01, 12-08, 12-25. Easter Sunday
(2027-03-28) is already a Sunday. The holiday calendar is shared by every line; these are real public holidays, so
that is intended.

## 3. Order and safety

1. Check checksums (NI-01) and content (NI-02). Nothing is sent before both pass.
2. Sign in as staff (`POST /api/core/v1/auth/login`); password from a prompt or `--password-file`; the token stays in
   memory.
3. Read what exists (stops, lines, patterns, schedules, holidays), build the plan, and print it.
4. `--dry-run` stops here (NI-08).
5. Create in dependency order: stops, lines, stop orders, holidays, schedules, variants, trips, publish.
6. A schedule found already published is left untouched and reported (NI-07). A draft one found from an
   interrupted run is completed and then published.
7. Write the report (NI-10).

Any HTTP error stops the run, printing method, path, status, `error.code` and correlation id, never the request
body or headers (NI-09). Created items stay: a rerun continues from where it stopped (NI-07). Each create is one
audited staff action with its outbox event (principle 8); with no subscribers, no notification is sent.

## 4. Code

- core-backend (NI-13): `network/selectors.py` adds `"patternStopId": str(item.id)` to each ordered stop;
  `OrderedStopResponseSerializer` declares it. Web API types regenerated (`npm run generate:api`), since
  `/lines/{line_id}/stops` is in the web's generated core types. Tests in
  `network/tests/test_met200_pattern_stop_ids.py`: public and staff responses carry it, it equals the
  `PatternStop` id, and a trip created with those ids is accepted.

- `scripts/data/import_network.py`: Python standard library only (like `scripts/deploy/smoke_check.py`), so it runs
  with any `python3` without a project. Three parts kept apart so they can be tested on their own:
  `load_snapshot()` (files → checked model), `plan()` (model + existing state → list of actions, pure),
  `StaffApi` (HTTP; `urllib`, handles `URLError`, `OSError`, `http.client.HTTPException`, timeouts and bad JSON).
- `tests/data_import/test_met200_network_import.py`, `@pytest.mark.req(...)` per NI requirement: small hand-made
  snapshots, a fake staff API on a local raw-socket HTTP server (status codes, timeout, cut-off body, invalid JSON,
  refused connection), rerun with everything already present, dry run sends no writes. The real files are not in
  the repository (D-1); their counts are checked by the T-06 dry-run report.
- Web: `apps/web/src/en.json` keys `footerDataCredit`, `footerNotAffiliated`; the footer renders them with one
  link to the official planner (`rel="noopener noreferrer"`); unit test in `apps/web/tests/unit/footer-credit.unit.ts`.

## 5. Run

```bash
python3 scripts/data/import_network.py --base https://<host> --snapshot-dir <dir> \
  --staff-email <email> [--password-file <path>] --dry-run --report <new.json>
```

Dev first, then production, each with a dry run before the real run (NI-12). Ticket types come from
`seed_ticket_types` (ticketing-service), run once per environment.
