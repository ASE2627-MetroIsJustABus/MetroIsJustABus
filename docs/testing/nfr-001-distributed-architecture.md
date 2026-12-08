# MET-83 / NFR-001 — distributed application demonstration

For focused role separation and independently deployable supporting-service
verification, see [MET-84 / NFR-002](nfr-002-component-boundaries.md).

Requirement: “The system shall be a distributed multi-component system, not a
single application exposing everything through one REST API.” The authoritative
acceptance text supplied for this task asks for cooperating components with
explicit responsibilities, a deployed demonstration, and a real request/event
crossing separate application boundaries. No human review or status change is
claimed in this report.

## Acceptance interpretation and branch

The supplied acceptance text does **not** mandate shared dev, multiple hosts,
high availability or a particular orchestrator. Real locally deployed containers
are a deployed demonstration for MET-83. Shared-dev verification is recorded
separately, rather than silently made an extra closure requirement. The broader
brief also calls for passenger web, core, supporting applications and an
independent notification boundary. This scope demonstrates those applications
together; it does not claim that every business feature is complete.

Branch: `codex/MET-83-distributed-architecture`, based on
`origin/feat/MET-30-purchase-confirmations` at
`cbfceda3e50c412fd9cef18a8865f57d3eb00cb8`. After a fresh fetch on 2026-12-07,
`origin/main` was still `49fc74e`: MET-137 (`40bf23f`) and MET-30 (`b728740`,
`cbfceda`) are available on the dependency branch, not merged into main.
Existing MET-83 changes were preserved. No merge, cherry-pick, reset, stash,
staging or commit was performed. Review/integration of that dependency is still
needed before merging MET-83; missing implementation is not a blocker to the
local demonstration.

## Applications and explicit interfaces

| Application | Implemented responsibility and entry point | Interfaces and owning storage |
|---|---|---|
| [Passenger web](../../apps/web/README.md) | Minimal functional React/Vite/strict TypeScript application, independently built and served by non-root nginx | Same-origin proxy to separate APIs; no authoritative database; token/private state in memory only |
| [Core](../../apps/core-backend/config/urls.py) | Real passenger registration, Argon2 credential verification, RS256 session issuance and logout; gunicorn | `/api/core/v1/auth/register`, `/auth/login`, `/auth/logout`; PostgreSQL `core-db` |
| [Ticketing](../../apps/ticketing-service/config/urls.py) | Real catalogue/purchase/ticket issuance, atomic outbox; gunicorn and separate relay command | `/api/ticketing/v1/ticket-types`, `/purchases`; PostgreSQL `ticketing-db`; HTTP payment call |
| [Payment simulator](../../simulators/payment-sim/config/urls.py) | Independent synthetic payment decision and idempotency; gunicorn | `/api/payment-sim/v1/payments`; own SQLite volume; no real financial payment |
| [Notification](../../apps/notification-service/config/urls.py) | Independent consumer validates/deduplicates TicketPurchased and persists confirmation; gunicorn serves inbox | AMQP `metro.events` / `ticketing.ticket.purchased`; `/api/notifications/v1/inbox`; PostgreSQL `notification-db` |

The backends have separate Django registries, settings, images and databases.
Their communication is serialized HTTP/AMQP, not Python module calls. Sharing
one repository, implementation language or ingress origin does not combine
applications. An API and worker sharing their owning backend's image are roles
of that application, not extra domain applications counted toward a requirement.

The exact decomposition, RabbitMQ selection, per-owner PostgreSQL instances and
contract-versioning format are team choices, not extra teaching-staff demands.
See the existing [component decisions](../../.ai/sdd/specs/component-boundaries/design.md),
[domain ownership model](../../.ai/sdd/specs/domain-data-ownership/design.md),
[principles](../../.ai/steering/principles.md) and [contracts](../../contracts/README.md).
Occupancy and the remaining product UI are broader work, not new MET-83 criteria.

## Component/deployment model

