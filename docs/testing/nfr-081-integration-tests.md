# NFR-081: integration tests with real dependencies

NFR-081 (Must): "Automated integration tests shall verify each component with its real dependencies (database,
broker)."

MET-130, 2026-12-10, base `1f69ecc`.

**Versions:** the same images as [deploy/stack/dev.yml](../../deploy/stack/dev.yml): **`postgres:17`** and
**`rabbitmq:4.3-management`** (RabbitMQ 4.3), in PR CI, in `scripts/ci-check.sh` and in the post-merge
`integration-dev` runner. `tests/pipeline/test_nfr081_dependency_versions.py` fails if any of them drifts from dev.
Every container is throw-away and every secret is a dummy value.

## Inventory: real dependencies and where their tests run

| Component | Real dependencies | Integration tests (`@pytest.mark.integration`) |
|---|---|---|
| core-backend | own PostgreSQL; RabbitMQ publish (outbox relay, `metro.events`) | **before:** none. **now:** `outbox/tests/test_nfr081_integration.py` (5) |
| ticketing-service | own PostgreSQL; RabbitMQ publish (outbox relay); payment-sim over HTTP (purchase, reconciler) | 30 files, 182 tests; among them `outbox/tests/test_outbox_rabbitmq.py` (real broker) and `purchases/tests/test_reconciler_payment_sim.py` (real payment-sim) |
| notification-service | own PostgreSQL; RabbitMQ consume (and dead-letter publish) | 4 files, 5 tests: ordering, ticket-purchased, dead-letter recovery, and `test_purchase_relay_rabbitmq.py` (real ticketing relay → RabbitMQ → consumer, in separate processes) |
| occupancy-service | own PostgreSQL; RabbitMQ consume | 6 files (capacity, estimates, idempotency, ordering, dead letters, propagation) |
| payment-sim | own SQLite (its production store too) | runs on SQLite in every job; nothing else to integrate |

### Before (`origin/main` `1f69ecc`)

| Component | Unit tests run on | Integration tests in PR CI | Real broker in PR CI | Only post-merge (`integration-dev`, dev VM) |
|---|---|---|---|---|
| core-backend | SQLite (`config.test_settings`) | **none exist**; the job runs `-m "not integration and not system"` | no | not in `run-dev-integration.sh` |
| ticketing-service | PostgreSQL 17 | yes (inside `-m "not system"`) | **no**: the outbox relay test **skipped every run**; the payment-sim reconciler test **skipped** too | yes, with broker and payment-sim |
| notification-service | SQLite (`config.test_settings`) | 3 of 4 files (ordering, ticket-purchased, dead letters) | yes | `test_purchase_relay_rabbitmq.py` ran **only here** |
| occupancy-service | PostgreSQL 17 | yes (inside `-m "not system"`) | yes (`rabbitmq:4`) | yes |

### After (this change)

| Component | Unit tests (unchanged, with their coverage gates) | Integration step in PR CI (`test-<component>` job) | Backend | Skips |
|---|---|---|---|---|
| core-backend | 274 passed on SQLite | **new:** `-m integration` with `config.settings`, **5 passed** | PostgreSQL 17 + RabbitMQ 4.3 | **a skip fails the step** (`scripts/ci/junit_gate.py`) |
| ticketing-service | 357 passed, 1 skipped (the payment-sim test, before payment-sim starts) on PostgreSQL 17, **now with RabbitMQ 4.3**, so the relay test runs | **new:** `-m integration` after starting payment-sim, **182 passed** | PostgreSQL 17 + RabbitMQ 4.3 + payment-sim (HTTP) | a skip fails the step |
| notification-service | 191 passed on SQLite | existing 3-file step kept; **new:** every integration test, **5 passed**, including the cross-service relay test | PostgreSQL 17 + RabbitMQ 4.3 (+ a ticketing producer process on the same PostgreSQL) | a skip fails the step |
| occupancy-service | 81 passed (unit and integration together, as before) | unchanged | PostgreSQL 17 + RabbitMQ 4.3 | — |

The counts are from `bash scripts/ci-check.sh` on 2026-12-10 (Linux, Docker), after merging `origin/main` (`fcdb84a`)
and with `rabbitmq:4.3-management` (RabbitMQ 4.3.8) as the broker: every gate passed and the four JUnit gates reported
0 skipped (gitleaks was not installed locally; CI runs it). The first run, on `rabbitmq:4` (Windows, Docker 29.9.3,
base `1f69ecc`), gave the same integration counts.

## New tests (`@pytest.mark.integration`, `@pytest.mark.req("NFR-081")`)

`apps/core-backend/outbox/tests/test_nfr081_integration.py`, on real PostgreSQL and RabbitMQ:

