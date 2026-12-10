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

### Alignment with the Original Project Brief (v1.0, 29 September 2026)

Checking pages 7–9 (*Technical Description* and *Application and Architecture*):
- **Explicitly required by the brief:** Tickets must be validated when used (`FR-040`), passenger activity including ticket validations may affect the occupancy information associated with a trip (`FR-051`), operational staff should be able to obtain information about ticket usage and validation activity (`FR-083`), and interfaces between components must be explicit.
- **Not specified by the brief (team-derived choices):** Where and how validation happens (at a stop or station entrance before boarding vs. onboard a vehicle), whether validation requests include a `lineId` or `tripId`, and whether per-line/per-trip validation statistics are counted directly or replaced by derived occupancy estimates (`A-03`, `FR-056`). Those details come from Requirements Specification v0.2 (section 5, page 17, assumption A-13) and the team's implementation design.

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
