# MetroIsJustABus: 10-minute video demo script

Target: `https://metro-prod.dei.uc.pt:8443` (production, self-signed certificate, so accept the browser warning once **before** recording).
Deployed commit: `face1b9469cfd606ac4197235d0827043b73461e` (MET-200). Source of every claim below: `docs/testing/del-02-production-deployment.md`.

The four things the evaluators asked for, and where they are in the video:

| Required | Section | Time |
|---|---|---|
| Main passenger functionality | 2, 3, 4 | 0:45 – 5:15 |
| Interactions between components | 1, 5 | 0:00 – 0:45, 5:15 – 6:30 |
| Normal and failure scenarios | 3 (rejected validation), 6 (notification outage) | 3:15, 6:30 – 8:45 |
| Evidence that this is the deployed version | 0 (opening), 7 | 0:00, 8:45 – 10:00 |

---

## Before you press record (checklist)

- [ ] Browser window at 1080p, zoom 110 %, certificate warning already accepted, English UI.
- [ ] Four things open and ready, in this order of tabs:
  1. Web app `https://metro-prod.dei.uc.pt:8443/`
  2. `https://metro-prod.dei.uc.pt:8443/version.json`
  3. GitHub Actions run 48836415549 (promotion, both jobs green) and run 48832569147 (CI on that commit)
  4. Architecture diagram (the mermaid chart in `.ai/steering/tech-stack.md`, rendered, or a screenshot)
- [ ] Two terminals, large font: **T1** local (repo checkout, `git log`), **T2** SSH on the production VM (`docker service ls` works there).
- [ ] A passenger account is **not** yet created (you register live), or use a second pre-made one as a fallback.
- [ ] Pre-write these commands in a text file so you only paste (see "Command sheet" at the end):
  staff login, create-disruption, close-disruption, validation request.
- [ ] A **ticket id** and **validator id** ready for the validation step (production has `DEMO-ENTRANCE-1` at Açude and one at Quinta da Ponte; they were created by hand, see the evidence file). Buy the ticket live, copy its id from the ticket page.
- [ ] Rehearse sections 3, 5 and 6 once on dev or production. Section 6 stops a service; know the restore command.
- [ ] Notifications off, clock visible (timestamps in the evidence matter).
- [ ] Do a dry run with a stopwatch. The script is timed at about 9:30 to leave 30 s of slack.

---

## 0. Opening: what and which version (0:00 – 0:30)

**Show:** tab 1 (home page), then tab 2 (`/version.json`).

**Say:**
> "This is MetroIsJustABus, a distributed system for an urban bus network: public consultation, tickets, validation at stop entrances, occupancy and notifications. What you see is the production deployment, and it reports commit `face1b9`. I will prove that again at the end."

**Show on screen:** the JSON `revision` value. Leave it visible for 3 seconds.

---

## 1. Architecture in 30 seconds (0:30 – 1:00)

**Show:** the architecture diagram.

**Say (touch each box with the cursor):**
> "A React web app behind nginx. Four independent Django services, each with its own PostgreSQL: **core-backend** for network, schedules, disruptions and accounts; **ticketing-service** for tickets, purchase and validation; **occupancy-service**; **notification-service**. A payment simulator stands in for the bank. Services call each other synchronously only where needed; everything else goes as events through RabbitMQ, with an outbox on the publisher side and an inbox on the consumer side, so retries never create duplicates."

Do not go deeper. The diagram is the anchor for sections 5 and 6.

---

## 2. Passenger, no account: consultation (1:00 – 2:15)

**Show, in this order (all work without login, FR-024):**
1. **Network** tab: five lines, 39 stops (real Metro Mondego snapshot, MET-200). Open line **S1** and its ordered stops.
2. **Departures** tab: pick a stop (Açude), show the departure board for today.
3. Open a **trip**: stops and times, and the expected-crowding indicator.

**Say:**
> "Anyone can consult lines, stops, schedules and departures without an account. The crowding level is a coarse estimate, never a claim of real onboard occupancy: validators record entrances at a stop, not per line or trip."

**Point out:** 1260 trips imported in production.

---

## 3. Passenger with account: buy and validate a ticket (2:15 – 5:15)

### 3a. Register and sign in (2:15 – 2:40)
**Show:** Account → *Create account* → register → signed in.
**Say:** "Roles are enforced server-side: visitor, passenger, staff."

### 3b. Subscribe (2:40 – 3:00)
**Show:** subscribe to **line S1** (so section 5 produces a notification).
**Say:** "I follow line S1 for disruptions."

### 3c. Buy a ticket (3:00 – 3:45)
**Show:** ticket types (`SINGLE` 1.00 EUR, `DAY` 5.00 EUR) → buy `SINGLE` → ticket appears in the account list, state active, journeys left 1. A "Purchase confirmed" notification arrives in the inbox.
**Say:**
> "Payment is simulated (decision A-04). The purchase carries an idempotency key, so a retried request returns the same ticket instead of charging or issuing twice. If the payment service is slow, the purchase stays pending and a reconciler completes it later."