| Test | What it proves |
|---|---|
| `test_relay_publishes_a_pending_event_to_rabbitmq_with_confirms` | A PENDING row is published with publisher confirms and mandatory routing. It reaches a bound queue with `message_id` = event id and persistent delivery. The row becomes PUBLISHED (attempts 1), and a second pass publishes nothing. |
| `test_unroutable_event_stays_pending_with_mandatory_routing` | An event no queue is bound to is returned by the broker and stays PENDING (attempts 1); it is never marked published. |
| `test_a_row_locked_by_another_transaction_is_skipped_not_waited_for` | `select_for_update(skip_locked=True)` on PostgreSQL: while another transaction holds the row, the relay skips it in well under 5 s, then publishes it once released |
| `test_postgresql_enforces_the_outbox_constraints` | The unique `event_id` and the status check constraint reject bad rows at the database |
| `test_unreachable_broker_fails_fast_with_a_clear_message` | With nothing listening at the broker port, `publish_outbox --once` fails with "RabbitMQ is unavailable; pending events stay PENDING" within the configured connection budget (attempts × (socket timeout + retry delay)), and the row stays PENDING |

**Missing dependencies fail; they don't skip.** If the database is not PostgreSQL or the broker is unreachable, these
tests fail with the reason, for example "RabbitMQ not reachable at 127.0.0.1:5672: …". Elsewhere, a skip is turned
into a failure by the JUnit gate.

**Already covered, so no new tests:**
- notification's redelivery deduplication through a real queue (`test_purchase_relay_rabbitmq.py` publishes the same
  event again: one inbox event, one notification, the queue empty);
- ticketing's relay with a real broker (`test_outbox_rabbitmq.py`).

Their gap was CI, which is now closed.

## Where it runs

| Where | What |
|---|---|
| **PR and push CI** (`.github/workflows/ci.yml`) | `test-core` gains `postgres:17` and `rabbitmq:4.3-management` service containers (health-checked; the broker as `gosu rabbitmq`). `test-ticketing` gains `rabbitmq:4.3-management` and starts payment-sim from source (gunicorn, as its image). `test-notification` already had both. Every `rabbitmq` service container (also `test-occupancy`) uses the dev image `rabbitmq:4.3-management`, no longer `rabbitmq:4`. Each runs `pytest -m integration --junitxml …` and `scripts/ci/junit_gate.py`. The unit steps and `--cov-fail-under=80` are unchanged. `build-images` already needs all `test-*` jobs, so nothing was added there. |
| **Locally** (`bash scripts/ci-check.sh`) | Mirrors CI. Gates `integration: core-backend`, `integration: notification-service` and `integration: ticketing-service` start throw-away `postgres:17` and `rabbitmq:4.3-management` containers (readiness probed with `docker exec --user rabbitmq`) and payment-sim from source (Django's dev server, because gunicorn does not run on Windows). They remove everything afterwards. |
| **Post-merge** (`integration-dev`, dev VM) | `scripts/ci/run-dev-integration.sh` for ticketing, notification and occupancy, with the payment-sim image of the commit; its `RABBITMQ_IMAGE` default is now the dev image `rabbitmq:4.3-management` (was `rabbitmq:4`) |

## Isolation from production

- **Throw-away dependencies:** every database and broker is created for the job or run and removed afterwards (GitHub
  service containers; `docker run --rm` plus the cleanup trap in `ci-check.sh`).
- **Loopback only:** ports are bound to `127.0.0.1`.
- **No real credentials:** credentials are literal dummy values (`ci-only-password`, generated throw-away JWT keys),
  and the broker uses non-guest dummy users (`metro_ci`, `notification_ci`), as MET-116 requires.
- **No shared environment is touched:** no dev or production host, secret or volume is involved.
- **Test databases:** Django creates `test_<db>` and drops it. The notification relay test's ticketing producer creates
  and drops its own randomly named database.

## Limitations

- **Unit suites stay on SQLite:**
  - core and notification still run their unit suites on SQLite, so PostgreSQL behaviour is covered only by their
    integration tests (core: the outbox; notification: the consumer paths).
  - Other core persistence (accounts, network, schedules, disruptions, audit) is not run on PostgreSQL in CI.
  - Moving the whole core suite to PostgreSQL is a larger change, not done here.
- **payment-sim from source:** the PR CI runs it from source with gunicorn, not the published image; the image is used
  post-merge on the dev VM.
- **Tag, not digest:** CI uses the same tag as dev (`rabbitmq:4.3-management`, `postgres:17`), not a digest, because
  dev.yml pins tags. A patch release under the tag can still differ between a CI run and the image dev pulled.
- **One overlap kept:** the notification job keeps its existing 3-file step (message-ordering evidence), which the new
  step also covers. It is about 5 s of duplicate time, kept so existing step names do not change.
- **Not measured:** how much time the new steps add in GitHub CI; they took 7–19 s each locally.