```mermaid
flowchart LR
  Browser[Real Chromium passenger browser]
  subgraph Local[Disposable local Docker Compose deployment]
    Web[Passenger web: nginx container]
    Web -->|registration / login / logout HTTP| Core[Core API container]
    Core --> CDB[(Core PostgreSQL container)]
    Web -->|catalogue / purchase HTTP| TAPI[Ticketing API container]
    TAPI -->|payment HTTP| Pay[Payment API container]
    Pay --> SQLite[(Payment SQLite volume)]
    TAPI --> TDB[(Ticketing PostgreSQL container)]
    Relay[Ticketing relay container] --> TDB
    Relay -->|AMQP TicketPurchased v1| MQ[RabbitMQ container]
    MQ --> Consumer[Notification consumer container]
    Consumer --> NDB[(Notification PostgreSQL container)]
    Web -->|passenger inbox HTTP| NAPI[Notification API container]
    NAPI --> NDB
  end
  Browser -->|HTML / JS / HTTP| Web
```

The [extended existing local Compose file](../../tests/system/distributed-architecture.compose.yml)
includes core/web and broker/worker roles. It runs the existing backend
Dockerfiles plus the independent [web Dockerfile](../../apps/web/Dockerfile).
Web/test-browser base images are pinned by tag and digest. Backend base tags
and unlocked core/notification dependencies remain inherited reproducibility
limits; evidence records actual image IDs and the source snapshot.

Published ports bind only to `127.0.0.1`; databases/broker have no host ports.
Core, ticketing and notification use separate PostgreSQL containers and
credentials. A newly generated private signing key is mounted only by core;
other APIs receive its public key. The browser obtains its JWT from actual
core login. Credentials/tokens are not printed or included in evidence.

## Relevant domain/data model

```mermaid
erDiagram
  CORE_USER ||--o{ CORE_ROLE : "local FK"
  CORE_USER ||--o{ CORE_SESSION : "local FK"
  CORE_USER ||..o{ PURCHASE : "passenger UUID in JWT, no FK"
  TICKET_TYPE ||--o{ PURCHASE : "local FK"
  PURCHASE ||--o| TICKET : "local FK"
  PURCHASE ||..|| PAYMENT : "purchase UUID via HTTP, no FK"
  PURCHASE ||..|| OUTBOX_EVENT : "same commit, deterministic eventId"
  OUTBOX_EVENT ||..|| INBOX_EVENT : "AMQP eventId, no FK"
  INBOX_EVENT ||..|| INBOX_NOTIFICATION : "eventId plus passenger UUID"
  INBOX_EVENT ||..|| NOTIFICATION_RECORD : "eventId plus passenger plus channel"
  CORE_USER {
    uuid id PK
  }
  CORE_SESSION {
    uuid user_id FK
  }
  PURCHASE {
    uuid id PK
    uuid passenger_id "core identity reference"
    uuid ticket_type_id FK
    string status
    string payment_id "simulator reference, no FK"
  }
  TICKET {
    uuid id PK
    uuid purchase_id FK
    json terms_snapshot
  }
  PAYMENT {
    uuid id PK
    uuid idempotency_key UK "purchase UUID"
    int charge_count
  }
  OUTBOX_EVENT {
    uuid event_id UK
    json body
    string status
  }
  INBOX_EVENT {
    uuid event_id UK
    string correlation_id
    json payload
  }
  INBOX_NOTIFICATION {
    uuid passenger_id "unique with event_id"
    uuid event_id
    string body
  }
  NOTIFICATION_RECORD {
    uuid event_id "unique with passenger_id and channel"
    uuid passenger_id
    string channel
  }
```

Core owns the CORE entities; ticketing owns TICKET_TYPE/PURCHASE/TICKET/OUTBOX;
payment owns PAYMENT; notification owns its INBOX/NOTIFICATION entities.
Dotted links are business references, not cross-database FKs or joins. The
runner inspects each service through its own configured connection; this is
verification, not application code querying a neighbour's database. One ticket
type is seeded as owning-service fixture setup. Registration, login, purchase,
payment, event processing and inbox retrieval use actual runtime interfaces.

## Behaviour and transaction boundaries

