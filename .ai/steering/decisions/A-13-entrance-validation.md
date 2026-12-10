# ADR A-13 - Entrance validation without line or trip identifiers

| Field | Record |
| --- | --- |
| Linear issue | [MET-166 - Confirm entrance validation without line or trip identifiers](https://linear.app/metroisjustabus-ase/issue/MET-166) |
| Status | Approved as implemented (working assumption confirmed) |
| Record date | 2026-12-10 |
| Approval | Approved by team member Lostirsan on 2026-12-10. The working assumption comes from the team's requirements specification v0.2 (section 5) and is implemented in the code listed below; before approval the planning agent (claude-code/claude-opus-5-5) checked that the assumption, the code and the tests agree. No teaching-staff confirmation is claimed. |
| Direct requirements | FR-040, FR-051, FR-055 |
| Related | FR-052, FR-083, A-03, A-05, A-08 |

## Question

Where and how does validation happen?

## Decision

Validation happens **at the stop or station entrance before boarding**. Requests carry **no line or trip identifier**; the ticket is valid on all lines (A-08). Therefore exact per-line or per-trip validation statistics are not provided; occupancy attributes boardings to scheduled trips by the A-03 rule and presents them as **estimates** (FR-056).

## Alternatives considered

- Approve with a change (would become a follow-up ticket): not chosen, because the working assumption is implemented, tested and consistent with the other decisions, and the delivery is due on 2026-12-11.
- Leave open: not chosen, because REL-01 would then report it as an unresolved assumption.

## Evidence in the repository

- `apps/ticketing-service/tickets/api/serializers.py`: the request has no line/trip field (comment references A-13)
- `simulators/validator-sim/tests/test_validator_sim.py`: `test_entrance_validation_scenario_omits_line_and_trip_ids`
- `.ai/steering/decisions/A-03-boarding-attribution.md` and `.ai/sdd/specs/occupancy/`

## Consequences

- Staff indicators by line/trip are derived estimates, never counted validations.
- On-board validation with a trip id would change the request contract (new API version) and the occupancy model.
