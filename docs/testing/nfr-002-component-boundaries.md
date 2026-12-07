# MET-84 / NFR-002 — application roles and independent deployment

Requirement: “The system shall include at least: a passenger-facing web
application; a core backend for the main domain; one or more independently
deployable supporting backend services; and a notification capability behind an
independent application boundary.”

The implementation was already present in MET-83. This task adds focused
verification of core main-domain behaviour and independent ticketing deployment,
plus this traceability report. No new business feature, service or deployment
platform is introduced. Human review and shared-dev execution are not claimed.

## Baseline and scope

After fetching origin on 2026-12-07, `origin/main` remained `49fc74e` and lacked
MET-83. Branch `codex/MET-84-component-boundaries` therefore starts from
`origin/feat/MET-83-distributed-architecture` (`ab5f37e`), which includes
MET-30 (`b728740`, `cbfceda`) and MET-137 migrations (`40bf23f`). Those dependency
commits remain unmerged into main; no merge or cherry-pick was performed.

The original checkout had an unrelated untracked file. It was left unread and
untouched; this work uses the isolated worktree
`.worktrees/MET-84-component-boundaries`. No staging, commit, push, PR or issue
status change was performed.

The supplied acceptance criteria are environment-neutral. The real local
container deployment is evidence for NFR-002; it is not evidence that shared
dev was deployed. Neither seven separately deployed products, multiple hosts
nor complete implementation of every business capability is required here.

## Required role → implementation → deployment → interface

| Required role | Actual responsibility/source | Build/runtime/deployment unit | Interface and owning storage | Verification |
|---|---|---|---|---|
| Passenger web | [Functional passenger UI](../../apps/web/src/main.tsx), [typed clients](../../apps/web/src/api/client.ts) | [Web Dockerfile](../../apps/web/Dockerfile): npm/TypeScript/Vite assets served by non-root nginx; Compose `web` | HTTP registration/login/catalogue/purchase/inbox via a [common-origin proxy](../../apps/web/nginx.conf); no authoritative DB | Real Chromium registration, purchase, confirmation display and logout |
| Core main-domain backend | [Network models](../../apps/core-backend/network/models.py), [public line API](../../apps/core-backend/network/api/views.py), [schedules](../../apps/core-backend/schedules/models.py), [disruptions](../../apps/core-backend/disruptions/models.py), plus accounts | [Core Dockerfile](../../apps/core-backend/Dockerfile); gunicorn; Compose `core-api` | `/api/core/v1/lines` and other core routes; own PostgreSQL `core-db` | Seed one line through core's own fixture setup, retrieve it through the production HTTP line API; actual core auth used by browser too |
| Independently deployable supporting backend | [Ticketing purchase services](../../apps/ticketing-service/purchases/services.py), catalogue, tickets and outbox | [Ticketing Dockerfile](../../apps/ticketing-service/Dockerfile); independently tagged image; `ticketing-api` and later `relay` roles | `/api/ticketing/v1/ticket-types`, `/purchases`; PostgreSQL `ticketing-db`; HTTP to real payment simulator; AMQP outbox relay | Build only ticketing, force-recreate only its API, verify readiness/catalogue and then complete the passenger flow |
| Independent notification application | [Consumer](../../apps/notification-service/notifications/events/consumer.py), [TicketPurchased handler](../../apps/notification-service/notifications/events/ticket_purchased.py), [inbox API](../../apps/notification-service/inbox/api/views.py) | [Notification Dockerfile](../../apps/notification-service/Dockerfile); one application image, separate `notification-api` / `notification-consumer` roles | AMQP `metro.events` / `ticketing.ticket.purchased`; `/api/notifications/v1/inbox`; PostgreSQL `notification-db` | Production consumer persists the actual event result; API/UI retrieves it; redelivery leaves one result |

The payment simulator is another supporting application, used through its real
HTTP interface and own SQLite volume. It is not necessary to count it as a
separate requirement box. A broker/database container is infrastructure, while
API and worker containers of the same notification application are deployment
roles, not separate products. One ingress origin does not erase the distinct
backend images, registries, processes, interfaces and storage ownership.

The [local Compose deployment](../../tests/system/distributed-architecture.compose.yml)
defines the actual units above. The existing [CI image matrix](../../.github/workflows/ci.yml)
also builds core, ticketing, payment and notification separately; it does not yet
build/promote the new web application. That broader pipeline work is not claimed
by this verification ticket.

