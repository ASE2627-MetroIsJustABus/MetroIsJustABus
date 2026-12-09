# MET-86 / NFR-004: explicit interfaces and private data

Date: 2026-12-08. Branch `MET-86-private-data`; starting HEAD and inspected
`origin/main`: `7c351bdf10b486d963fa78dfb3610bc1d16b006b`. The supplied worktree
was clean. No branch switch, new worktree, commit, stage, push, author change,
tracker update or shared-dev/prod operation was performed.

## Decision and scope

The original course architecture asks for explicit component interfaces. The
team's NFR-004/principle 4 makes private database ownership an explicit constraint:
runtime components may not read/write another owner's database. Separate
PostgreSQL instances are the adopted implementation, not a universal requirement
for physically separate database servers. A shared server can enforce ownership
through separate databases/roles; these tests inspect the actual chosen setup.

Reuse the [component design](../../.ai/sdd/specs/component-boundaries/design.md),
[entity ownership model](../../.ai/sdd/specs/domain-data-ownership/design.md),
[machine-readable map](../architecture/entity-ownership.json),
[service authentication design](../../.ai/sdd/specs/service-auth/design.md),
and [MET-86 tasks](../../.ai/sdd/specs/private-interfaces/tasks.md).
Historical design documents describe some capabilities as planned; the source
inventory below distinguishes current implementation from those older statements.
A-04 simulation and A-06 channels are approved. Other proposed ADRs are not
approved by this task, and no occupancy attribution/role/calendar decision is made.

## Owner → data → store → runtime roles

| Owner | Authoritative data | Owning store | Authorised roles / status |
|---|---|---|---|
| core-backend | Users/profiles/roles/sessions; network, stops, schedules, trips, disruptions; own outbox | core PostgreSQL | Core API and core outbox relay; management/migration/fixture commands operate within core |
| ticketing-service | Ticket types, purchases, tickets/immutable terms, validators, attempts/history; own outbox | ticketing PostgreSQL | Ticketing API, relay, purchase reconciler and owner management/migrations; reconciler is implemented but not a service in current dev/local definitions |
| notification-service | Subscriptions, preferences/history, processed-event inbox, notification/delivery records and passenger inbox | notification PostgreSQL | Notification API and event consumer; own management/migrations |
| occupancy-service | Capacity, boarding observations/attributions, estimates/weights and local core-trip projections; own inbox | occupancy PostgreSQL configuration | Occupancy API, consume_occupancy_events, sync_trip_projections, refresh_historical_demand_weights and own migrations; implemented source, absent from the audited dev/local stack definitions |
| payment-sim | Synthetic payment identity/outcome, request and charge counters | Own SIM_DB_PATH SQLite file, private payment data volume | Payment simulator API and own migrations; ticketing reaches its HTTP interface |
| web | UI and allowed client cache, no authoritative domain database | None | Static nginx frontend; proxies backend APIs; no DB client dependency found in package/source/config audit |
| validator-sim / disruption-sim | Stimulus/scenario state, not backend records | No backend datastore credentials | Explicit HTTP clients; validator uses service token, disruption simulator preserves its implemented staff-JWT interface |

Workers sharing their owning API's database are not cross-component accesses.
Core UUIDs on tickets/subscriptions and core schedule projections in occupancy
are references/copies, not permission for foreign keys or direct core DB queries.
The shared metro_common package has event models, correlation/logging/auth plumbing
and a DATA-01 test adapter. That adapter uses the calling Django app registry for
owner-local fixture seeding; it is test/operator plumbing, not shared domain models
or a cross-owner runtime database authority.

## Caller → provider/consumer → interface → contract

| Path | Actual interface | Contract / source |
|---|---|---|
| Web → core | Auth/network/schedules/disruptions REST through nginx | Core API serializers/views and web clients; no committed core OpenAPI artifact exists in this checkout, an interface documentation limitation |
| Web → ticketing | Ticket types, purchases/status, tickets and staff REST | [ticketing OpenAPI v1](../../contracts/openapi/ticketing.v1.json) |
| Web → notification | Subscriptions/preferences/inbox REST | Notification API serializers/views and web clients; no committed notification OpenAPI artifact exists here |
| Validator → ticketing | Authenticated POST /api/ticketing/v1/validations | Ticketing OpenAPI v1; validator_sim/client.py |
| Disruption simulator → core | Staff-authenticated disruption POST | Core disruption serializers/views; disruption_sim/client.py |
| Ticketing API/reconciler → payment-sim | POST /api/payment-sim/v1/payments; stable purchase identity | [payment-sim OpenAPI v1](../../contracts/openapi/payment-sim.v1.json); purchases/clients.py and common/http.py |
| Core → notification | Persistent outbox/AMQP core events | metro_common/events/core.py typed v1 envelopes; notifications/events/handler.py; not every core event has a standalone committed JSON Schema |
| Ticketing → notification | TicketPurchased v1, ticketing.ticket.purchased, metro.events | [schema](../../contracts/events/ticket-purchased.v1.schema.json), [AsyncAPI](../../contracts/events/ticketing.asyncapi.v1.json), atomic consumer inbox |
| Ticketing → occupancy | TicketValidated v1, ticketing.ticket.validated | [schema](../../contracts/events/ticket-validated.v1.schema.json), AsyncAPI and occupancy consumer bindings |
| Core → occupancy | Core trip/schedule AMQP plus HTTP projection bootstrap/refresh | occupancy/events/consumer.py and occupancy/clients.py; own projections, no core-model import |
| Notification → email | Current default adapter logs, no SMTP send performed by this task | A-06 external channel remains an implementation limitation; no SMTP guarantee is inferred |

