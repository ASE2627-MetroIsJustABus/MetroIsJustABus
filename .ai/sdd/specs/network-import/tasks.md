# MET-200 tasks

Authorisation: the human asked on 2026-12-11 to create MET-200 and write this spec, and on the same day approved
the [decision record](../../../docs/decisions/met-200-external-network-data.md), D-1 to D-5 and these tasks, and
asked to start the tests. Human review of the code is pending. Follow spec → tests → code → review.

| ID | Task | Requirements | Done when |
|---|---|---|---|
| T-01 | Human approval of the decision record and D-5 (done 2026-12-11) | D-1, D-5 | approval noted in the record and here |
| T-02 | Tests first (import): snapshot checks (checksum, missing field, unknown stop, decreasing time, wrong day type), mapping (line names, stop-order labels, minute rounding, variants, holiday copies, skipped trips), rerun and published schedule untouched, dry run sends only `GET`, HTTP failures (4xx/5xx with `error.code`, refused, timeout, cut-off, invalid JSON), no secrets in output or report | NI-01..NI-10 | `tests/data_import/test_met200_network_import.py` fails before the code exists |
| T-02a | core-backend, tests first: `patternStopId` on every stop of a stop order (public and staff responses), equal to the `PatternStop` id, usable for `POST …/trips`; then the selector and serializer change; regenerate web core types | NI-13 | core-backend tests pass; `npm run generate:api -- --check` clean |
| T-03 | `scripts/data/import_network.py` (`load_snapshot`, `plan`, `StaffApi`, CLI, report) | NI-01..NI-10 | T-02 tests pass; ruff clean |
| T-04 | Web footer credit and notice in `en.json` and `main.tsx`; unit test first | NI-11 | `npm run lint` and `npm run test:unit` pass |
| T-05 | CI: run `tests/data_import` in `scripts/ci-check.sh` and `ci.yml` like `tests/pipeline` | NI-01..NI-10 | gate runs and passes |
| T-06 | Dry run and run on dev; reports kept in `docs/testing/met-200-network-import/` | NI-12 | dev shows 5 lines, 39 stops, departures |
| T-07 | After merge and promotion: dry run and run on production; evidence `docs/testing/met-200-network-import.md` | NI-12 | production shows 5 lines, 39 stops, departures, footer credit |
| T-08 | Evidence: `review.md`, AI-evidence row, link from MET-189 evidence; update MET-199 to cover the imported data | NFR-087, NFR-110 | row added; limitations recorded |
