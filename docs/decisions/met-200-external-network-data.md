# Decision: borrowed Metro Mondego network data (MET-200)

| Field | Record |
| --- | --- |
| Issue | MET-200 |
| Status | Approved by the human requester in the MET-200 session on 2026-12-11 (personal identity not recorded here) |
| Date | 2026-12-11 |
| Related | MET-189 (DEL-02 production deployment), MET-191 (demo), MET-199 (demo data clean-up) |
| Requirements | FR-070, FR-071, FR-072, FR-073, FR-006, FR-095, NFR-062 |

## Context

Production had no lines, stops, schedules or ticket types on 2026-12-11. The demo and grading need a network a
passenger can consult. The human requester proposed the public data behind the Metro Mondego trip planner
(`https://planearviagem.metromondego.pt`). That planner's footer says it was developed by Gonçalo Silva
(`https://goncalosilva.vercel.app`) for Metro-Mondego, S.A.

What was checked on 2026-12-11:
- The planner loads `data/stops.json`, `data/trips-DU.json` (weekdays), `data/trips-Sab.json` (Saturdays),
  `data/trips-Dom.json` (Sundays and public holidays, per its own text "Domingos e feriados") and
  `data/route-shapes.json`.
- `robots.txt` allows all crawlers. No licence, terms of use or open-data statement was found on the site.
- Publicly readable is not the same as licensed for reuse. This repository is public.

## Decision

We borrow the data for this academic project, and we treat it as borrowed:

1. **Credit.** Every page of the web app names the source: "Timetable data: Metro-Mondego, S.A.", linking to the
   official planner. The planner's developer is not named: the data belongs to the operator, and the planner's own
   footer already credits its developer (team decision, 2026-12-11, amending the first approved version).
2. **No affiliation claimed.** Every page says this is a student project, not affiliated with or endorsed by Metro
   Mondego, that timetables may be out of date, and links to the official planner.
3. **No borrowed branding.** No Metro Mondego logo, colours or name in our product name or styling.
4. **One snapshot, no live calls.** The files were downloaded once, on 2026-12-11. No component calls their site.
5. **Raw files stay out of this repository.** The import script reads them from a local path. Only the source URLs,
   the download date and the SHA-256 checksums below are committed.
6. **Removal on request.** If Metro-Mondego, S.A. or Gonçalo Silva asks, the imported data is deactivated (never
   deleted, principle 7), the credit stays until then, and this record is updated.
7. **Courtesy note.** The human requester may tell Metro-Mondego, S.A. or the planner's developer what was used and
   how it is credited. That is the requester's choice; it is not a condition of this decision.

Route shapes and coordinates are not imported: our model has no field for them.

## Snapshot

| File | Source URL | SHA-256 |
| --- | --- | --- |
| `stops.json` | `https://planearviagem.metromondego.pt/data/stops.json` | `5a83410092aa304156fd5af0af46e4ca5791190bac14802d12c39fcf2377006e` |
| `trips-DU.json` | `https://planearviagem.metromondego.pt/data/trips-DU.json` | `54da021ed0e832e3594e41f46475eee9912425ee3d757a138607ffe14f10caf1` |
| `trips-Sab.json` | `https://planearviagem.metromondego.pt/data/trips-Sab.json` | `14dcbd572b69af5c1faf741e79e7d16173ce37f54af3391aa4da41064845c73c` |
| `trips-Dom.json` | `https://planearviagem.metromondego.pt/data/trips-Dom.json` | `123fa341ec3564f8c2c57550ca9b8f9072f01b322647f16446e7b766fd8dd331` |

Downloaded 2026-12-11. The import refuses files whose checksum differs, so a later download cannot be imported
under this record by accident.

## Consequences

- The production network looks like a real one. It is still a snapshot: it is not updated when Metro Mondego
  changes its timetables, and the notice says so.
- If the owners object, the data is deactivated and the demo falls back to `seed_network` and `seed_ticket_types`.
- Any future refresh or a different data source needs a new decision.
