# FR-093 · Propagate Disruption Changes to Information and Notifications (MET-73)

## Implementation Summary

- **Staff disruption mutations (`core-backend`):** `register_disruption`, `update_disruption`, `extend_disruption`, and `close_disruption` in [disruptions/services.py](../../apps/core-backend/disruptions/services.py) update `Disruption`/`DisruptionScope`, append `DisruptionChange` audit records, and enqueue `OutboxEvent` records (`DisruptionCreated`, `DisruptionUpdated`, `DisruptionClosed`, plus impacted `TripDelayed`/`TripCancelled`/`TripDiverted`/`TripRestored`) inside `transaction.atomic()`.
- **Passenger views (`FR-010` to `FR-013`):** Public consultation endpoints in [network/selectors.py](../../apps/core-backend/network/selectors.py), [disruptions/selectors.py](../../apps/core-backend/disruptions/selectors.py), and [schedules/selectors.py](../../apps/core-backend/schedules/selectors.py) resolve active/planned disruptions and trip operational states dynamically per query, reflecting registrations/updates/extensions immediately and restoring normal state when closed.
- **RabbitMQ outbox relay (`core-backend`):** [outbox/publisher.py](../../apps/core-backend/outbox/publisher.py) (`OutboxPublisher`) and `manage.py publish_outbox` publish `PENDING` outbox rows to the durable `metro.events` topic exchange using persistent messages, publisher confirms, and `mandatory=True`, marking rows `PUBLISHED` only on broker confirmation and leaving failed/unroutable rows `PENDING` for retry with `eventId` preserved.
- **Notification consumer (`FR-063`):** [notifications/events/consumer.py](../../apps/notification-service/notifications/events/consumer.py) binds `core.#` on `metro.events`, deduplicates via `inbox_event`, expands entity hierarchies, evaluates preferences, and records `notification_records` + `inbox_notifications`.

## Traced Disruption Lifecycle (`create → update → extend → close`)

| Staff Action (HTTP) | Correlation ID | Outbox / AMQP Events (`metro.events`) | Passenger Views (`FR-010`–`FR-013`) | Subscriber Notifications (`FR-063`) |
|---|---|---|---|---|
| `POST /api/core/v1/staff/disruptions` (`DELAY`, `10m`) | `corr-fr093-create` | `core.disruption.created` (`DisruptionCreated` v1), `core.trip.delayed` (`TripDelayed` v1) | Line/stop/disruption lists include active disruption; schedule & departures show `DELAYED`, `delayMinutes=10`, shifted `expectedDepartureTime` | Line/stop disruption subscribers + trip delay subscribers notified; unrelated line excluded |
| `PATCH /api/core/v1/staff/disruptions/{id}` (`25m`, updated title) | `corr-fr093-update` | `core.disruption.updated` (`DisruptionUpdated` v2), `core.trip.delayed` (`TripDelayed` v2) | Updated title, `delayMinutes=25`, and +25m `expectedDepartureTime` across FR-010–FR-013 views | Line/stop & trip subscribers receive update notifications |
| `POST /api/core/v1/staff/disruptions/{id}/extend` (`+3h`) | `corr-fr093-extend` | `core.disruption.updated` (`DisruptionUpdated` v3), `core.trip.delayed` (`TripDelayed` v3) | Extended `effectiveTo` reflected across active views (`version=3`) | Line/stop & trip subscribers receive extension notifications |
| `POST /api/core/v1/staff/disruptions/{id}/close` | `corr-fr093-close` | `core.disruption.closed` (`DisruptionClosed` v4), `core.trip.restored` (`TripRestored` v4) | Removed from `/lines`, `/lines/{id}/stops`, default `/disruptions`; schedule & departures restore `ON_TIME` and planned `expectedDepartureTime` | Line/stop subscribers receive closure notice (`DisruptionClosed`); trip subscribers receive `TripRestored` |

## Automated Tests

- [apps/core-backend/disruptions/tests/test_fr093_propagation.py](../../apps/core-backend/disruptions/tests/test_fr093_propagation.py) (`@pytest.mark.req("FR-093")`)
- [apps/core-backend/outbox/tests/test_outbox_publisher.py](../../apps/core-backend/outbox/tests/test_outbox_publisher.py) (`@pytest.mark.req("FR-064", "FR-093")`)
- [apps/notification-service/notifications/tests/test_fr093_disruption_propagation.py](../../apps/notification-service/notifications/tests/test_fr093_disruption_propagation.py) (`@pytest.mark.req("FR-093", "FR-063")`)

## Observed Results & Unresolved Limitations

- `core-backend` unit/API/outbox tests, `ruff`, `mypy`, and `spectacular` validation pass locally after the final edit using injected AMQP channel doubles (`apps/core-backend/.venv`).
- `apps/notification-service` tests require `uv` / `notification-service` dependencies (`pika`) which are absent in the local sandbox environment and execute in CI (`test-notification`).
- Live multi-container RabbitMQ stack wiring in `deploy/stack/dev.yml` (broker service + `publish_outbox` / `consume_events` worker containers) remains deferred outside `MET-73`.