## Existing models and decisions (not duplicated here)

- [Component/deployment diagram](nfr-001-distributed-architecture.md#componentdeployment-model).
- [Domain/data ownership model](nfr-001-distributed-architecture.md#relevant-domaindata-model).
- [Sequence and transaction boundaries](nfr-001-distributed-architecture.md#behaviour-and-transaction-boundaries).
- [Component engineering decisions](../../.ai/sdd/specs/component-boundaries/design.md)
  and [broader domain model](../../.ai/sdd/specs/domain-data-ownership/design.md).

Those distinguish required application separation from the team's choices of
RabbitMQ, PostgreSQL instances, deployment roles and interface formats.

## Notification boundary and scoped source review

Ticketing writes `TicketPurchased` to its own outbox inside the transaction that
issues the ticket. Its [publisher](../../apps/ticketing-service/outbox/publisher.py)
serializes the event over AMQP with mandatory routing and confirms. The
notification application's production consumer validates the contract and
commits its own inbox gate, in-app result and delivery record atomically before
acknowledging. UUID references and the event contract cross the boundary; no
consumer callback to ticketing or account-database join is needed.

Source inspection of core/ticketing production code found no imports of
`notifications.events` / `inbox.models` and no direct notification table access.
Ticketing imports its own `outbox.services.enqueue`, not notification handlers.
The runtime checks inspect each store through its owning application's settings.
This is focused boundary verification, not an exhaustive security audit of all
possible SQL paths.

## Independent supporting-service verification

The existing [architecture runner](../../tests/system/run_distributed_architecture.py)
now accepts `--verify-independence`. The default MET-83 path remains available.
The additional NFR-002 checks occur **before** the browser purchase flow:

1. Persist one core-owned Line fixture and retrieve it through
   `GET /api/core/v1/lines`, verifying a real main-domain capability beyond auth.
2. Record web, core API/database and ticketing API/database container IDs,
   image identities, PIDs and running state.
3. Execute only `docker compose ... build ticketing-api`, followed by
   `docker compose ... up -d --no-deps --force-recreate ticketing-api`.
4. Verify the ticketing API container ID changed, readiness returns 200, and
   its existing catalogue is served. Verify web/core container and image
   identities remained unchanged; both observed databases remain untouched too.
5. Run the existing real browser purchase → payment → outbox → RabbitMQ →
   notification → displayed inbox flow after that deployment operation.

Dependencies remain running. This demonstrates independent deployment, not
operation without databases/broker or full NFR-020 outage/failure isolation.
The ticketing image is independently built; the exercised recreated unit is its
API role. The production relay starts later as part of normal harness
coordination, not as a separate domain product.

## Reproduce and inspect evidence

From the MET-84 worktree root, choose a new evidence path:

```powershell
uv run tests/system/run_distributed_architecture.py --verify-independence --evidence docs/testing/nfr-002-local-attempt-1.json
```

Docker/Compose with Linux containers and uv/Python 3.13 are required. The runner
builds the existing application Dockerfiles, validates Compose without printing
interpolated credentials, creates generated credentials/databases, applies
migrations before starting APIs, uses bounded readiness checks, and removes only
its unique project resources. Host ports bind only to `127.0.0.1`. Existing
dotenv files/private keys/secrets are not read.

Evidence records the revision, dirty-source hashes, actual image/container/PID
identities, individual command exit codes, core line response, before/after
independent-deployment identities, browser requests and persisted notification
state. The screenshot is from the actual browser; a generated `passed` field
alone is not evidence of execution.

### Observed results for this task

The [fresh MET-84 artifact](nfr-002-local-attempt-1.json) records the actual run
on 2026-12-07 01:30:26–01:33:25 UTC, project `met84-635a45d5370a`, source base
`ab5f37e662d93b6f3f8a2d212379647c005e8bfa` plus the uncommitted verifier hash.
MET-83 reports are inherited context; the following observations were produced
by this task's own run, including the [actual browser screenshot](nfr-002-local-attempt-1.png).

| Check | Observed result |
|---|---|
| Core main-domain HTTP | `GET /api/core/v1/lines` returned 200 and the persisted `MET84` line, not merely an auth or health response |
| Targeted supporting build | `docker compose ... build ticketing-api` exited 0 |
| Targeted deployment | `docker compose ... up -d --no-deps --force-recreate ticketing-api` exited 0 |
| Recreated supporting service | Ready endpoint and existing catalogue both returned 200; ticketing container and built image changed |
| Web/core isolation during deployment | Web, core API, core database and ticketing database identity dictionaries remained identical, including container/image IDs and PIDs |
| Subsequent real browser flow | Playwright **1 passed (6.8s)**, browser container exit 0; register 201, login 200, purchase 201, inbox 200, logout 204 |
| Independent notification processing | Production consumer persisted one inbox event, notification and delivery record; duplicate AMQP delivery kept each count at one; second relay pass published zero |
| Local deployment configuration | `docker compose ... config --quiet` exited 0; actual Dockerfile builds completed successfully |
| Cleanup | Recorded `docker compose down --volumes --remove-orphans` exit 0, plus task image removals; generated temporary files were removed by the runner |

Before/after identities (full hashes and actual images are in JSON):

| Deployment unit | Before container ID prefix | After container ID prefix | Image identity |
|---|---|---|---|
| Ticketing API | `d356b3e1f207` | `2c5829cd7faf` | Changed: `8ff06e2c8668` → `2609819a0a71` |
| Web | `7b8e6ecad97d` | `7b8e6ecad97d` | Unchanged: `fff0de6be591` |
| Core API | `a27ada5d2bbf` | `a27ada5d2bbf` | Unchanged: `9c7d7e9528df` |
| Core database | `573dbdd5f6b9` | `573dbdd5f6b9` | Unchanged |
| Ticketing database | `8cc7ba71320d` | `8cc7ba71320d` | Unchanged |

No new business-code gap or failed application check was found. The execution
session expired before its final wrapper status could be retrieved; the
completed artifact records `result=passed`, all scoped check commands above,
browser exit 0 and cleanup exit 0. This distinction is retained rather than
inventing a recovered wrapper status. Docker was stopped when work resumed,
so cleanup is evidenced by the recorded successful cleanup, not a fresh live
daemon query. Neither limitation is represented as a passing extra check.

Only the verifier/docs changed, so unrelated backend suites were not repeated.
The real unchanged web/core/ticketing/payment/notification implementations were
exercised together; builds may reuse Docker's cache. Historical MET-83 lint or
regression counts are not reported as fresh MET-84 checks.

Final checks performed after resuming work: `uvx ruff check .` and
`uvx ruff format --check .` both exited 0 (417 Python files already formatted);
the runner's `--help` and `git -c core.whitespace=cr-at-eol diff --check` exited
0. A separate provenance check exited 0 after matching all 384 recorded source
hashes plus runner, Compose and screenshot hashes, rechecking targeted command
exit codes and before/after identities. Local Markdown link validation found
no missing targets in either report (26 links each). These are fresh checks,
not copies of the predecessor's results.

## Acceptance matrix

| Actual acceptance criterion | Implementation/check | Result / limitation |
|---|---|---|
| Deployment includes passenger web, core and independently deployable supporting services | Required-role table; actual core domain API; targeted ticketing build/recreation followed by browser flow | Satisfied in the real local deployment; web/core remained unchanged |
| Notification has its own application boundary and documented interfaces/responsibilities | Independent notification image/roles, production consumer, own storage, inbox API/UI; source review above | Satisfied: actual event produced the persisted and displayed confirmation; no SMTP claim |
| Identify required roles in deployment evidence without demanding seven products | Explicit application-to-image/container mapping and real interactions | Satisfied: JSON identifies the required applications and their separate runtime units; no seven-product assertion |

## Limitations and closure

Shared dev/prod was not accessed or changed. MET-147 retains broker/worker/web
ingress/secrets rollout and shared-environment operational verification.
Core/ticketing/payment/notification inherit some mutable base tags or unlocked
dependencies, so actual tested images and source hashes are recorded. Supporting
deployment is a targeted local recreation, not a production rolling-update/HA
guarantee. Remaining product features and broad pipeline work are outside NFR-002.

**Conclusion: MET-84 is ready for human review/closure against the supplied
acceptance criteria.** Human review itself is not claimed. Branch dependency
integration remains necessary before merge; no issue status was changed.
