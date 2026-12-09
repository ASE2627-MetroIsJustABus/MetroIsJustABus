# ADR A-11 - Public visibility of expected crowding

| Field | Record |
| --- | --- |
| Issue | MET-164 / A-11 |
| Status | Approved access/data policy only; FR-053 implementation and algorithm prerequisites remain open |
| Draft date | 2026-12-09 |
| Approver / approval date | Human requester in this task chat (personal identity unknown) / 2026-12-09 |
| Primary requirement | FR-053 (Should in requirements v0.2) |
| Related requirements | FR-009, FR-051, FR-052, FR-056, FR-101, NFR-024, NFR-050, NFR-056 |
| Related delivery scenario | E2E-04 / MET-181 |
| Supporting evidence | [Source audit, implementation review and acceptance plan](../../../docs/testing/a11-public-crowding-review.md) |

## Context and authority

The working assumption is that passengers and visitors may see coarse expected-crowding levels based on historical data. The human requester explicitly selected “Approve this access/data policy only” on 2026-12-09 in response to the draft question. Approval covers the role/data boundary and unknown/stale presentation, not an algorithm, numerical reliability rules, A-03 approval, teaching-staff confirmation or FR-053 completion. Existing implementation and other documents are not the approval evidence.

The original course brief v1.0, PDF page 7, requires scheduled-trip occupancy/available-capacity support for operational staff and allows passenger capacity information where appropriate. Pages 8–9 require distributed interfaces, verification and failure handling. They do **not** specify anonymous access, the passenger/staff field split, coarse label boundaries, historical window, day-type/time buckets, minimum sample size, refresh cadence, staleness age, suppression rules or public API shape.

Requirements v0.2, PDF page 5, defines FR-053 as **Should**, based on the brief's conditional passenger use plus an assumption: upcoming-trip expected crowding derived from historical boardings for the same line, time and day type, to help passengers choose a less crowded trip. Its examples are low/medium/high, not numerical mapping rules. FR-052 reserves operational analytics for staff; FR-056 requires estimates, with no live onboard or over-capacity claim. A-11 on PDF page 16 explicitly asks whether passengers and visitors may see occupancy and proposes coarse historical estimates. FR-009 (p2) includes an estimated level in trip detail, not public numerical operational counts.

The A-03 record is headed Proposed while its body says adopted and later occupancy specs describe it as confirmed. No new approver or status is inferred here. Implemented attribution rules and staff endpoints are recorded as implementation facts, not fresh approval. A-11 does not approve, replace or recalibrate A-03, A-01 calendar rules or A-09 retention. Any unresolved algorithm approval remains a release prerequisite.

## Approved access/data policy

| Role | Permitted information | API / UI surface |
| --- | --- | --- |
| Visitor, unauthenticated | Coarse historical expected-crowding label for an upcoming scheduled trip, public trip/line/date context, explicit estimate/historical basis and availability/freshness state; no raw numbers or individual records | A dedicated public read-only crowding response, displayed alongside upcoming-trip consultation; no login required |
| Authenticated passenger | Exactly the same crowding fields and values as a visitor for the same trip/query; no extra operational detail based on account identity | Same public crowding surface; private tickets/history remain separate and owner-protected |
| Operational staff | Same public view plus existing authorised numeric estimated boardings, capacity/estimated availability, attribution uncertainty and aggregate stop/hour/trip indicators | Existing `/api/occupancy/v1/staff/...` APIs and a protected staff UI; no extension of personal-record access |

A label means **historically expected boarding-demand/crowding**, not today's measured occupants, live vehicle location, guaranteed seats or legal capacity compliance. Keep it visibly labelled as a historical estimate. Do not copy the current trip's cumulative boarding total or available capacity into the public view and rename it a forecast.

### Granularity and presentation