No new API/event, model, migration or shared business library is introduced.
Missing generated core/notification OpenAPI artifacts do not turn their existing
documented serializers/routes into database interfaces; wire-artifact completeness
is retained as a limitation, not silently reported as complete contract coverage.

## Shared infrastructure and configuration audit

Parsed [dev Swarm](../../deploy/stack/dev.yml) and
[isolated Compose](../../tests/system/distributed-architecture.compose.yml) roles:
one configured default DB alias per backend, owner-specific POSTGRES_HOST/name/user,
password source and DB volumes. Secret *resource names/mount targets* are inspected;
existing secret files, private keys and dotenv values are never read.
The duplicated ticketing deployment-migration command in ci.yml mounts ticketing's
DB credential, core's public JWT verification key and the payment service token;
these latter two enable explicit interfaces, not foreign database authentication.

No cross-owner direct model/handler import, extra DB alias, raw driver connection,
cross-owner ORM FK, foreign DB credential or private DB volume sharing was found
in the audited source/configuration. Runtime application code was unchanged.
Same names such as common/outbox are separate local packages; imports are evaluated
against each owner's package set, not rejected merely for matching a directory name.

The local broker, shared application bootstrap key, JWT public verification key,
payment service token, network, host, ingress and observability infrastructure are
shared technical resources. None supplies another owner's DB password or authority
over its business records. Broker accounts/vhosts govern message transport, not
PostgreSQL table ownership. An operator can inspect all stores, and test orchestration
can start owner-local management commands; neither is a runtime cross-owner call.

## Added enforcement and negative controls

[NFR-004 tests](../../tests/architecture/test_nfr004_private_interfaces.py) extend
the existing NFR-032 pytest/AST/PyYAML suite and ownership map:

- Production Python scan covers all five mapped owning components, the validator
  and disruption simulators, and shared metro_common. Test/migration/secret paths
  are distinguished from runtime source. It checks foreign imports (including
  prefixed and literal dynamic imports), direct driver calls, extra DB aliases,
  named foreign connection use and FK targets.
- Parsed deployment validation compares owner identities, DB host/name/user and
  password mount sources; it rejects foreign DB secrets even if unused, plus foreign
  PostgreSQL/SQLite data-volume mounts. Shared non-database resources remain allowed.
- Temporary source/YAML inputs test foreign model/domain imports, alternate DB
  connections/driver aliases/FKs, foreign host/password mapping, an unused foreign
  DB secret and a foreign data volume. No invalid production file is left behind.
- Positive controls permit same-owner models/default alias, actual worker sharing
  and equivalent long-form secret mounts. Tests use NFR-004 markers.

These are repeatable repository architecture checks, not a proof against computed
DSNs, obfuscated/dynamic Python, every raw SQL string, browser JavaScript changes,
runtime overrides or a compromised operator/host. The existing CI/local gate does
not automatically select tests/architecture; the focused command below is required.
No unrelated pipeline refactor was added solely to change that selection.

## Actual local deployment

Command (observed **exit 0**, first run):

```sh
uv run tests/system/run_private_interfaces.py --evidence docs/testing/nfr-004-local.json
```

The [semantic result](nfr-004-local.json) and
[exact environment commands/exit codes](nfr-004-local-environment.json) record one
generated project, `data01-d8757ef4c613`. Existing setup/fixture callback builds
only core/ticketing/notification/payment images, applies migrations and starts the
real consumer. No browser, occupancy build or previous full-stack ticket runner
was executed. Backend HTTP host ports are dynamic and bound to 127.0.0.1.

| Observation | Actual result |
|---|---|
| Normal owner access | current_database/current_user returned core/core, ticketing/ticketing, notification/notification; each has only default alias |
| Ticketing → notification DB | TCP reachable; using only ticketing's existing settings credentials, server rejected with `password authentication failed for user "ticketing"` |
| Notification → ticketing DB | TCP reachable; using only notification's existing credentials, server rejected with `password authentication failed for user "notification"` |
| Denial precision | Both receiving DBs had passed their own positive query; denial is PostgreSQL authentication, not timeout, stopped DB or missing driver. psycopg provided no SQLSTATE for these connection errors, recorded as unknown |
| Real HTTP business effect | Authenticated purchase HTTP 201 COMPLETED, real payment-sim HTTP approval and one simulated charge |
| Event boundary | Real relay marked TicketPurchased v1 PUBLISHED; routing key ticketing.ticket.purchased; actual consumer/inbox API HTTP 200 returned one confirmation for the issued ticket and identical eventId |
| Cleanup | Existing owned cleanup command exited 0; resource audit recorded separately below |

