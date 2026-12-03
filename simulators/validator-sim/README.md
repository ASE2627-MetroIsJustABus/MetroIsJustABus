# Validator Simulator (`FR-040`, `A-05`, `A-13`)

Simulates a fixed entrance validator device at a stop or station entrance calling `ticketing-service` (`POST /api/ticketing/v1/validations`) before boarding.

Requests carry `ticketId`, `validatorId`, and `usedAt` only — no `lineId` or `tripId` is sent or required (`A-13`).

## CLI Usage

```bash
validator-sim validate --ticket-id <uuid> --validator-id <uuid>
validator-sim run-scenario --ticket-id <uuid> --validator-id <uuid>
```
