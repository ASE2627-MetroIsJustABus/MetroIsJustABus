# NFR-023 / NFR-024: consultation when services are down, and how it is shown (MET-99, MET-100)

NFR-023 (Should): network, schedule and disruption consultation keeps working, possibly with saved data, when
services are down. The limitation is visible, and recovery restores fresh data. NFR-024 (Should): unavailable or stale
information has a clear visual indicator and a short message, and tests check both in degraded mode and their removal
after recovery. Tasks: PC-T16 to PC-T20 in
[public-consultation/tasks.md](../../.ai/sdd/specs/public-consultation/tasks.md). Recorded 2026-12-11.

## Outage → what the user sees → test

| Outage | What the passenger sees | Verified by | Evidence |
|---|---|---|---|
| notification down | Consultation is unaffected: core answers on its own (NFR-020). The inbox shows its own notice. | `tests/system/run_component_isolation.py` (MET-96); step A6 of `tests/system/run_acceptance_e2e.py`: notification-service stopped, lines and tickets still answer, the change arrives once on recovery | [nfr-020-component-isolation.md](nfr-020-component-isolation.md), [nfr-082-system-e2e.md](nfr-082-system-e2e.md) (A6), [e2e-06-notification-outage-recovery.md](e2e-06-notification-outage-recovery.md) |
| ticketing or occupancy down | Consultation is unaffected by design: the consultation screens call only core (`src/ConsultationViews.tsx`). Tickets or crowding show their own notice. | Not exercised: no run stops ticketing-service or occupancy-service (follow-up) | — |
| core unreachable (network error, timeout, 5xx, nginx 503) after an earlier visit | The **saved copy** of that screen, with the degraded banner: ⚠ "Showing saved information from <date, time>. Live information is unavailable right now." and a Retry button | `tests/unit/degraded.unit.ts`; `tests/degraded.spec.ts` | Playwright run below |
| core unreachable, nothing saved for that screen | The existing error text (NFR-063) behind the same ⚠ indicator, with Retry | same | same |
| core answers 4xx (for example a trip that does not run on the date) | The answer as today ("This trip does not run on that date."); no saved copy, no banner | `tests/unit/degraded.unit.ts` | — |
| core back | The next successful request replaces the data and the banner disappears. The query retries every 30 s while degraded; Retry tries at once. | same | same |
| occupancy down (trip screen) | The trip shows; the crowding area shows ⚠ "Crowding unavailable right now. The rest of the trip is up to date." | `tests/unit/trip.unit.ts` (text), [fr-009-trip-detail.md](fr-009-trip-detail.md) | — |
| notification down (signed in) | The inbox keeps what it had, with ⚠ "Unable to refresh. Previously loaded information may be out of date." | unit text check | — |

**What is saved:**
- `src/degraded.ts` saves only allow-listed **public** core consultation routes: lines, a line's stops and schedule,
  stops, a stop's lines and departures, trip detail, and disruptions.
- Never tokens, the account, tickets, notifications, crowding or staff routes.
- Stored in this browser's `localStorage` under `metro.consultation.v1`, with the fetch time.
- At most 50 entries and 24 hours; the oldest is evicted.

**One indicator:** `DegradedNotice` (icon, text from `en.json`, `role="status"`) is used for every case above.

## Tests and results

| Test | Result (2026-12-11) |
|---|---|
| `apps/web/tests/unit/degraded.unit.ts` (9 tests) | **pass.** Covers: allow-list; private routes never written; stable cache key; 50-entry and 24 h eviction; failure with a saved copy → data and `savedAt` (503, 500, 504, network error); failure without one → `ConsultationUnavailable` with the existing error key; success after failure → no `savedAt`; 4xx not degradation; every notice text in the catalogue |
| Web unit suite, lint, build (with typecheck) | 35/35; pass; pass |
| `apps/web/tests/degraded.spec.ts`, projects `degraded-desktop` and `degraded-mobile` (Pixel 7) | **4 passed** (Playwright 1.65.2, installed Microsoft Edge via `PW_CHANNEL=msedge`, `vite preview` of the build, core mocked with `page.route`, no backend). Lines load (200), then a reload with core answering 503 shows the saved lines and the banner (`role="status"`, icon, text); with core back, Retry removes the banner. A first visit during the outage shows the error behind the indicator. |

Command: `npm run build && npx vite preview --port 4173`, then
`WEB_URL=http://127.0.0.1:4173 npm run test:degraded` (add `PW_CHANNEL=msedge` to use an installed Edge).

## Limitations

- **The saved copy is per browser.** Another device, a private window, cleared storage, or a first visit during a core
  outage has nothing saved, so the screen shows the error with the indicator.
- **No server-side cache.** If core is down, nginx and the APIs serve nothing new; only this browser's copy shows.
- **Saved data can be up to 24 hours old.** The banner shows when it was saved; the copy is not refreshed in the
  background beyond the 30 s retry.
- **No staleness check on live answers.** Core consultation responses carry no generation time (only entity fields
  such as a disruption's `updatedAt`), so live data is not flagged "may be out of date" against the NFR-031 bound.
  The expected crowding has its own `STALE` level (A-11).
- **The Playwright spec ran once, locally on Edge,** not in CI and not against a real core outage. The full-stack
  outage of the notification service is covered by the NFR-020 and A6 runs above.
- **Ticketing and occupancy outages are not exercised.** Consultation does not call them, so they cannot stop it,
  but no run stops ticketing-service or occupancy-service; only the crowding notice text is unit-tested.
