# DES-01 — Assumption register

The initial version 0.1, dated 2026-11-10, recorded all fourteen Linear
decision issues in Backlog. On 2026-11-19, A-04 was reconciled with the reviewed
requirements v0.2 decision and linked to its decision record below. Refer to
the individual decision records for current approval evidence.

| Assumption / source | Question | Working proposal | Consequence for this model | Traceability |
|---|---|---|---|---|
| [A-01 / MET-154](https://linear.app/metroisjustabus-ase/issue/MET-154) | Schedule conditions | Day-of-week, holidays or special dates are the working scope. | Variant selection, precedence, overnight and DST representation remain provisional. | FR-006, FR-072, NFR-033 |
| [A-02 / MET-155](https://linear.app/metroisjustabus-ase/issue/MET-155) | Disruption source | Staff register delays/cancellations/diversions; a simulator uses the staff boundary; no GPS feed. | Keep source/author/history explicit; no telemetry entities invented. | FR-010–013, FR-090–096 |
| [A-03 / MET-156](https://linear.app/metroisjustabus-ase/issue/MET-156) | Boarding attribution | Stop-entrance validations are proposed to be split among candidate trips using historical demand, initially equal shares. | Document observation versus attribution. No chosen formula, weights or measured occupancy; attribution implementation waits. | FR-050–056 |
| [A-04 / MET-157](https://linear.app/metroisjustabus-ase/issue/MET-157) | Payment scope | Simulated provider, as recorded in the reviewed v0.2 decision. See [ADR A-04](../../../steering/decisions/A-04-simulated-payment-scope.md). | SimulatedPayment owns synthetic payment state; ticketing owns issuance and recovery. The ADR records failure scenarios and implementation evidence. | FR-032, FR-033, FR-036, FR-037 |
| [A-05 / MET-158](https://linear.app/metroisjustabus-ase/issue/MET-158) | Validator device/API | A fixed entrance device plus validation API and simulator is proposed. | Validator ownership, credential binding and final input/time rules need feature review. | FR-040–047 |
| [A-06 / MET-159](https://linear.app/metroisjustabus-ase/issue/MET-159) | Notification channels | In-app plus an external simulated/sandboxed channel is proposed; the stack chooses sandbox email. | Channel/preferences/attempt model is extensible. Sandbox email is a team stack choice, not teacher approval. | FR-060–069 |
| [A-07 / MET-160](https://linear.app/metroisjustabus-ase/issue/MET-160) | Staff roles | One initial staff role is proposed with room for later splitting. | RoleAssignment is conceptual; staff provisioning and exact privileges require agreement. | FR-100, FR-101 |
| [A-08 / MET-161](https://linear.app/metroisjustabus-ase/issue/MET-161) | Ticket validity scope | Tickets are proposed to be network-wide unless their type specifies otherwise. | Do not assume permanent all-lines entitlement or introduce line/zone FKs before terms are agreed. | FR-030, FR-040–048 |
| [A-09 / MET-162](https://linear.app/metroisjustabus-ase/issue/MET-162) | History retention | [Approved policy](../../../steering/decisions/A-09-history-retention.md) keeps closed operational history for 12 months and backups for 30 days. | Account deletion removes profile and contact data and unnecessary passenger links while preserving issued terms and required history. Enforcement and restore reconciliation require follow-up work. | FR-023, FR-103, NFR-056 |
| [A-10 / MET-163](https://linear.app/metroisjustabus-ase/issue/MET-163) | Network/load size | Academic dataset and offered-load profile approved by the human requester for the team on 2026-12-08; see [A-10 decision](../../../steering/decisions/A-10-network-size-and-performance-load.md). | No real-world demand, resource sizing or performance compliance claimed. Latency/error thresholds remain unresolved. | NFR-040–043 |
| [A-11 / MET-164](https://linear.app/metroisjustabus-ase/issue/MET-164) | Public expected crowding | Human requester approved the same coarse historical-estimate view for visitors/passengers on 2026-12-09; see [ADR A-11](../../../steering/decisions/A-11-public-expected-crowding.md). | Operational counts remain staff-only; no personal records public. Missing/insufficient is UNKNOWN; stale explicitly STALE. Algorithm/window/sample/freshness/classification rules and A-03 provenance remain unresolved. | FR-009, FR-053, FR-056 |
| [A-12 / MET-165](https://linear.app/metroisjustabus-ase/issue/MET-165) | Transfers/refunds | Human-approved academic release exclusions, 2026-12-09: issued-owner transfer/gifting, business refunds, beneficiary purchase and new interchange functionality; see [ADR A-12](../../../steering/decisions/A-12-ticket-transfers-and-refunds.md). | No transfer/refund entity or lifecycle added. Existing terms, validation, owner isolation and communication-failure consistency remain mandatory; no assignment-imposed ban claimed. | FR-030–037 |
| [A-13 / MET-166](https://linear.app/metroisjustabus-ase/issue/MET-166) | Entrance validation | Validation before boarding at a stop/station, with no line/trip in the request, is proposed. | Presented ticket/validator/stop are distinct from estimated trip attribution; no per-line validation fact. | FR-040–047, FR-051 |
| [A-14 / MET-167](https://linear.app/metroisjustabus-ase/issue/MET-167) | Identity edits | Contact/preferences edits only; identity data edits are proposed out of scope. | Separate mutable contact profile from protected identity data; personal-ticket terms and account deletion require review. | FR-022, FR-023 |

## Additional model decisions to review

These are technical proposals uncovered while modeling, not new baseline
requirements or claims that the A-series decisions have been resolved.

1. RoutePattern and PatternStop distinguish line direction and repeated stop
   occurrences. Confirm the minimal route/direction representation.
2. ScheduledTrip versus TripOccurrence distinguishes recurring templates from
   dated runs. Agree stable IDs and whether subscriptions target either kind.
3. Define operational-state precedence for overlapping disruptions.
4. Confirm Validator ownership in ticketing and TripCapacity ownership in
   occupancy, including capacity defaults and historical changes.
5. Align terms_snapshot versus terms and reason versus cause across purchase
   code and preliminary validation design before validation implementation.
6. Define account-deletion/anonymization coordination without cross-service
   database access. No cascading deletion of issued/history records by default.

Record the reviewer, date, evidence, rationale and affected model/requirement
versions when a decision is accepted. An agent's consistency check is not team
or teaching-staff approval.