No foreign password was passed to an application to conduct a negative test.
Authentication, not network segmentation, enforced these two examples on the
shared local bridge. Owner credentials are generated independently. Per-instance
bootstrap roles have broad rights within their own DB instance; this does not
prove resistance to leaked credentials, a compromised host or admin access.
Occupancy, web/simulator runtime paths, reconciliation and every ordered service
pair were not exercised here; their source/configuration was inspected as stated.
Dev lacks occupancy/web/broker/worker deployment coverage; shared dev/prod was not
accessed. A-03 remains proposed in its ADR; no attribution result is claimed.

## Focused regression and remaining checks

```sh
uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/architecture -q
```

Initial guards/regression: 20 passed. After additional alias/FK/long-mount controls:
**24 passed**, exit 0. No application code was changed, so unrelated backend suites
and browser scenarios were not repeated. The real business path above supplies the
relevant application regression. One unused test import found by Ruff was removed.

`bash scripts/ci-check.sh` ran once with pinned Gitleaks via GITLEAKS and returned **exit 0**:

```text
=== Summary (base origin/main)
lint: ruff check                   PASS        1s
lint: ruff format --check          PASS        0s
contracts (NFR-006)                PASS       57s
deployed-contracts: assertion guards PASS        2s
deployed-contracts: DATA-01 guards PASS        3s
commit trailers (NFR-110..114)     PASS        0s
secret scan (gitleaks)             PASS        3s
security: bandit                   PASS       15s
security: Trivy (docker)           PASS       19s
All gates passed. Full-stack Compose deployed-contracts, build-image and deploy run only in GitHub CI.
```

This included six existing contract drift checks, 18 event validation cases,
four HTTP contract cases, both producer schema probes, AsyncAPI validation,
four assertion and four DATA-01 reset guards. Trivy 0.77.0 found no HIGH/CRITICAL
lockfile vulnerabilities; Bandit 1.9.4 passed its configured threshold. No gate
was skipped. No unrelated backend suite was selected. No CI workflow or
application code changed; hosted GitHub CI/deployment was not run.

Gitleaks 8.30.1 matches CI. The Windows archive was SHA-256 verified against
`d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e`.
Command: `gitleaks git --redact --log-opts='--no-merges origin/main..HEAD' .`.
The range contains zero commits because this task remains uncommitted; exit 0
is not represented as scanning working changes. Complete changed/new files were
separately copied to a temporary path-preserving snapshot and scanned with
`gitleaks dir --redact --config <repo>/.gitleaks.toml .`: exit 0, no findings.
A default-rules-only scan (without repository evidence exceptions) also passed.
No allowlist or rule changed. Final scans were repeated after finishing the report.

[Cleanup audit](nfr-004-cleanup.json): no containers, networks, volumes or task
image tags remain under data01-d8757ef4c613. Runtime credentials were generated
outside the checkout and removed by the runner. No existing credential or private
key file was read. Git whitespace checking passed.


## Acceptance and readiness

| Criterion | Evidence / status |
|---|---|
| 1: documented APIs/messages/events | Interface matrix links implementation and existing contracts; actual payment HTTP and TicketPurchased AMQP/inbox passed; generated contract gaps explicitly listed |
| 2: no direct cross-owner DB access in architecture/configuration | Parsed existing and added guards pass; representative mutations are rejected; private credential/volume mappings inspected in both committed deployments |
| 3: inspect deployed paths and explain shared infrastructure/team constraint | Three owner positives, two real authentication denials, one actual HTTP/event business flow; shared transport/host/keys distinguished from foreign DB authority |

Ready for human review for this audited scope; all final checks above passed.
No universal runtime-isolation, shared-dev deployment, human approval or completion
of other product requirements is claimed. Human direction and submission control
are observed; human code intervention/review/effort are unknown.

## Exact change inventory

Tracked `git diff --stat` (new files listed separately):

```text
 docs/ai-evidence/log.csv | 1 +
 1 file changed, 1 insertion(+)
```

New files:

- `.ai/sdd/specs/private-interfaces/design.md`
- `.ai/sdd/specs/private-interfaces/requirements.md`
- `.ai/sdd/specs/private-interfaces/review.md`
- `.ai/sdd/specs/private-interfaces/tasks.md`
- `docs/testing/nfr-004-cleanup.json`
- `docs/testing/nfr-004-local-environment.json`
- `docs/testing/nfr-004-local.json`
- `docs/testing/nfr-004-private-interfaces.md`
- `tests/architecture/test_nfr004_private_interfaces.py`
- `tests/system/run_private_interfaces.py`
- `tests/system/tests/test_private_interfaces.py`