```mermaid
sequenceDiagram
  actor Browser as Passenger browser
  participant Web as Web nginx proxy
  participant Core as Core API / core DB
  participant API as Ticketing API
  participant Pay as Payment API
  participant TDB as Ticketing PostgreSQL
  participant Relay as Ticketing relay
  participant MQ as RabbitMQ
  participant Worker as Notification consumer
  participant NDB as Notification PostgreSQL
  participant Inbox as Notification API
  Browser->>Web: Real registration and sign-in forms
  Web->>Core: HTTP registration + login
  Core-->>Browser: RS256 passenger session via web proxy
  Browser->>Web: Select real ticket and buy
  Web->>API: HTTP POST purchase, JWT and idempotency key
  API->>TDB: Commit PENDING purchase
  API->>Pay: HTTP payment, purchase UUID as key
  Pay-->>API: APPROVED, one synthetic charge
  API->>TDB: Atomic ticket + COMPLETED purchase + outbox
  TDB-->>API: COMMIT
  API-->>Browser: HTTP 201 COMPLETED via web proxy
  Note over Browser,Relay: Runner observes committed pending outbox before starting relay
  Relay->>TDB: Lock pending outbox row
  Relay->>MQ: Persistent mandatory publication with confirms
  MQ-->>Relay: Confirm without routing return
  Relay->>TDB: COMMIT PUBLISHED
  MQ->>Worker: TicketPurchased v1
  Worker->>NDB: Atomic inbox-event gate + notification + delivery record
  NDB-->>Worker: COMMIT
  Worker->>MQ: ACK after commit
  Browser->>Web: Poll passenger inbox
  Web->>Inbox: Authenticated HTTP GET
  Inbox->>NDB: Read own passenger's notification
  Inbox-->>Browser: HTTP 200 via web proxy
  Note over Browser: Actual confirmation displayed; screenshot captured
  Browser->>Core: Logout via web proxy
  Note over Browser: Clear token, cancel queries, clear private cache
```

The runner also republishes the stored event over real AMQP and checks that
notification counts remain one, then runs the production relay once more and
checks `published=0, failed=0`. There are no mocked business responses, direct
notification-handler shortcuts or shared-database application reads.

## Reproduce the deployed demonstration

Prerequisites: Docker Engine/Compose with Linux containers, uv/Python 3.13,
and capacity to build the test-only Chromium image. From repository root,
choose a new evidence filename:

```powershell
uv run tests/system/run_distributed_architecture.py --evidence docs/testing/nfr-001-final.json
```

The [existing runner](../../tests/system/run_distributed_architecture.py) now
builds an allowlisted snapshot excluding existing dotenv files, keys, secrets,
node_modules and unrelated local data. It runs `docker compose config --quiet`,
migrates before API startup, waits for readiness and invokes the real
[Playwright test](../../apps/web/tests/purchase.spec.ts). Chromium enters the
registration form, signs in, purchases, waits for the persisted notification,
captures the UI and signs out. It asserts no page errors and empty local/session
storage after sign-out.

The executing runner records core authentication, payment approval, event
schema, outbox transitions, owning database state, notification identity and
deduplication, separate process/container/image identities, source revision and
dirty-source hashes. A JSON `passed` string alone is not proof: review command
exit codes, browser assertions, runtime observations and screenshot together.
PIDs/ports in evidence are historical; containers are removed after the run.

Cleanup removes only the unique task-owned Compose project, volumes, generated
application image tags and temporary credentials. Base-image/build caches may
remain. No shared stack is deployed or inspected.

## Evidence history and checks

Predecessor artifacts were inspected, not represented as new verification:

| Artifact | Historical result |
|---|---|
| Attempt 1 | Failed: HTTP 202; missing payment readiness gate; cleanup 0 |
| Attempt 2 | Failed after readiness: payment HTTP 500; missing payments migration identified; cleanup 0 |
| Attempt 3 | Passed narrower eight-container API/event flow; lacked browser/core runtime; cleanup 0 |
| Attempt 4 | Current follow-up: Chromium loaded assets but no auth request completed; timeout; cleanup 0 |
| Attempt 5 | Current follow-up: full Chromium registration/login/purchase/inbox/logout passed; browser exit 0; cleanup 0 |
| Attempt 6 — FINAL | Final code including web asset readiness: full Chromium flow passed; browser exit 0; runner exit 0; cleanup 0 |

