# Local container environment (NFR-096)

`compose.yml` starts every component and every supporting service of MetroIsJustABus as containers: the four
Django backends with their API, relay, consumer and reconciler roles, the web app, payment-sim, one PostgreSQL per
owning service, RabbitMQ and Mailpit. validator-sim and disruption-sim are run on demand. Design and decisions:
[.ai/sdd/specs/containerisation/design.md](../../.ai/sdd/specs/containerisation/design.md). Evidence:
[docs/testing/nfr-096-containerisation.md](../../docs/testing/nfr-096-containerisation.md).

This is for local work and CI checks. The dev environment is the Swarm stack in [../stack/dev.yml](../stack/dev.yml).

## Requirements

Docker Engine with Compose v2.20 or later, bash and openssl. Ports 8000–8003, 8080, 8025 and 15672 free on
127.0.0.1.

## Start

Run from the repository root:

```bash
bash deploy/compose/init-local-secrets.sh
```

```bash
docker compose -f deploy/compose/compose.yml up -d --build --wait
```

The first command writes random throw-away credentials and a JWT key pair to `deploy/compose/.generated/`
(git- and docker-ignored; never commit or share it). `up` builds the images, waits for the databases and RabbitMQ
to be healthy, runs the migration jobs, then starts the roles and waits until they are running and healthy.

To start the images CI built for a commit instead of building locally:

```bash
METRO_REGISTRY=ghcr.io/<owner>/<repo> METRO_TAG=<git sha> docker compose -f deploy/compose/compose.yml pull
```

```bash
METRO_REGISTRY=ghcr.io/<owner>/<repo> METRO_TAG=<git sha> docker compose -f deploy/compose/compose.yml up -d --no-build --wait
```

## What runs where

| URL (this machine only) | Service |
|---|---|
| http://127.0.0.1:8080 | web (proxies `/api/core`, `/api/ticketing`, `/api/notifications`) |
| http://127.0.0.1:8001 | core-api |
| http://127.0.0.1:8000 | ticketing-api |
| http://127.0.0.1:8002 | notification-api |
| http://127.0.0.1:8003 | occupancy-api |
| http://127.0.0.1:8025 | Mailpit inbox (all e-mail ends here, A-06) |
| http://127.0.0.1:15672 | RabbitMQ management (user `metro`, password in `.generated/rabbitmq_password`) |

Databases, payment-sim and the AMQP port are not published; each database is only reachable from its owning
service's containers.

## Simulators

```bash
docker compose -f deploy/compose/compose.yml run --rm validator-sim validate --ticket-id <uuid> --validator-id <uuid>
```

```bash
docker compose -f deploy/compose/compose.yml run --rm disruption-sim run-scenario
```

disruption-sim logs in as a staff user (`DISRUPTION_SIM_STAFF_EMAIL`, default `disruption-sim@metro.local`, with
the password in `.generated/disruption_sim_staff_password`). That account must exist in core-backend first (A-02);
this environment does not create it.

## Stop, keep or delete data

```bash
docker compose -f deploy/compose/compose.yml down
```

`down` removes the containers and keeps the named volumes, so the next `up` starts with the same data. To delete
all data as well, add `-v`. After `init-local-secrets.sh --force` (new passwords) run `down -v` first: PostgreSQL and
RabbitMQ keep the password they were first started with.

## Verify

```bash
uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/deployment -q
```

```bash
uv run tests/system/run_containerised_environment.py --evidence /tmp/nfr096.json
```

The second command starts a separate, uniquely named copy of the environment, checks it and removes it with its
volumes. It needs the same free ports, so stop a running local environment first.
