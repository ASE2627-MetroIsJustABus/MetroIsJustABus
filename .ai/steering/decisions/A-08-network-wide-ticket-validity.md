# ADR A-08 - Network-wide ticket validity

| Field | Record |
| --- | --- |
| Linear issue | [MET-161 - Confirm network-wide ticket validity](https://linear.app/metroisjustabus-ase/issue/MET-161) |
| Status | Approved as implemented (working assumption confirmed) |
| Record date | 2026-12-10 |
| Approval | Approved by team member Lostirsan on 2026-12-10. The working assumption comes from the team's requirements specification v0.2 (section 5) and is implemented in the code listed below; before approval the planning agent (claude-code/claude-opus-5-5) checked that the assumption, the code and the tests agree. No teaching-staff confirmation is claimed. |
| Direct requirements | FR-030, FR-041, FR-048 |
| Related | FR-081, A-13 |

## Question

Are tickets tied to a route or zone?

### Alignment with the Original Project Brief (v1.0, 29 September 2026)

Checking pages 7–9 (*Technical Description* and *Application and Architecture*):
- **Explicitly required by the brief:** Ticket types may differ in their price, period of validity, conditions of use, or number of permitted journeys (`FR-030`, `FR-048`), and ticket validity may depend on the type of ticket, its current state, previous validations, and the time at which it is used (`FR-041`).
- **Not specified by the brief (team-derived choices):** Whether tickets are valid network-wide by default or bound to a specific route, line, or geographic zone, and whether route/stop restrictions are modelled through a zone hierarchy or optional per-type `terms` data (`allowed_stop_ids`). Those details come from Requirements Specification v0.2 (section 5, page 16, assumption A-08) and the team's implementation design.

## Decision

Tickets are **valid on the whole network** by default. A ticket type may restrict validity through data in its `terms` (today: `allowed_stop_ids`); no zone model is built. Restrictions are copied into the ticket's immutable terms snapshot at purchase (FR-081) and evaluated by the same validity rules as every other term (FR-048).

## Alternatives considered

- Approve with a change (would become a follow-up ticket): not chosen, because the working assumption is implemented, tested and consistent with the other decisions, and the delivery is due on 2026-12-11.
- Leave open: not chosen, because REL-01 would then report it as an unresolved assumption.

## Evidence in the repository

- `apps/ticketing-service/tickets/validity.py`: `allowed_stop_ids` is optional; absent means valid at every stop
- `docs/testing/fr-048-configurable-validity.md` and `apps/ticketing-service/tickets/tests/test_fr048_configurable_validity.py` (MET-40, PR pending merge)
- `.ai/sdd/specs/ticket-validation/requirements.md` (D-10)

## Consequences

- Zones or line-specific products would need a new terms key and evaluator rule (FR-048 lists this as code work).
- Because validation carries no line or trip (A-13), a per-line restriction cannot be enforced; a per-stop restriction can.