### 3d. Validate at the stop entrance, normal and rejected (3:45 – 5:15)
Passengers do not validate in the app; a validator device at the stop does. Show it in **T2** (or T1 with the script):

1. Send the validation request (ticket id, validator id `DEMO-ENTRANCE-1`, `usedAt` now). Show the answer: **`ACCEPTED`**, with the decision time (it was 13 ms in the recorded run).
2. Refresh the ticket page in the browser: **"Used up"**, journeys left 0, validation history "Accepted · time".
3. Send the **same ticket again**. Show **`REJECTED`, reason `NO_JOURNEYS_LEFT`**.

**Say:**
> "The validator sends only ticket, validator and time. No line or trip (A-13). The decision runs in one database transaction with a row lock, so two simultaneous scans can never spend the same journey twice. Every rejection returns a reason. This is the first failure scenario: invalid use is rejected, not silently accepted."

Optional 10 s, only if time remains: an unknown ticket id returns a rejection with a reason too.

> Honest note to say or keep in mind: in the recorded production runs the validation request was sent with a script that issues the same request as `validator-sim`, from inside the ticketing container, because production does not run the simulator. Say "a validator simulator request" and show the real request.

---

## 4. Staff disruption → passenger sees it (5:15 – 6:30)

The web app has no staff screens. Staff work goes through the staff API, so show it honestly as such.

**Show (T1):** run the prepared command: staff login, then create a **DELAY of 10 minutes on line S1**, valid for 2 hours.

**Switch to the browser** (all within one minute):
1. S1 departure list: **"Delayed 10 min"** on the affected trips, "On time" on trips outside the period.
2. Inbox (refresh): new notifications, **one per affected trip (11 different trips, none repeated)** plus one line notification "Demo delay on S1".

**Say:**
> "core-backend stores the disruption and writes an event to its outbox in the same transaction. The relay publishes it to RabbitMQ. notification-service consumes it, matches my subscription, and records exactly one notification per event, passenger and channel. Occupancy consumes the same stream independently. These components never read each other's databases."

**Then close the disruption** (prepared command) and refresh the departures: every S1 trip is **"On time"** again.

---

## 5. Component interaction recap (6:30 – 6:45)

**Show:** back to the diagram for 10 seconds, tracing the path you just did with the cursor:
`web → core-backend → outbox → RabbitMQ → notification-service → inbox → web`
and
`web → ticketing-service → payment-sim`, `validator → ticketing-service`.

**Say:** "Synchronous REST for purchase and validation, asynchronous events for disruptions and notifications."

---

## 6. Failure scenario: notification service down (6:45 – 8:45)

This reproduces E2E-06 (`docs/testing/e2e-06-notification-outage-recovery.md`) on the real deployment.

**T2 (production VM):**
```bash
docker service ls --format '{{.Name}}\t{{.Replicas}}' | grep -E 'notification|core'
docker service scale metro_notification-consumer=0     # inject the failure
```
**Show:** the consumer now has 0/0 replicas.

**Steps:**
1. **Browser:** departures, lines and a ticket purchase still work. Say: "Consultation and tickets are unaffected; a failure in notifications must not take the service down (NFR-020)."
2. **T1:** create a second disruption on S1 (prepared command). Say: "The event is published and held in the durable RabbitMQ queue. Nothing is lost."
3. **Browser:** inbox shows no new notification yet. Departures already show the delay, because that path is synchronous and does not depend on the consumer.
4. **T2:** restore.
   ```bash
   docker service scale metro_notification-consumer=1
   ```
5. Wait a few seconds, **refresh the inbox**: the missed notifications appear, each exactly once.
6. Close the disruption again.

**Say:**
> "On recovery the consumer processes the retained events in order. An inbox table with a unique constraint on event, passenger and channel means a redelivered event produces no second notification. Automated tests also cover duplicate delivery and a payment timeout."

**Fallback if the restore is slow:** say "this is also covered by `test_e2e_outage_recovery.py`", show the test names in the terminal, and move on. Do not wait more than 20 seconds on camera.

> Do this on production only if you are comfortable with it. The stack name is `metro` and the service names come from `deploy/stack/dev.yml` (`notification-consumer`, `occupancy-consumer`, `core-relay`, ...). If the first attempt left the consumer scaled to 0, the restore command above fixes it.

---

## 7. Evidence that this is the deployed version (8:45 – 10:00)

Show the chain **source → CI → image → running service**, in this order.

1. **Running service reports its build** (T1 or browser, 15 s):
   ```bash
   for p in 8001 8000 8002 8003; do curl -s localhost:$p/health/version; echo; done
   ```
   On production the service ports are blocked at the host firewall, so run this on the VM (T2), and show the web one from outside:
   `https://metro-prod.dei.uc.pt:8443/version.json`.
   All five report revision `face1b9469cf…`.
2. **What is running vs what was promoted** (T2, 15 s):
   ```bash
   bash scripts/deploy/whats-running.sh --stack metro --expect face1b9469cfd606ac4197235d0827043b73461e
   ```
   Show the exit code `0` and the table: service → image digest → revision label → commit → CI run. (This is the same check the promotion pipeline runs, VT-06/VT-07.)