- Attach the public result to an **upcoming trip occurrence**, identified by trip UUID plus service date, with line context and scheduled time. Derive comparable historical groups using FR-053's same line/time/day-type basis. Matching bucket width, direction/pattern distinction and holiday/calendar handling require an explicit algorithm rule; they are not resolved here.
- Do not add a separately computed line-wide or network-wide public series in A-11. Multiple trips may share an approved historical bucket, but the UI must state the basis rather than imply unique per-trip measurements. Cancelled trips remain marked cancelled and are not recommended as travel choices.
- Use `LOW`, `MEDIUM`, `HIGH` only when an approved mapping and eligible historical aggregate exist. These labels appear in FR-053 examples and OCC-REQ-07/OCC-07; **no approved numerical cutoffs were found**. Their inclusion establishes a coarse vocabulary, not adoption of percentage bands or capacity formulas.
- The access/data policy requires a nullable level and a distinct availability state. Suggested future contract names are `level` and `status` with states `AVAILABLE`, `UNKNOWN` or `STALE`. Missing history, insufficient samples, missing necessary capacity/comparison inputs or absent approved computation rules return `UNKNOWN` with `level: null` and an explanatory reason. Unavailable service/UI fetch failure must show unavailable, not zero/LOW. Stale data must be marked `STALE`; do not present its previous LOW/MEDIUM/HIGH as a current recommendation. Loading is a UI state, not zero crowding.
- Show a human-readable explanation and last aggregate computation time where known. That time is not a real-time observation timestamp or proof that the underlying history is recent. Do not expose public sample counts; internal provenance retains them for staff/operator review.

### History, sufficiency and freshness remain prerequisites

No public-forecast historical window, minimum number of independent service days/samples, aggregation statistic, refresh cadence, historical-age cutoff or LOW/MEDIUM/HIGH mapping is approved by the inspected sources. Do not invent values here or repurpose current projection freshness as forecast validity. The service's existing 60-minute projection freshness default and hourly attribution-demand refresh buckets serve other purposes; neither establishes public historical reliability.

The access/data decision is approved independently, but publishing a non-null crowding level requires separately approved and tested historical rules (including day-type matching, input completeness, sample sufficiency and freshness). Until then the planned surface must be unavailable/UNKNOWN or remain unimplemented; approval does not require adding a placeholder endpoint in this ticket. Cold-start equal-share attribution is not proof of sufficient historical evidence.

### Privacy and contract boundary

Use a new allowlisted public response serializer, **not** the existing staff serializer with its permission relaxed. Allow only public trip/line/date identifiers, coarse level/status/reason, historical-estimate explanation and safe computation/freshness metadata. Exclude capacity, estimatedBoardings, estimatedAvailableCapacity, numeric utilisation, direct/split attribution counts, raw sample counts, observation/event/validator identifiers, passenger/ticket identifiers, validation records, and individual journeys. Staff access remains role-authorised; personal data isolation is unchanged. Coarse labels still need a sample/disclosure review to avoid inference from sparse groups.

A future candidate route is `GET /api/occupancy/v1/trips/{trip_id}/expected-crowding?serviceDate=...`; **this is a design proposal, not an existing API or an approved contract**. Final naming/schema/auth behaviour must be reviewed in FR-053 tasks. Protect existing staff routes and tests. Introduce a public read-only contract explicitly, regenerate typed consumers and verify no numeric/private field leaks. Network/core retains canonical trip/schedule data; occupancy owns aggregates; web composes the passenger view through contracts, never shared database queries. This decision task changes no production permissions or responses. A dedicated public API/UI remains FR-053 feature work; the current staff DTO cannot be safely made public.

## Approval scope and follow-through

On 2026-12-09, the human requester explicitly answered **“Approve this access/data policy only”** to the draft question covering: the same public coarse historical-estimate view for visitors/passengers; staff-only operational numbers; no personal/validation records; missing or insufficient data UNKNOWN and stale data explicitly STALE, never zero/LOW; numerical history/sample/freshness/classification rules and unresolved A-03 approval left as prerequisites. Personal identity is unknown. This is approval by that human, not invented team-wide or teaching-staff approval.

Updated references: A-11 assumption register; occupancy requirements/design/tasks/review; component-boundaries and data-ownership design; product audience/estimation traceability; and the linked acceptance/delivery review. Existing staff endpoints and their protection remain unchanged. The final naming/schema of the public response is still a design/contract task: illustrative route/field names in this record are not a released contract.

FR-053/MET-44 still needs an approved historical grouping/window/statistic, sufficiency/privacy/freshness rules and class mapping, owner-native aggregate/fixture work, safe public serializer/contract, typed web integration and role/negative tests. E2E-04/MET-181 needs actual deployed worker/projection/consumer and public trip/UI evidence. Those are follow-ups, not a placeholder endpoint or a large forecasting implementation in A-11. A-11 policy closure does not satisfy FR-053 or E2E-04.

Teaching-staff clarification is appropriate if the conditional passenger wording is intended to prohibit anonymous publication, or if the course requires exact operational capacity to be public. The inspected brief does not resolve those alternatives; no teaching-staff confirmation is claimed. The approved bounded public policy proceeds without asserting such confirmation.
