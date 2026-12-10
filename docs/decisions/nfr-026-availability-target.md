# Decision Record: Availability target and its measurement (`NFR-026`)

| Field | Record |
| --- | --- |
| Issue | MET-102 (`NFR-026`, Pri S, Source (A)) |
| Status | **Proposed: awaiting team confirmation.** Not approved by the team or the teaching staff |
| Draft date | 2026-12-10 |
| Approver / approval date | none yet (the **target**; criterion 1 of MET-102 stays open) |
| Merge acceptance | 2026-12-10, Xia (`@jpx2026`, code owner, not the PR author), in the PR #140 review: this record, the method and the tool may merge with the target **labelled as a proposal** (`PROPOSED_TARGET`, `target_status: "proposed, not approved"`). That is not a confirmation of 99.5 %; the team decides it (principle 11, section 7) |
| Affected components | core-backend (consultation), ticketing-service (validation) |
| Blocked by | MET-127 (NFR-072, failure detection): evidenced in [nfr-072-failure-detection.md](../testing/nfr-072-failure-detection.md) |
| Related | MET-189 (DEL-02, production operations evidence), MET-143 (prod VM), MET-146 ([NFR-098 deployment strategy](nfr-098-deployment-strategy.md)) |
| Tool | [tests/system/availability.py](../../tests/system/availability.py) (probe + calculation), tests in [test_nfr026_availability.py](../../tests/system/tests/test_nfr026_availability.py) |
| Evidence | [docs/testing/nfr-026-availability.md](../testing/nfr-026-availability.md) (short monitoring exercise, **not** a monthly result) |

## 1. Sources and authority

- Requirements Specification v0.2 (1 October 2026), section 3.3, page 10, NFR-026: "Proposed availability target
  for the production core (consultation and validation): 99.5% per month, excluding planned maintenance." Source
  column (A): a team assumption, not a statement requirement.
- Project brief v1.0 (29 September 2026), "Partial-failure resilience" and "Deployment and Infrastructure"
  (pages 8 to 10), requires resilience and operation of the deployed system. It gives **no** availability number,
  measurement window or maintenance-exclusion rule.
- [product.md](../../.ai/steering/product.md), "Success Metrics": targets are proposed and must be confirmed;
  availability is "measured for consultation and validation separately by external probes over the calendar
  month, with probe frequency, success criteria and maintenance exclusions agreed in advance"; the deployment does
  not promise uninterrupted service through loss of its single production host.
- [principles.md](../../.ai/steering/principles.md), 11: an NFR target is an open assumption. This record therefore
  **proposes** the target and the method; it does not settle them.

On 2026-12-10 the requester asked for the target to stay proposed. Everything in sections 2 and 3 that carries a
number is a proposal for the team.

## 2. Proposed target

| Item | Proposal | Status |
| --- | --- | --- |
| Target | 99.5 % per calendar month (UTC), **per SLI**: consultation and validation each must reach it | proposed |
| Excluded | planned maintenance only, as defined in 3.5 | proposed |
| Error budget | 30-day month: 216 min (3 h 36 min); 31-day month: 223.2 min (3 h 43 min); 28-day month: 201.6 min | derived from the proposal |

Two SLIs, not one combined figure: a passenger can consult the network while validation is down, and the reverse
(principle 5, NFR-020). Averaging them would hide either outage.

## 3. Proposed measurement method

### 3.1 Monitored scope: what each probe calls

| SLI | Probe | Good answer | Why this call |
| --- | --- | --- | --- |
| consultation | `GET /api/core/v1/lines?limit=1`, anonymous | `200` and a JSON body with a `results` list | public consultation entry point; goes through core-api, its database and the response pipeline |
| validation | `POST /api/ticketing/v1/validations` as a **dedicated probe validator**, for a ticket id that is never issued (`PROBE_TICKET_ID`, a fixed UUIDv5), without `Idempotency-Key` | `200` with `result: REJECTED` and `reason: UNKNOWN_TICKET` | exercises validator authentication, the validator lookup, the ticket-row read, the decision and the attempt record in one transaction, like a real tap, without spending a journey |

Both probes send `X-Correlation-Id: nfr026-probe-<uuid>`, so their log lines can be found and filtered (NFR-070).

Not in scope: purchase, notifications, occupancy, staff back-office, the web UI's static files. Other consultation
reads (stops, schedules, departures) share core-api and core-db with `/lines` but are not probed; a fault limited to
one of those views is not seen (section 6).

**Side effect of the validation probe (team decision 7.3).** Each probe stores one REJECTED validation attempt for the
probe validator (append-only, FR-047). At 60 s that is 43,200 to 44,640 rows a month. It emits no `TicketValidated`
event, consumes no journey, creates no idempotency record and never reaches occupancy. The probe validator should be
registered at its own stop so staff queries can exclude it. The weaker alternative, probing ticketing
`/health/ready`, writes nothing but does not exercise the validation path.

### 3.2 Numerator and denominator

The month is cut into probe slots of one probe interval: slot *i* is `[start + i·interval, start + (i+1)·interval)`.

| Slot | Rule |
| --- | --- |
| excluded | its start lies inside a planned-maintenance window (3.5) for this SLI |
| GOOD | not excluded, holds at least one counted probe, and every counted probe in it succeeded |
| BAD | not excluded, and at least one counted probe in it failed |
| UNOBSERVED | not excluded, and holds no counted probe (the probe was not running, or only probe-side faults) |

- **Availability = GOOD / (GOOD + BAD).**
- **Coverage = (GOOD + BAD) / (all slots − excluded).**
- **Downtime = BAD × interval.**

UNOBSERVED slots are neither good nor bad: a probe outage says nothing about the service. They lower coverage
instead, and a month below the coverage floor is not assessed (3.6).