The existing new [Payment initial migration](../../simulators/payment-sim/payments/migrations/0001_initial.py)
is retained. It creates the existing model/constraints without changing model
semantics or editing merged migrations. Shared payment databases, if manually
bootstrapped, need an operator migration-history assessment before rollout.

Attempt 4 exposed an HTTP-origin browser compatibility problem: `crypto.randomUUID`
is restricted to secure contexts. Attempt 5 explicitly observed
`secure_context=false` and `random_uuid_available=false` while completing the
flow after a cryptographically secure RFC 9562 v4 fallback was added. Static
lint/type compilation alone did not establish browser functionality.

Attempt 5 ran the real Playwright test: **1 passed (8.4s)**, no page errors,
real core registration 201/login 200, purchase 201 and inbox 200. It also checked
sign-out and empty local/session storage. The runner separately recorded one
core user, distinct owning databases, a schema-valid event, one synthetic charge,
one confirmation after duplicate delivery and zero events on a subsequent relay
batch. Eleven application/infrastructure containers were running at inspection;
the separate browser test container exited successfully. This is observation,
not an acceptance rule requiring a particular container count.

### Final successful deployed evidence

Attempt 6 is the authoritative final-code run,
with the [actual browser screenshot](nfr-001-local-attempt-6.png), inspected in
this chat. It ran on 2026-12-07 01:14:18–01:15:30 UTC, Docker 29.9.3, project
`met83-87144b38174c`. Runner, browser and cleanup all exited **0**.
Playwright reported **1 passed (8.3s)**. Observed browser responses:
registration 201, login 200, catalogue 200, purchase 201, inbox 200, logout 204.
No page errors; after logout, private UI state was cleared and both persistent
storage stores were empty. One real core user, one approved synthetic charge,
one inbox event/notification/delivery record after replay, and
`published=0, failed=0` on the second relay pass were observed.

Tested base: `cbfceda3e50c412fd9cef18a8865f57d3eb00cb8` plus the uncommitted
snapshot recorded in JSON. All **384** source-file hashes, plus the runner and
Compose hashes, identify the actual build inputs. The declaration is not that
this new code was already committed. Actual final application image IDs:

| Application | Image ID (SHA-256) |
|---|---|
| Web | `733c4c7b6f5439ef3cee58ccfd8347703ca970f0c6f07b965a615eed230a7cc0` |
| Core | `b149bcda5ce72d5a6f00c26edf1d9414068fd1b23a0d3aecb5d80247e94e8645` |
| Ticketing | `41aefb65f4636bc16dea98eb3db4075db78d8e6b1a265233c62bb661a0633181` |
| Notification | `f941681064643dbaff9191c8def7a9a84f3680221a63126d40edcbe4b6526f9b` |
| Payment simulator | `cff1a2f0e9d1dfa29b1e8509ed4d2c42131c0fb46faf755cc21725f0c073b715` |

The JSON also records actual separate container IDs, PIDs and owning database
state. These are historical identities of containers now removed; no screenshot
or local evidence is labelled shared dev.

Exact final demonstration command (from repository root):

```powershell
uv run tests/system/run_distributed_architecture.py --evidence docs/testing/nfr-001-local-attempt-6.json
```

Checks actually run during this follow-up:

| Command/check | Observed result |
|---|---|
| `npm run lint` (apps/web) | Exit 0 |
| `npm run build` (strict TypeScript + Vite) | Exit 0; benign upstream `use client` bundling warnings |
| `npm run generate:api -- --check` | Exit 0; actual core/ticketing/notification passenger schemas match generated types |
| `npm audit --audit-level=moderate` | Exit 0; zero vulnerabilities after fixing newly selected i18next version |
| Core CI, `uv run --group dev pytest -m "not integration and not system"` | 158 passed, exit 0 |
| Notification CI, same marker expression | 106 passed, 2 deselected, exit 0 |
| Existing ticketing/payment OpenAPI `--check` | Both exit 0; committed contracts unchanged |
| Payment tests with migrations enabled | 7 passed, exit 0 |
| `uvx ruff check .` / `uvx ruff format --check .` | Both exit 0; 416 Python files formatted |

