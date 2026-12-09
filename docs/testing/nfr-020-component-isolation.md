# MET-96 / NFR-020: isolate component failures

Date: 2026-12-09. Branch `claude/cool-johnson-tgb7ed`, based on `6d37199`.
Spec: [requirements](../../.ai/sdd/specs/component-isolation/requirements.md),
[design](../../.ai/sdd/specs/component-isolation/design.md),
[tasks](../../.ai/sdd/specs/component-isolation/tasks.md),
[review](../../.ai/sdd/specs/component-isolation/review.md).

> NFR-020 (Must): a temporary failure of one component shall not make the whole system unavailable. If
> notifications are down, passengers shall still consult lines, stops and schedules and use unrelated functions.

## Decision

No product code change was needed. The architecture already isolates notification-service (principle 5):
core-backend and ticketing-service never call it synchronously, they hand changes to it through their outbox
and the durable `notification-service.events` queue, and the web ingress resolves the notification upstream per
request. This task adds the tests that prove it on a real deployment and guard it against regression.

## Tests

| Test | Kind | Command | Covers |
|---|---|---|---|
| [`tests/architecture/test_nfr020_failure_isolation.py`](../../tests/architecture/test_nfr020_failure_isolation.py) | static, 16 tests incl. negative controls | `uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/architecture/test_nfr020_failure_isolation.py -o pythonpath=tests/architecture -q` | ISO-02: no runtime reference to the notification host or route outside notification-service; no `depends_on` / environment link to it in `deploy/stack/dev.yml` or the system-test stack; nginx resolves the notification upstream at request time and maps its failure to `DEPENDENCY_UNAVAILABLE` |
| [`tests/system/run_component_isolation.py`](../../tests/system/run_component_isolation.py) ([logic](../../tests/system/component_isolation.py), [pytest entry](../../tests/system/tests/test_component_isolation.py)) | deployed, real containers | `uv run tests/system/run_component_isolation.py --evidence <new.json>` | ISO-01, ISO-02, ISO-03 |

The static guard runs in the `architecture` CI job and `scripts/ci-check.sh`; the deployed outage check runs in `deployed-contracts-isolation` (gated by `deployed-contracts`).

## Deployed scenario and observed result

Disposable MET-83 Docker Compose stack (`tests/system/distributed-architecture.compose.yml`): core-api,
ticketing-api + relay, notification-api + consumer, payment-sim, three PostgreSQL 17, RabbitMQ 4.3, web nginx.
All calls go through the passenger ingress (web). Evidence: [nfr-020-component-isolation.json](nfr-020-component-isolation.json).
Docker Engine 29.9.3, Compose 5.7.1. Run finished 2026-12-09T12:47:02Z, result `passed`.

1. The base MET-83 flow passed first (browser purchase, payment, AMQP, inbox, redelivery deduplication).
2. Seeded in core-backend: demo network (`seed_network`) and a published schedule for L1, trip `ISO-0800`.
3. Baseline with every service up: all six consultation calls 200; anonymous inbox 401; queue 0 messages, 1 consumer.
4. `docker compose stop notification-api notification-consumer`, both confirmed not running.
5. During the outage:

| Function | Result | Time |
|---|---|---|
| Lines, stops, line stops, stop lines | 200, body identical to baseline | 14–16 ms |
| Line schedule, stop departures (2026-06-08) | 200, body identical to baseline, trip `ISO-0800` present | 22–26 ms |
| Register new passenger / sign in | 201 / 200 | 66 / 88 ms |
| Ticket types / purchase (real payment simulator) / ticket list | 200 / 201 `COMPLETED` / 200, ticket listed | 14 / 27 / 16 ms |
| **Affected:** inbox, subscriptions, preferences | 502 with `error.code = DEPENDENCY_UNAVAILABLE` | 2 ms each |
| Purchase event | outbox `PUBLISHED`; queue 1 message, 0 consumers (retained) | – |

6. `docker compose start` both: inbox, subscriptions and preferences 200 again after 4.9 s; queue drained
   (0 messages, 1 consumer); the passenger's inbox holds exactly one notification, whose `eventId` is the
   purchase event published during the outage. Consultation still 200.

Timings are single observations on one machine, recorded and not asserted: NFR latency targets are open
(principle 11). The check fails if any call hangs longer than 15 s.

## Local CI gates (`bash scripts/ci-check.sh --allow-skip`)

Pass: ruff check and format, contracts (NFR-006), deployed-contracts guards (assertion, DATA-01, NFR-020),
commit trailers, bandit, makemigrations, and the tests of metro_common (11), disruption-sim (3), payment-sim
(43), core-backend (256), notification-service (179), ticketing-service (309) and occupancy-service (44).
Not verified locally: gitleaks (not installed) and Trivy (cannot download its database through the sandbox's
TLS interception). The occupancy suite ran by hand with the gate's settings, because Docker Hub rate-limited the
`rabbitmq:4` pull and the sandbox's Docker dropped `--rm` broker containers; it used a local `rabbitmq:4` tag of
`rabbitmq:4.3-management`. uv needed system certificates (user-level `native-tls`, outside the repository).
GitHub CI remains the authority for these gates.

## Limitations

- Only the notification boundary was disabled. Occupancy-service is not in the MET-83 stack, so its outage is
  not exercised here (MET-99 / NFR-023). Broker, database and host outages are out of scope (NFR-012, NFR-021,
  recovery procedure).
- The affected functions fail visibly (standard 502 error body). The web UI's stale-data banner (NFR-024) and
  any cached fallback for notification views were not checked.
- The evidence run was in a cloud sandbox whose network intercepts TLS and blocks Debian mirrors. To build
  the images there, a scratch copy of the repository (not committed) added the sandbox CA to the Python and
  Node builder stages and built the test-only `browser` stage from `mcr.microsoft.com/playwright:v1.65.2-noble`
  instead of `npx playwright install --with-deps`. The runner, compose file, application code and runtime
  stages were unchanged. The unmodified build runs in GitHub CI (`deployed-contracts`).
- Not run on the shared dev environment.
