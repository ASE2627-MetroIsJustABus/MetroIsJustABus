# Decision Record: Validation Input Context (`A-05`, `A-13`, `FR-040`)

- **Date:** 2026-12-03
- **Related Linear Issues:** `MET-32` (`FR-040`), `MET-158` (`A-05`), `MET-166` (`A-13`)
- **Status:** Recorded for `MET-32` implementation and verification

## Decision

1. **Fixed Entrance Validator (`A-05`):**
   - A validator is a fixed device located at a stop or station entrance.
   - It authenticates to `ticketing-service` as a non-human device caller (`ValidatorTokenAuthentication` via `Authorization: Bearer <token>`, never using `passenger` or `staff` human roles per `NFR-053`).
   - `simulators/validator-sim` exercises this contract over HTTP for automated tests and demonstrations.

2. **Entrance-Before-Boarding Payload (`A-13`, `FR-040`):**
   - `POST /api/ticketing/v1/validations` accepts:
     - `ticketId` (UUID, required)
     - `validatorId` (UUID, required)
     - `usedAt` (ISO-8601 UTC timestamp, required)
   - The server derives `stopId` from the active `Validator` record (`validator.stop_id`).
   - No `lineId` or `tripId` is required or accepted; tickets are valid across all lines, and per-line validation statistics are never inferred from validation requests.

3. **Contract Responses:**
   - **Valid active validator + known ticket:** `200 OK` with `result: "ACCEPTED"`, `reason: null`, derived `stopId`, `attemptId`, `usedAt`, and `decidedAt`.
   - **Valid active validator + unknown ticket:** `200 OK` with `result: "REJECTED"`, `reason: "UNKNOWN_TICKET"`, and derived `stopId` recorded on the `ValidationAttempt`.
   - **Unknown validator:** `404 Not Found` (`VALIDATOR_NOT_FOUND`), no attempt recorded.
   - **Inactive validator:** `422 Unprocessable Entity` (`VALIDATOR_INACTIVE`), no attempt recorded.
   - **Missing or malformed fields:** `400 Bad Request` (`VALIDATION_ERROR`).
   - **Missing or invalid device token:** `401 Unauthorized` (`NOT_AUTHENTICATED`).
