# MET-200: import the Metro Mondego network snapshot — requirements

Source: MET-200, in support of MET-189 (DEL-02: production must be usable for the demo and for grading).
The data is borrowed under the [MET-200 decision record](../../../docs/decisions/met-200-external-network-data.md).
Builds on staff network and schedule management (FR-070 stops, FR-071 lines and ordered stops, FR-072 schedules and
variants, FR-073 trips and stop times), variant selection (FR-006, [A-01](../../steering/decisions/A-01-schedule-variants.md)),
audit of staff changes (FR-095, principle 8) and externalised interface text (NFR-062).

Human decisions for this work (MET-200 session, 2026-12-11):
- D-1: use the snapshot with credit, a "not affiliated" notice, no borrowed branding, no live calls, raw files kept
  out of the public repository, removal on request (decision record points 1–6).
- D-2: the import goes **only through the staff API**, so every change is validated, audited and emits its events like
  a staff edit. No direct database writes, no service code changes.
- D-3: stop-time precision is whole minutes: each offset is rounded to the nearest minute from the trip's first stop.
- D-4: trips whose **first** stop is at or after `24:00` (21 trips: 6 weekday, 7 Saturday, 8 Sunday) are skipped and
  listed. Their service day needs its own decision; A-01 only covers trips that start before midnight and run past it.
- D-5 (approved 2026-12-11): three variants per line: weekdays Monday–Friday (`DU`), Saturday (`Sab`), Sunday
  (`Dom`); plus a fourth, HOLIDAY, variant carrying the Sunday trips, matched by the core holiday calendar. The
  import adds Portugal's national public holidays from 2026-12-11 to 2027-12-31 and Coimbra's municipal holiday
  (4 July) to that calendar.
- D-6 (approved 2026-12-11): no API returns a stop order's pattern-stop ids, which `POST …/trips` needs, so no API
  client can create a trip on a new stop order. Fix it with an additive v1 change in core-backend: every stop in a
  stop-order response carries `patternStopId`. Rejected alternative: a management command calling the services
  directly, which would bypass the API layer where staff changes are audited (principle 8, D-2).

| ID | Requirement | Verified by |
|---|---|---|
| NI-01 | The import refuses to run unless each of the four files matches the SHA-256 in the decision record. | tests |
| NI-02 | It checks the files before writing anything: required fields present, every trip stop exists in `stops.json`, times never decrease within a trip, day type matches the file. A failed check writes nothing and names the file and the trip. | tests |
| NI-03 | Stops are created with their source `code` and `name`; lines with their source code (`S1`…`U3`) and a name built from the end stops of their longest stop sequence. | tests; FR-070, FR-071 |
| NI-04 | Each distinct stop sequence of a line and direction becomes one stop order, labelled `<direction> <first stop> - <last stop>` (18 in this snapshot); two sequences with the same label stop the import. | tests; FR-071 |
| NI-05 | Each line gets one schedule with the D-5 variants. Each trip becomes a trip of its day type's variant: public identifier = source trip id, start time = first stop time, each stop's arrival and departure offset = minutes from the start, rounded (D-3). | tests; FR-072, FR-073, FR-006 |
| NI-06 | Trips that start at or after `24:00` are skipped and listed in the report (D-4). | tests |
| NI-07 | A second run with the same files creates nothing new and changes nothing; it reports every item as already present. A schedule that is already published is not modified. | tests |
| NI-08 | A dry run (`--dry-run`) makes only `GET` requests and prints what it would create. | tests |
| NI-09 | Staff credentials come from a prompt or a file path. Tokens and passwords are never printed, logged or written to the report. An HTTP error stops the run with its `error.code` and correlation id; refused connections, timeouts, cut-off and malformed responses stop it with a clear message. | tests |
| NI-10 | The run writes a JSON report: target, time, file checksums, counts created and already present per kind, skipped trips with their reason. | tests |
| NI-11 | Every page of the web app shows "Timetable data: Metro-Mondego, S.A." and the notice "Student project, not affiliated with Metro Mondego. Times may be out of date.", linking to the official planner (`https://planearviagem.metromondego.pt`). The text lives in `en.json`. | web unit test; NFR-062 |
| NI-13 | Every stop of a stop order in `GET /api/core/v1/lines/<id>/stops` and `PUT /api/core/v1/staff/lines/<id>/patterns` responses carries `patternStopId`, the id accepted by `POST …/trips` `stopTimes[].patternStopId`. Additive only: existing fields unchanged. | core-backend tests; FR-071, FR-073, NFR-006 |
| NI-12 | The import runs on dev, then on production. The evidence records both reports and shows the 5 lines, 39 stops and a departure board with times in production. | `docs/testing/met-200-network-import.md` |

Test markers: the matrix traces FR/NFR IDs, so tests carry `@pytest.mark.req` with the requirement each NI item
supports (NI-01, NI-02 → FR-074; NI-03 → FR-070; NI-04 → FR-071; NI-05, NI-06 → FR-073; NI-07 → NFR-013;
NI-08, NI-10 → NFR-087; NI-09 → NFR-054; NI-11 → NFR-062; NI-13 → FR-071, FR-073, NFR-006) and name the NI item in
a comment. The counts of the real snapshot (design section 1) are checked by the dry-run report in T-06, since the
files are not in the repository.

Out of scope: live synchronisation with the source; route shapes and coordinates; fares (ticket types come from
`seed_ticket_types`); trips starting after midnight (D-4); refreshing the snapshot (needs a new decision).
