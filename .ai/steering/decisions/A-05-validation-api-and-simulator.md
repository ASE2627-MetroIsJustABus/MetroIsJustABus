# ADR A-05 - Validation API and fixed-device simulator

| Field | Record |
| --- | --- |
| Linear issue | [MET-158 - Confirm the validation API and fixed-device simulator](https://linear.app/metroisjustabus-ase/issue/MET-158) |
| Status | Approved as implemented (working assumption confirmed) |
| Record date | 2026-12-10 |
| Approval | Approved by team member Lostirsan on 2026-12-10. The working assumption comes from the team's requirements specification v0.2 (section 5) and is implemented in the code listed below; before approval the planning agent (claude-code/claude-opus-5-5) checked that the assumption, the code and the tests agree. No teaching-staff confirmation is claimed. |
| Direct requirements | FR-040, FR-041, FR-042, FR-045 |
| Related | NFR-041, NFR-050, NFR-053, A-13 |

## Question

What performs validation (a fixed device, a driver app, a QR scan)?

### Alignment with the Original Project Brief (v1.0, 29 September 2026)

Checking pages 7–9 (*Technical Description* and *Application and Architecture*):
- **Explicitly required by the brief:** Tickets must be validated when used (`FR-040`–`FR-043`), MetroIsJustABus must determine whether a ticket is valid for the attempted use and record successful validations, communication failures must be handled without unintended effects such as recording the same validation multiple times (`FR-045`), and interfaces between components must be explicit with retries and duplicates handled.
- **Not specified by the brief (team-derived choices):** What performs validation (whether a fixed entrance device, a driver app, or a QR scan), the HTTP validation endpoint and payload (`POST /api/ticketing/v1/validations` with `ticketId`, `validatorId`, `usedAt`), per-device bearer-token authentication (`NFR-053`), deriving the stop from the registered validator record, and providing a validator simulator (`simulators/validator-sim`) for tests and demos. Those details come from Requirements Specification v0.2 (section 5, page 16, assumption A-05) and the team's implementation design.

## Decision

A validator is a **fixed device at the stop or station entrance**. It calls `POST /api/ticketing/v1/validations` with the ticket id, its own validator id and its device time, authenticated as a validator device (bearer token per device, NFR-053). The system provides this API and a **validator simulator** (`simulators/validator-sim`) for tests, load runs and the demo. No driver app or QR-scanning client is built in this release.

## Alternatives considered

- Approve with a change (would become a follow-up ticket): not chosen, because the working assumption is implemented, tested and consistent with the other decisions, and the delivery is due on 2026-12-11.
- Leave open: not chosen, because REL-01 would then report it as an unresolved assumption.

## Evidence in the repository

- `apps/ticketing-service/tickets/api/serializers.py`: `ValidationRequestSerializer` (ticketId, validatorId, usedAt)
- `apps/ticketing-service/common/permissions.py`: `IsValidatorDevice` (only validator-device principals may validate)
- `simulators/validator-sim/`: CLI, client, scenarios and benchmark; tests in `simulators/validator-sim/tests/`
- `.ai/sdd/specs/ticket-validation/` (requirements, design, review)

## Consequences

- The validator's stop is derived from its registered validator record, not sent by the device.
- A real device or QR client would only need to call the same API; no server change is implied.
- Performance targets (NFR-041) are measured with validator-sim, not with real hardware.
