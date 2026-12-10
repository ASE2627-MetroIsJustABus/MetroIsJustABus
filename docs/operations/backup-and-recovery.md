# Backup and recovery (NFR-027)

NFR-027 (Must): "Persistent data shall survive restart of any component, and backups with a documented restore
procedure shall exist for the production environment."

This page is the procedure. The exercise that tested it, with measured results and limitations:
[docs/testing/nfr-027-persistence-recovery.md](../testing/nfr-027-persistence-recovery.md).

The scripts are [`scripts/infra/backup-dev.sh`](../../scripts/infra/backup-dev.sh) and
[`scripts/infra/restore-dev.sh`](../../scripts/infra/restore-dev.sh). They work on:
- **the Swarm stacks**, with `--stack metro`. Dev is [`deploy/stack/dev.yml`](../../deploy/stack/dev.yml). Production
  is `dev.yml` plus [`prod.override.yml`](../../deploy/stack/prod.override.yml), deployed as stack `metro` on its own
  host; see [production-promotion.md](../deploy/production-promotion.md).
- **a local Compose project**, with `--project <name>`, for example `metro-local` for
  [`deploy/compose/compose.yml`](../../deploy/compose/compose.yml).

Run them on the host where the stack's containers run. Both stacks are single-node: `docker exec` only reaches
containers on the local node.

## What is stateful

Service names and volumes are the same in `dev.yml`, the production stack and `deploy/compose/compose.yml`.

| Component | Volume | Holds | Lost if the volume is lost | Recoverable from elsewhere |
|---|---|---|---|---|
| core-db (PostgreSQL 17) | `core-db-data` | Accounts and sessions, network, schedules, disruptions with their history (FR-095), staff audit, core outbox | Every account, the network and schedules, every disruption. Sessions only force a new login. | Nothing: core-backend owns this data. Restore from backup. Events already published remain in the consumers' databases. |
| ticketing-db | `ticketing-db-data` | Ticket types, purchases, tickets, validators, validation attempts, ticket state changes, ticketing outbox | Every purchase and ticket since the last backup, so passengers lose paid tickets | Partly. payment-sim still has the payment, keyed by the purchase id. notification-service still has the purchase confirmations. Neither can rebuild a ticket automatically; a lost ticket is restored from backup or re-issued by hand. |
| notification-db | `notification-db-data` | Subscriptions, preferences, inbox (`inbox_event` for deduplication), notification records | Subscriptions, preferences, the passenger inbox, the deduplication history | Only new events. An event re-delivered after the loss creates its notification again, because the deduplication history went with the volume. |
| occupancy-db | `occupancy-db-data` | Trip projections, capacities, boarding observations, estimates, staff audit log, `inbox_event` | Capacity configuration and its audit log, observations and estimates | Partly. Trip projections are re-synced from core by `occupancy-sync` (FR-050). Capacities, the audit log and past observations come only from backup. |
| payment-sim (SQLite) | `payment-sim-data` (`SIM_DB_PATH`) | Simulated payments and their idempotency keys | The record of simulated charges. A retry after the loss would be charged again. | The purchase rows in ticketing-db hold the amount and the payment reference. Restore from backup to keep idempotency. |
| rabbitmq (4.3) | `rabbitmq-data`, fixed `hostname: rabbitmq` | Definitions (vhost, user, permissions, exchanges, durable queues, bindings, policies) and persistent messages still waiting in durable queues | Definitions and any message not yet consumed | Definitions: the backup, or the services re-declare their exchanges and queues on start, and the user comes back from the secrets on first boot. Messages: producers keep each event in their outbox until it is published, but a message the broker already accepted and nobody consumed is lost. |
| mailpit (local stack only) | `mailpit-data` | Captured e-mail (A-06) | The local inbox for testing | Not business data; not backed up |

**Restarting or recreating keeps data.** Each database, the payment-sim file and RabbitMQ live on named volumes.
`docker service update --force`, `docker compose up --force-recreate` and `down` followed by `up` keep them. Only
`down -v`, `docker volume rm` or the loss of the host loses them.

RabbitMQ keeps its data across recreation only because its hostname is fixed: the node name, and with it the data
folder, comes from the hostname. **Keep `hostname: rabbitmq` in every stack file.**

## What a backup contains

`backup-dev.sh` writes one folder `<out>/<UTC timestamp>/` (mode 700, files 600):

| File | How it is made |
|---|---|
| `core-db.dump`, `ticketing-db.dump`, `notification-db.dump`, `occupancy-db.dump` | `pg_dump -Fc --no-owner --no-privileges`, run inside each database container |
| `payment-sim.sqlite3` | A consistent online copy through the SQLite backup API, inside the payment-sim container |
| `rabbitmq-definitions.json` | `rabbitmqctl export_definitions`. Definitions only; queued messages are **not** included. |
| `SHA256SUMS`, `manifest.json` | A checksum per file; size, user row count and tool versions per service; the time taken |

**Credentials never leave the containers.** Each database password is read inside its database container, from the
file named by its own `POSTGRES_PASSWORD_FILE`. No password is printed or written.

**The folder is still sensitive.** It holds personal data (accounts, e-mail addresses) and RabbitMQ password hashes.
Store it as you would the database itself.

## Schedule (recommendation)

Production gets the same procedure; the schedule below is a recommendation and is not set up yet.

