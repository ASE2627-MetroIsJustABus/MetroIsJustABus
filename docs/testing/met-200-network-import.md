# MET-200 · Network import on production (T-07 evidence)

Spec: [`.ai/sdd/specs/network-import/`](../../.ai/sdd/specs/network-import/) (NI-12). Decision record:
[`docs/decisions/met-200-external-network-data.md`](../decisions/met-200-external-network-data.md).
Date: 2026-12-11. Environment: production, `https://metro-prod.dei.uc.pt:8443`, revision `face1b9469cfd606ac4197235d0827043b73461e`.

## What was run

Both runs used `scripts/data/import_network.py` from a laptop, with `--insecure` (the production certificate is
self-signed, see limitations), a dedicated staff account and the four snapshot files whose SHA-256 checksums the
script verifies. Reports (no secrets in them) are kept next to this file:

| Step | Report | Result |
|---|---|---|
| Dry run (only `GET`) | [`met-200-network-import/prod-dry-run.json`](met-200-network-import/prod-dry-run.json) | would create: stops 39, lines 5, stopOrders 18, holidays 14, schedules 5, variants 20, trips 1260, published 5; already present: all 0; skipped trips 21 |
| Real run | [`met-200-network-import/prod-run.json`](met-200-network-import/prod-run.json) | created: stops 39, lines 5, stopOrders 18, holidays 14, schedules 5, variants 20, trips 1260, published 5; already present: all 0; skipped trips 21 |

The real run created exactly what the dry run announced. The 21 skipped trips start at or after 24:00 (decision D-4).

## Observed on production after the run

| Check | Observation | How |
|---|---|---|
| 5 lines | `GET /api/core/v1/lines` listed 5 lines (for example "S1 Coimbra B - Serpins", "S2 República (desc) - Serpins") | `curl`, read-only |
| 39 stops | `GET /api/core/v1/stops` listed 39 stops | `curl`, read-only |
| Departures | The S1 page in the web app listed S1 departures with times from 16:40 to 23:30 | read by a team member in the web app |
| Footer credit | The text "Timetable data: Metro-Mondego, S.A." is in the deployed web bundle | `curl` of the bundle |
| Running version | `GET /version.json` returned revision `face1b9469cfd606ac4197235d0827043b73461e` | `curl` |

## Not done or not verified

- **T-06 (import on dev) was not done.** The import went to production only. The dry run took the place of the dev rehearsal.
- The not-affiliated notice and the link to the official planner (NI-11) were not checked on screen in this session.
- The production database was empty before the import (dry run: "already present" 0 everywhere), so a rerun on a
  populated database was not exercised on production. Rerun safety is covered by the `tests/data_import` tests.

## Manual provisioning the import needed

Production had no staff account, so one was created by hand on the production VM through the core-backend shell,
calling `accounts.services.create_user_credentials(role="staff")` (user id `56d2f125-8805-4c63-9e5d-81756bad5ffd`,
log event `user_credentials_created`, role `staff`). The first password was weak and was replaced the same day.
There is no provisioning command yet (A-07 says staff accounts need CLI or seed access in v1).

## Limitations

- The data is a borrowed snapshot (2026-12-11), not updated, and removable on request (decision record, rule 6).
  MET-199 must also cover the imported network and the demo records listed in
  [`del-02-production-deployment.md`](del-02-production-deployment.md).
- Production uses a self-signed certificate, so browsers warn and the import needed `--insecure`.