3. **Source version** (T1, 10 s):
   ```bash
   git log --oneline -3
   git show --stat face1b9 | head
   ```
   Say: "`face1b9` is the merge of PR #161, MET-200. Later commits are documentation only."
4. **Pipeline** (browser, 20 s): CI run 48832569147 is green on that commit (lint, secret scan, security scan, contracts, tests of all components, image builds). Promotion run 48836415549: "Promotion gate (NFR-093)" and "Deploy to production" both succeeded, with a human approval on the protected `production` environment. Open the job summary to show the image digests.
5. **Post-deploy smoke check** (10 s): the 17 of 17 smoke checks passed, each confirming the expected revision (`docs/deploy/smoke-checks-and-rollback.md`).

**Closing line (last 10 s):**
> "So what you saw is the system deployed from commit `face1b9`, built by CI, promoted through the gate with approval, and verified by the smoke check. Thank you."

---

## Command sheet (prepare in a text file; never show secrets)

Checked against the code and `contracts/openapi/ticketing.v1.json` on 2026-12-11. Keep passwords and tokens in variables or files, off camera. Do not read `.env` or secret files on screen.

```bash
BASE=https://metro-prod.dei.uc.pt:8443

# Staff login: response field is accessToken
TOKEN=$(curl -sk -X POST $BASE/api/core/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d "{\"email\":\"$STAFF_EMAIL\",\"password\":\"$(cat $STAFF_PW_FILE)\"}" | jq -r .accessToken)

# Create disruption: DELAY 10 min on line S1 (use S1's real line id from GET /api/core/v1/lines)
curl -sk -X POST $BASE/api/core/v1/staff/disruptions \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"type\":\"DELAY\",\"title\":\"Demo delay on S1\",\"delayMinutes\":10,
       \"effectiveTo\":\"$(date -u -d '+2 hours' +%FT%TZ)\",\"scope\":{\"lineIds\":[\"$S1_LINE_ID\"]}}" | tee /tmp/d.json | jq
DID=$(jq -r .id /tmp/d.json)   # if the id field has another name, read it from the printed JSON

# Close it (POST, no body)
curl -sk -X POST $BASE/api/core/v1/staff/disruptions/$DID/close -H "Authorization: Bearer $TOKEN"
```

```bash
# Validation (same request validator-sim sends). validatorId and ticketId are UUIDs, not the DEMO-ENTRANCE-1 code.
curl -sk -X POST $BASE/api/ticketing/v1/validations \
  -H 'Content-Type: application/json' -H "Authorization: Bearer $VALIDATOR_TOKEN" \
  -d "{\"ticketId\":\"$TICKET_ID\",\"validatorId\":\"$VALIDATOR_ID\",\"usedAt\":\"$(date -u +%FT%TZ)\"}" | jq
```
- `VALIDATOR_TOKEN` is the shared `validator_token` secret. Load it on the VM; do not display it.
- Service ports 8000-8003 are firewalled on production, so if the call through `$BASE` is refused, run it from the VM as the evidence run did.
- The validator UUID for `DEMO-ENTRANCE-1` is in the ticketing database on the VM. Look it up before recording.
- Still to rehearse once: the exact JSON field that holds the disruption id, and the S1 line id.

---

## Known gaps in Linear at the time of writing (do not claim these)

- **E2E-01 (MET-178, Backlog):** the formal acceptance scenario for network, schedules and disruption-aware consultation is not closed. Sections 2 and 4 show consultation and delays working on production, but present them as a demonstration, not as the verified E2E-01 scenario.
- **E2E-09 (MET-186, Backlog):** release gates, **failed deployment and recovery** is not closed. Section 7 shows the successful promotion only. Do not show or claim an automated rollback of a failed deploy.
- MET-191 (this video) is still Todo until recorded. MET-123 (language externalisation, "Could") is In Progress.

## Things not to claim (the evidence says they were not verified)

- No staff **screens**: staff use the API.
- **E-mail**: production has no mail server; only the in-app channel is shown.
- **Live occupancy changing after a validation**: not observed on production. Crowding is a historical/estimated indicator.
- **Availability over time, monitoring, backup restore**: not exercised on production that day. Do not claim 99.5 %.
- **Payment and e-mail are simulated**, and the TLS certificate is self-signed. Say it in one sentence; it is honest and expected.
- Validation on production was sent by a script equivalent to `validator-sim`, and the disruption by a script calling the staff API.

## If something goes wrong on camera

| Problem | Do |
|---|---|
| Certificate warning appears | Accept it, say "self-signed certificate, known limitation", continue |
| Inbox does not refresh | Use the *Refresh inbox* button; the page does not auto-poll |
| Validation says unknown validator | Use the validator id created for `DEMO-ENTRANCE-1`; check before recording |
| Consumer does not come back | `docker service update --force metro_notification-consumer`, then cut the take |
| Over time | Drop the optional extras in 3d and shorten section 2; never cut sections 6 and 7 |
