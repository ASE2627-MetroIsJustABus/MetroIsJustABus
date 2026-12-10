## Deployment record (NFR-094)

- Environment: `local-met83` (compose project met83-d215cc30a16e)
- Recorded: 2026-12-10T03:01:05Z
- CI run: unknown (unknown)

| Service | Image | Digest | Revision label | /health/version revision | Build run |
|---|---|---|---|---|---|
| core-api | `met83/core:e4be53121951-met83-d215cc30a16e` | `f31f3b7abc9e` | `e4be53121951` | `e4be53121951` | unknown |
| core-db | `postgres:17` | `97fb53376be3` | `-` | `-` | - |
| core-relay | `met83/core:e4be53121951-met83-d215cc30a16e` | `f31f3b7abc9e` | `e4be53121951` | `-` | - |
| notification-api | `met83/notification:e4be53121951-met83-d215cc30a16e` | `fa9db0ab5d49` | `e4be53121951` | `e4be53121951` | unknown |
| notification-consumer | `met83/notification:e4be53121951-met83-d215cc30a16e` | `fa9db0ab5d49` | `e4be53121951` | `-` | - |
| notification-db | `postgres:17` | `97fb53376be3` | `-` | `-` | - |
| payment-sim | `met83/payment:e4be53121951-met83-d215cc30a16e` | `e5c3f9781530` | `e4be53121951` | `e4be53121951` | unknown |
| rabbitmq | `rabbitmq:4.3-management` | `188a8aa3939d` | `-` | `-` | - |
| relay | `met83/ticketing:e4be53121951-met83-d215cc30a16e` | `ff3af2ec427c` | `e4be53121951` | `-` | - |
| ticketing-api | `met83/ticketing:e4be53121951-met83-d215cc30a16e` | `ff3af2ec427c` | `e4be53121951` | `e4be53121951` | unknown |
| ticketing-db | `postgres:17` | `97fb53376be3` | `-` | `-` | - |
| web | `met83/web:e4be53121951-met83-d215cc30a16e` | `c390e9a371a3` | `e4be53121951` | `e4be53121951` | unknown |