### 3.3 Failure detection: how one probe is classified

| Observation | Counted | Result |
| --- | --- | --- |
| no response (connection refused or reset, timeout, malformed status line, body cut off before its length) | yes | BAD `no_response` |
| response slower than the probe timeout | yes | BAD `too_slow` |
| `5xx` or `429` | yes | BAD `http_<code>` |
| `200` with the wrong body, or validation answering anything but `REJECTED`/`UNKNOWN_TICKET` | yes | BAD `bad_body` / `unexpected_decision` |
| other `4xx` (rejected probe token, unknown probe validator, bad request) | **no** | `probe_invalid_http_<code>`: the probe is wrong, not the service; the slot becomes UNOBSERVED |
| `200` with the expected body within the timeout | yes | GOOD |

An accepted validation of a ticket that cannot exist is a correctness fault and is counted as BAD, never as up.

### 3.4 Observation interval and probe parameters

| Parameter | Proposal | Reason |
| --- | --- | --- |
| Reporting window | calendar month in UTC, `[00:00 on the 1st, 00:00 on the 1st of the next month)` | NFR-026 says "per month"; UTC matches the stored timestamps (conventions.md) |
| Probe interval | 60 s | 1 slot = 1 min, so a 216-slot error budget is readable as minutes; the dev scrape interval is 10 s, but each validation probe writes a row (3.1) |
| Probe timeout | 5 s | above the service read timeout (3 s, conventions.md) and the database connect timeout (5 s, NFR-072 attempt 1), so a slow but answering service is not cut off early by the probe |
| Coverage floor | 95 % | below it, a month is `insufficient_coverage`, not a result |
| Probe location | outside the production host, on its own machine, reaching production through the same published ingress as clients | a probe on the production host loses its own data when the host is down and bypasses the network path |

### 3.5 Planned-maintenance exclusions

A maintenance window is a JSON entry `{start, end, declared_at, slis, reason}` in a version-controlled file
(proposed: `docs/operations/maintenance-windows.json`, one file per month or one list).

- It is excluded only if `declared_at` is at least **24 h** before `start`. A shorter-notice window is reported under
  `maintenance_not_excluded` and its failures count.
- It excludes only the SLIs it names.
- A slot is excluded when its start lies in `[start, end)`.
- Deployments are **not** maintenance. The rolling update of NFR-098 is designed to keep serving; any failure during
  a deployment or rollback counts.
- A cap on excluded time per month is **not** proposed here (team decision 7.4). Every report states the excluded
  seconds so the reader can judge.

### 3.6 Reporting and labels

`python tests/system/availability.py report --samples … --start … --end … --maintenance …` prints one result per SLI.
The label decides what the number may be called:

| `kind` / `verdict` | When | May be called |
| --- | --- | --- |
| `exercise` / `not_assessed` | the window is not a complete calendar month | a monitoring exercise; never compared with the target |
| `monthly` / `incomplete_month` | the month has not ended | a partial observation |
| `monthly` / `insufficient_coverage` | coverage below 95 % | not a result |
| `monthly` / `meets_proposed_target` or `below_proposed_target` | complete month, coverage ≥ 95 % | a measured monthly availability against the **proposed** target, until the team confirms it |

Every result also carries `target_status: "proposed, not approved"`.

### 3.7 Relation to the NFR-072 monitoring

Prometheus `up`, `/health/ready` and the alerts of [NFR-072](../testing/nfr-072-failure-detection.md) detect and
diagnose a failed component; they are not the availability measure. `up == 1` with a stopped database is still a
failed consultation (NFR-072 scenario (a)). The probe measures what a client gets. When a component fails, the
runbook and alerts name the cause; the probe records the time it cost.

## 4. What exists now (2026-12-10)

- Tool: [tests/system/availability.py](../../tests/system/availability.py): `probe` (stdlib, runs in a bare
  `python:3.13` container) and `report`; 30 unit tests in
  [test_nfr026_availability.py](../../tests/system/tests/test_nfr026_availability.py), run in CI with the
  deployed-contracts guards.
- A short monitoring exercise on a disposable local stack, last run on `ae7febf` (9/9 checks):
  [docs/testing/nfr-026-availability.md](../testing/nfr-026-availability.md). It checks detection, attribution and
  the maintenance rule. It is **not** a monthly availability result and is never compared with the target.

## 5. What does not exist

- No production month has been observed. The production host (MET-143) and the final deployment (MET-189) are not
  in place, so **no availability result for any month is claimed**.
- The probe is not deployed anywhere permanent, and there is no maintenance-windows file yet.

## 6. Known limitations of the method

- One consultation endpoint stands for all consultation reads.
- A 60 s slot hides outages shorter than one interval between two probes, and counts a single failed probe as a full
  minute. Both are accepted for an S-priority target; a shorter interval improves resolution but multiplies the
  validation rows (3.1).
- The probe sees the path from its own machine. A network fault between the probe and production is counted as
  downtime unless the probe's own health is monitored. Coverage only catches a probe that stops writing samples.
- Single production host: losing it is downtime and counts (product.md).

## 7. Open decisions for the team

1. Confirm or revise **99.5 % per calendar month per SLI**.
2. Confirm the probe interval (60 s), timeout (5 s), coverage floor (95 %) and UTC calendar month.
3. Accept the validation probe's side effect (one REJECTED attempt per probe for a dedicated probe validator), or
   choose the weaker `/health/ready` probe.
4. Confirm the 24 h notice rule, and decide whether excluded time is capped per month.
5. Decide where the probe runs (a machine other than the production host) and where the samples are kept.
6. Who records the decision: approval is recorded here (approver, date) in the PR review, as for A-10 to A-12.