- **Nightly** full backup, for example 02:00 UTC from the host's cron:

  ```bash
  bash /opt/metro/scripts/infra/backup-dev.sh --stack metro --out /var/backups/metro
  ```

  With nightly backups, up to about 24 hours of data can be lost (RPO). If that is too much, run it more often:
  in the exercise, backing up all six components took 16.6 s, with small amounts of data.
- **Also before every deploy that runs migrations** and before any manual data repair.
- **Copy each folder off the host** after it is written, because a backup on the same disk does not survive the
  loss of the host. The destination is not decided; see the limitations in the testing document.
- **Retention:** [A-09](../../.ai/steering/decisions/A-09-history-retention.md) sets a 30-day window from
  backup creation for local and off-host copies. The backup script does not enforce this window. Record
  the backup creation time and expiry for both locations when putting the policy into operation.

## Restore

Run `--dry-run` first. It checks the checksums, finds the containers, and checks that each target database is
empty, without changing anything.

A-09 requires completed account deletions to be reconciled before restored data is exposed or delivery resumes.
The current restore script does not perform that reconciliation. A restore that could reintroduce deleted data
must stay isolated until the affected records have been reconciled.

`restore-dev.sh` refuses (exit 3) to write into a database that holds user rows unless `--force` is given. With
`--force`, the database's objects are dropped and replaced by the backup's.

### One service (example: ticketing-db lost)

1. **Stop the service's application roles,** so nothing writes during the restore.

   Swarm:

   ```bash
   for s in ticketing-service ticketing-relay ticketing-reconciler; do docker service scale metro_$s=0; done
   ```

   Compose:

   ```bash
   docker compose -f deploy/compose/compose.yml stop ticketing-api ticketing-relay ticketing-reconciler
   ```

2. **Make sure the database container runs.** If the volume is gone, starting the service gives an empty
   database: `docker service update --force metro_ticketing-db`, or `docker compose ... up -d ticketing-db`.

3. **Check, then restore:**

   ```bash
   bash scripts/infra/restore-dev.sh --stack metro --from /var/backups/metro/<stamp> --only ticketing-db --dry-run
   ```

   ```bash
   bash scripts/infra/restore-dev.sh --stack metro --from /var/backups/metro/<stamp> --only ticketing-db
   ```

   If the database is not empty and must be replaced, add `--force` (this loses everything written since the
   backup).

4. **Start the roles again.** Swarm: scale them back to 1. Compose: `up -d --wait`. The ticketing migration step
   then has nothing left to apply.

5. **Verify** (see below).

payment-sim works the same way with `--only payment-sim`. Its restore copies the backup over the live file through
the SQLite backup API while the container runs. Stop the ticketing roles first, so no payment is taken during the
restore.

### Everything (host lost)

1. Set up the host and the stack as in [dev-host-setup.md](../deploy/dev-host-setup.md); for production see
   [production-promotion.md](../deploy/production-promotion.md). The volumes start empty.
2. Scale every application role to 0, so that only the databases, payment-sim and RabbitMQ run.
3. Restore everything:

   ```bash
   bash scripts/infra/restore-dev.sh --stack metro --from <stamp folder>
   ```

   payment-sim must be running for its restore. If it does not start on an empty volume, start it once so that its
   migration creates the file, then restore.
4. Scale the roles back up and run the migration steps of the deploy job. They only apply migrations newer than the
   backup.

## Verify after a restore

- `restore-dev.sh` prints the user row count per service; compare it with `manifest.json` of the backup.
- `bash scripts/deploy/check-dev-environment.sh`, or `/health/ready` of each service: every role is ready.
- Read one known record through the API, for example a recent ticket (`GET /api/ticketing/v1/tickets/{id}`) with
  its `validationHistory`.
- No backlog: every queue has `messages` at 0 or falling (`rabbitmqctl list_queues name messages`), and the
  ticketing and core outboxes have no `PENDING` or `FAILED` rows piling up.
- No duplicate notification: the passenger inbox has the same number of items as before the incident.

## What can be lost between backups, and what limits it

Restoring a backup returns a service to the moment of the backup. Anything written after that is lost in the
restored service, while the other services keep it. The safeguards already in the system limit the damage:

- **Outbox (NFR-021).** ticketing and core write each event in the same transaction as the change and publish it
  later.
  - Restored rows marked `PUBLISHED` are not sent again, so there is no duplicate.
  - Rows still `PENDING` at backup time are sent after the restore. Consumers deduplicate them through
    `inbox_event`.
- **Inbox deduplication.** notification-service and occupancy-service ignore an event whose id they already
  processed. If notification-db or occupancy-db itself is restored, events between the backup and the restore are
  not re-delivered, so their notifications or observations are missing.
- **Purchase reconciler (FR-033, NFR-015).** `ticketing-reconciler` completes purchases left `PENDING`, by replaying
  the payment with the same idempotency key.
  - With payment-sim restored as well, the payment is taken once.
  - If only ticketing is restored, a purchase made after the backup exists in payment-sim and in the passenger's
    notifications but not in ticketing. That needs a manual fix: compare payment-sim payments after the backup time
    with ticketing purchases.
- **Projections.** occupancy trip projections are rebuilt from core by `occupancy-sync`.
- **Restore related services from the same backup** (ticketing-db and payment-sim; core-db and notification-db
  subscriptions) when possible, so that their data agrees.
