# DEL-02 · Production deployment evidence (MET-189)

Date: 2026-12-11. Endpoint: `https://metro-prod.dei.uc.pt:8443` (web ingress, TLS with a self-signed certificate).
Recorded from what was observed on that day. Anything not observed is marked **Pending** or **Not verified**.

## Deployment record

| Item | Value |
|---|---|
| Source commit | `face1b9469cfd606ac4197235d0827043b73461e` (merge of PR #161, MET-200) |
| CI run on that commit | run 48832569147, conclusion `success` |
| Promotion run | run 48836415549, jobs "Promotion gate (NFR-093)" and "Deploy to production" both `success` |
| Previous production version | `9832927919c802cccd2484c4f7facaec5fbfe47c` (13:42 UTC) |
| Superseded promotion | run 48820412648 (for `d79febb`) was cancelled so that it could not be approved by mistake |
| Image identifiers | Pending: copy the image digests from the promotion run summary |
| Production configuration and secrets | environment `production` (variable `PROD_PUBLIC_HOST`) and Swarm secrets on the production VM, see `docs/deploy/production-promotion.md` |

## Smoke check after deployment (NFR-073): PASS, 17 of 17

Expected revision `face1b9469cfd606ac4197235d0827043b73461e`, 1 attempt. Web, core, ticketing, notifications and
occupancy all reported that revision on their version endpoints. Public reads (`lines`, `stops`, `ticket-types`,
`jwks`, expected crowding) returned 200 with JSON. The notification inbox without a token returned 401
`NOT_AUTHENTICATED`, which the check expects (private data, FR-102).

## Production state that had to be created by hand

Production started empty. These records were created manually on 2026-12-11 and must be covered by MET-199:

| Record | How it was created |
|---|---|
| Network (5 lines, 39 stops, schedules, 1260 trips) | `scripts/data/import_network.py`, see [met-200-network-import.md](met-200-network-import.md) |
| Staff account | core-backend shell on the production VM, `create_user_credentials(role="staff")` |
| Ticket types `SINGLE` (1.00 EUR, 1 journey) and `DAY` (5.00 EUR, 24 h) | staff API, `POST /api/ticketing/v1/staff/ticket-types` |
| Validators (stop plus code), for example `DEMO-ENTRANCE-1` at Açude and one at Quinta da Ponte | ticketing-service shell on the production VM (the API has no endpoint for validators) |
| A passenger account, two purchases and their tickets | web app and the validation requests below |
| One demo disruption (id `bf692b52-ccbf-4e71-a086-030324b1ef09`), created and closed the same day | staff API |

## Journeys exercised on production

| Journey | Observation |
|---|---|
| Public consultation | Lines, stops, departures and the footer credit are visible (see the MET-200 evidence). |
| Registration and purchase | A passenger registered and bought two SINGLE tickets with the simulated payment (A-04). Both appeared in the account. |
| Validation | Ticket `d677ab85-…`: `ACCEPTED` at Açude (18:23:25 UTC, decided in 13 ms); a second attempt: `REJECTED`, reason `NO_JOURNEYS_LEFT`. Ticket `fed33ddf-…`: `ACCEPTED` at Quinta da Ponte (18:29:23 UTC). The ticket page then showed "Used up", journeys left 0, validation history "Accepted · 6:29 PM". The ticket page does not show the stop name; the stop is in the API answer. |
| Disruption and notification | A staff delay of 10 minutes on line S1 (valid 2 hours) was created through the staff API. The S1 departure list showed "Delayed 10 min" on 11 trips and "On time" on trips outside the period. The subscribed passenger's inbox held 14 unread notifications: 11 trip notifications (11 different trips, none repeated), 1 line notification "Demo delay on S1", and 2 "Purchase confirmed" notifications for the two tickets. After the disruption was closed, every S1 trip showed "On time" again. |

The validation requests were sent with a script that issues the same request as `validator-sim` from inside the
ticketing container, not with the `validator-sim` program. The disruption was created with a script that calls the
staff API, not with `disruption-sim` (documented as non-production, NFR-095).

## Not verified in this session

- Crowding (occupancy) changing after a validation: not observed.
- Email notifications: the production stack has no mail server; only the in-app channel was exercised.
- Staff journeys through a screen: the web app has no staff screens. Staff work goes through the API.
- Monitoring (Prometheus, alerts), the recovery procedure and data persistence across a restart (NFR-027, NFR-071,
  NFR-072): not exercised on production today. Existing evidence is in `docs/testing/` and `docs/operations/`.
- Availability over time: no availability period was observed and none is claimed (NFR-026).

## Limitations

- Self-signed TLS certificate on production (browser warning). A CA-signed certificate is future work.
- Payment is simulated (A-04); notification email is sandboxed (A-06).
- No automated production bootstrap: provisioning of the first staff account, validators and ticket types was manual.
- Known and accepted: four services still migrate at start-up (NFR-088, decision record NFR-098, constraint 1); future-dated schedule changes (FR-076, "Could") are not implemented. Both issues were cancelled on 2026-12-11 as out of scope.