Exact service regression commands, with `R` the absolute repository root,
executed from a clean temporary directory with generated settings files:

```powershell
uv run --project "$R/apps/core-backend" --group dev pytest -c "$R/apps/core-backend/pytest.ini" "$R/apps/core-backend" -m "not integration and not system" -q
uv run --project "$R/apps/notification-service" --group dev pytest -c "$R/apps/notification-service/pytest.ini" "$R/apps/notification-service" -m "not integration and not system" -q
uv run --project "$R/apps/ticketing-service" --locked --group contracts python "$R/contracts/generate_openapi.py" --check
uv run --project "$R/simulators/payment-sim" --locked python "$R/contracts/generate_openapi.py" --service payment-sim --check
uv run --project "$R/simulators/payment-sim" --locked --with pytest --with pytest-django pytest -c "$R/simulators/payment-sim/pytest.ini" "$R/simulators/payment-sim" -m "not system" -q
```

Web commands ran in `apps/web`: `npm run lint`, `npm run build`,
`npm run generate:api -- --check`, and `npm audit --audit-level=moderate`.

Service commands used `--project` and `pytest -c` with absolute paths from an
empty temporary directory, so no existing dotenv file was loaded. Only generated
`*_FILE` settings were provided. Focused API type generation reuses
[generate_openapi.py](../../contracts/generate_openapi.py); new `--path`
selection keeps actual view annotations and strict schema validation. The
notification JWT schema extension documents existing authentication, without
changing permissions. Unrelated full-schema notification warnings remain
outside the passenger slice; no warning check was disabled for existing contracts.

## Acceptance matrix

| Actual criterion | Implementation/check | Completion |
|---|---|---|
| Multiple cooperating components with explicit responsibilities in architecture/deployment | Source links, models and expanded Compose | Satisfied: final inventory records separately running applications and owning stores |
| Deployed demonstration crosses component boundaries | Locally deployed web/core/ticketing/payment/notification and AMQP | Satisfied: final real Chromium test passed against deployed containers |
| Real request/event between separate applications, with explanation | Actual browser forms and API/event flow; distinct images/registries/owning stores | Satisfied: HTTP and AMQP produced a persisted confirmation displayed in the web UI |
| Linked decisions, checks, deployment evidence and limitations | Final JSON/screenshot, source hashes, diagrams and regressions | Recorded; historical failures retained; human review remains pending |

**Conclusion:** ready for human review/closure against the supplied MET-83
acceptance criteria. No issue status was changed. Branch dependency integration
is still required before merge. Shared-dev rollout is not claimed and is not
an additional requirement in the acceptance text supplied for this task.

## Shared-dev / MET-147 and broader limitations

The current [shared-dev stack](../../deploy/stack/dev.yml) and
[CI](../../.github/workflows/ci.yml) configure/build the four original APIs but
do not deploy web, RabbitMQ or worker roles. This task adds only the local
configuration required for the deployed demonstration. MET-147 retains shared
broker/worker/ingress/secrets rollout and its operational verification; it is
not claimed complete. Web CI/promotion and remaining passenger/staff features
are broader work, distinct from demonstrating NFR-001.

After reviewed deployment through the authorized pipeline, an operator can
record `docker stack services metro`, inspect only image/state fields (never
secret values), and repeat the real browser flow against the approved ingress
with a dedicated test passenger. Record deployed revision/image digests,
HTTP/event correlation and persisted UI result. Shared deployment or access to
credentials requires explicit authorization before this chat performs it.

No shared-dev access is necessary for the supplied environment-neutral MET-83
criterion. If additional authoritative wording requires the shared VM, that
environmental check remains pending; local evidence cannot be relabelled as a
shared-dev run. Completion of unrelated business features is not claimed.
