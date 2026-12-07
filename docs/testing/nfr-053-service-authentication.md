# MET-116 / NFR-053: authenticate inter-component calls

Requirement: “Inter-component calls shall be authenticated (service identity,
tokens or equivalent).” Human implementation direction received 2026-12-07.
Priority Should; team-derived requirement, not a prescribed identity platform.

## Baseline and authorisation

Main checkout: `C:\Users\egoro\Downloads\MetroIsJustABus`; branch
`codex/MET-116-service-auth`, based on `origin/codex/MET-132-interface-contracts`
at `5acb76648f41a8136270ee7a72f521a7d4c4206f`. `origin/main` was still `8aa5302`;
MET-132 supplies the reusable deployed-contract gate. This is an explicit branch
dependency, not a silently merged prerequisite. No new worktree was created.
The two unrelated existing worktrees and unrelated root file are preserved.

The human expressly authorised this implementation, supplied the requirements
and constraints, will review the result, and controls committing/pushing. That
does not establish approval of proposed ADRs or completion of human review.
[Requirements](../../.ai/sdd/specs/service-auth/requirements.md),
[design](../../.ai/sdd/specs/service-auth/design.md) and
[tasks](../../.ai/sdd/specs/service-auth/tasks.md) record the authorised scope.

## Actual communication inventory

| Caller → destination | Mechanism and authorisation | Coverage/exception |
|---|---|---|
| Ticketing API/payment client → payment-sim create/replay and inspection | Opaque payment-group bearer secret: `PAYMENT_SIM_TOKEN_FILE` ↔ `SERVICE_TOKEN_FILE` | Constant-time UTF-8 comparison; empty/malformed/invalid credentials rejected before payment effects. Actual production client and deployed provider are tested. Group membership, not unique ticketing instance identity. |
| Validator simulator/device → ticketing validation POST | Separate validator-group bearer secret: `VALIDATOR_SIM_TOKEN_FILE` ↔ `VALIDATOR_TOKEN_FILE`; registered active validator checked by existing business rules | Human JWTs and payment-group credentials rejected. Actual simulator client tested against real ticketing HTTP. Shared token does **not** bind an individual device to the submitted validatorId; any member can select a registered active validator. Existing production credential issuing/per-device binding question remains open. |
| Disruption simulator → core staff disruption API | Provisioned non-production staff login/session JWT; same JWTAuthentication/IsStaff boundary as staff UI | Existing implemented test-harness exception; not reclassified as machine identity. No new bypass or production simulator account. Existing simulator tests exercise 401/403/authorised behaviour. |
| Core and ticketing outbox relays → RabbitMQ; notification consumer → RabbitMQ | Pika PLAIN username/password from `RABBITMQ_USER` and `RABBITMQ_PASSWORD_FILE`, selected `RABBITMQ_VHOST` (default `/`) | Explicit non-guest user and non-empty password required before real network connection. Injected fake channels do not need credentials. Real broker positive/invalid-password/vhost-denial/restoration tested. One local trusted-group broker account; no per-producer identity or message-origin ACL claim. |
| Passenger/staff browser or direct API caller → core/ticketing/notification | Existing human RS256 JWT claims and role/owner permissions | Human access remains separate from machine credentials. Service tokens cannot act as passenger/staff. Real core-issued passenger/staff JWTs are tested on machine endpoints. |
| JWT validation / JWKS discovery | Core publishes public `/api/core/v1/auth/jwks`; downstream services currently verify configured public-key files | Discovery remains public. No implemented outbound JWKS fetching/cache was found; no service token is attached to discovery or an external host. Rotation/cache availability is not established by this task. |
| Other backend-to-backend HTTP | No active caller of notification's common HTTP scaffold found; core has no implemented synchronous backend client in this baseline | Do not claim an unused wrapper is an authenticated deployed interface. The active backend synchronous call is ticketing → payment. Event consumers use payload snapshots, not callbacks into another database/service. |
| Each service → own PostgreSQL; payment-sim → SQLite | Existing database account/password file; private container network; SQLite file ownership | Infrastructure authentication/file access, not an HTTP service identity. No cross-service database access added. |
| Notification → SMTP | SMTP settings exist, but default email dispatcher currently logs an issuance; no actual SMTP send found | No SMTP authentication or external delivery evidence claimed. Future sender credentials/TLS need a dedicated implementation. |
| Consultation, active ticket-type catalogue, health, schema/discovery | Deliberate AllowAny/public API behaviour | No machine token requirement added. Registration/login continue their existing human credential semantics. |

## Decisions and boundaries

[Conventions](../../.ai/steering/conventions.md) require service tokens for
ordinary machine HTTP calls, explicit permissions, settings-only configuration,
`*_FILE` secret paths and no secret logging. Existing shared tokens are reused;
no OAuth server, identity platform, JWT issuer for devices or mTLS infrastructure.
[A-04](../../.ai/steering/decisions/A-04-simulated-payment-scope.md) records accepted
simulation scope. [A-02](../../.ai/steering/decisions/A-02-disruption-sources.md)
and [A-07](../../.ai/steering/decisions/A-07-staff-roles.md) describe the staff
test-harness exception but are marked **proposed/pending review**. Their existing
behaviour is preserved; this report does not invent team approval. The older
[validation spec's OQ-03](../../.ai/sdd/specs/ticket-validation/requirements.md)
leaves production credential issuing open. This task hardens the actual shared
token mechanism without silently deciding per-device issuing/revocation.

An authentication defect was reproduced before implementation: with an empty
configured payment token, `Bearer ` reached business validation instead of
returning 401. Non-ASCII bearer input also raised TypeError/500. Both paths now
fail authentication with existing API error conventions and no business writes.
Validator comparisons receive the same Unicode-safe handling.

The active [payment transport](../../apps/ticketing-service/common/http.py)
requires a non-empty credential, rejects destination URLs containing userinfo,
query or fragment, accepts only relative request paths at the configured origin,
rejects caller Authorization overrides, and explicitly disables redirects.
Actual [payment consumer](../../apps/ticketing-service/purchases/clients.py)
behaviour is verified, including 401 → UNCERTAIN without a charge. Absolute or
protocol-relative external destinations are rejected before transport. Simulator
clients use fixed operation paths and do not follow redirects by default; their
configured destination is an operator trust boundary, not a host allowlist for
arbitrary supplied URLs.

[Broker credential validation](../../packages/metro_common/metro_common/broker_auth.py)
is cross-cutting plumbing only. It is called by both relays and the notification
consumer before opening a real connection. Default/implicit guest identities and
empty passwords cannot reach Pika. Settings, not environment reads in workers,
provide vhost/user/password. No broker account is automatically provisioned.

## Configuration and deployment requirements

| Role | Non-secret configuration | Secret path variables |
|---|---|---|
| Ticketing payment caller | `PAYMENT_SIM_URL` | `PAYMENT_SIM_TOKEN_FILE` |
| Payment provider | Existing allowed hosts and simulator storage | `SERVICE_TOKEN_FILE` |
| Ticketing validation API | Existing validator registry | `VALIDATOR_TOKEN_FILE` |
| Validator simulator | `TICKETING_SERVICE_URL` | `VALIDATOR_SIM_TOKEN_FILE` (prefer file input over existing CLI/environment token alternatives) |
| Disruption simulator | `CORE_BACKEND_URL`, provisioned test staff account | `DISRUPTION_SIM_STAFF_PASSWORD_FILE` |
| Real relays/consumer | `RABBITMQ_HOST`, `RABBITMQ_PORT`, `RABBITMQ_USER`, `RABBITMQ_VHOST` | `RABBITMQ_PASSWORD_FILE` |

Missing provider token-file configuration fails settings validation; empty or
malformed file contents fail startup. A missing payment client credential fails
before network/business work. An unconfigured validator token disables machine
authentication; it never falls back to human credentials. Broker credentials are
required when a real connection is opened, not when an API-only role starts.

The existing dev declaration already pairs ticketing/payment with the same
external Swarm secret. Dev does not yet deploy RabbitMQ/relay/consumer roles and
does not mount a validator token. This task does not claim otherwise or deploy
those roles. Before enabling them, reviewed environment declarations must mount
the corresponding external secret files, configure a non-guest broker account
and grant permissions for that account's vhost/topology. There is no shared-dev
or production provisioning/rotation evidence in this task.

For group-token rotation, provision a fresh unpredictable secret through the
existing secret-management mechanism, pause affected machine writes, update the
provider and authorised callers' file mounts/configuration, restart those roles,
verify rejection of the old credential and success of the new one, then resume.
Only one bearer secret is accepted at a time; no automatic or zero-downtime
rotation is claimed. Compromise revokes/rotates the entire group, not one device.
Swarm secrets are immutable: use a replacement secret name and reviewed service
declarations rather than editing a live secret file. Do not put secret contents
in workflow arguments, URLs, logs or this report.

For broker revocation/rotation, change/revoke the account credential/permissions,
explicitly close its existing authenticated connections, update authorised role
mounts, restart/reconnect and recheck permissions and rejection. Grant only the
required vhost/resource operations when provisioning distinct accounts. The
local demonstration's existing broad account permissions are audited evidence,
not a production least-privilege implementation. PLAIN/private-network HTTP is
not transport encryption; TLS is required across untrusted network boundaries.

## Tests and execution evidence

New NFR-053-marked tests cover:

- [Payment API](../../simulators/payment-sim/payments/tests/test_service_auth.py):
  absent/malformed/invalid/Unicode credentials, empty configuration, authorised
  create/inspect, no denied-call effects, and response/log non-disclosure.
- [Validator API](../../apps/ticketing-service/tickets/tests/test_service_auth.py):
  malformed/missing/invalid credentials, valid passenger/staff JWT rejection,
  empty configuration, no denied-call effects and non-disclosure.
- [Actual outbound wrapper](../../apps/ticketing-service/common/tests/test_service_http_auth.py):
  missing configuration, destination confinement, no Authorization replacement,
  and no redirect credential forwarding.
- Broker configuration: [core](../../apps/core-backend/outbox/tests/test_service_auth.py),
  [ticketing](../../apps/ticketing-service/outbox/tests/test_service_auth.py),
  [notification](../../apps/notification-service/notifications/tests/test_service_auth.py).

The [real deployed auth probe](../../contracts/deployed/service_auth_probe.py)
uses actual payment and validator clients; obtains genuine core-issued human
JWTs; checks 401s, no effects and restored success; and verifies actual broker
authentication/access failures using narrow Pika exception classes. Network or
startup failures cannot satisfy an expected auth rejection.

The existing runner's `--verify-service-auth` also runs NFR-083's fixed-baseline
HTTP/event mutation/restoration checks and the Chromium purchase/inbox/redelivery
regression. It runs the ticketing CI selection with real PostgreSQL in a one-off
container using the allowlisted repository snapshot, preserving repository-relative
schema paths. No existing dotenv, private key or secret value is read as input.
Only fresh task-generated credentials are mounted into disposable containers.

Commands run from the main checkout:

```sh
uv run tests/system/run_distributed_architecture.py --verify-service-auth --evidence docs/testing/nfr-053-attempt-1.json
uv run tests/system/run_distributed_architecture.py --verify-service-auth --evidence docs/testing/nfr-053-attempt-2.json
uv run tests/system/run_distributed_architecture.py --verify-service-auth --evidence docs/testing/nfr-053-attempt-3.json
uv run tests/system/run_distributed_architecture.py --verify-service-auth --evidence docs/testing/nfr-053-attempt-4.json
uv run tests/system/run_distributed_architecture.py --verify-service-auth --evidence docs/testing/nfr-053-final.json
```

Attempt 1 exited 1 after the real HTTP/event 0→2→0 cycles; its test mount omitted
the repository-relative contract schema. Attempt 2 retained the failure output:
**190 passed, 2 failed**, both FileNotFoundError for the same missing schema, not
authentication/business failures. The mount was corrected to preserve the full
allowlisted repository layout. Both failed attempts cleaned up with exit 0.
Their JSON evidence is retained, not relabelled as successful authentication.

Attempt 3 exited 1 after **192 PostgreSQL tests passed**. The auth probe received
the expected 401s, but its restoration request generated a different `usedAt`
with the same idempotency key, correctly producing 409. The test now preserves
the identical timestamp/payload across restoration; no business idempotency rule
was changed. That run also cleaned up with exit 0.

[Attempt 4](nfr-053-attempt-4.json) exited **0**, including the auth probe, **192
PostgreSQL tests**, both NFR-083 0→2→0 controls, Chromium exit **0**, duplicate
suppression and cleanup exit **0**. Its [screenshot](nfr-053-attempt-4.png) is an
actual browser purchase/inbox result, not standalone proof of service identity.
The final run repeats verification after line-ending normalisation and removal
of four untracked lockfiles generated only by the local uv test setup. Existing
tracked lockfiles are preserved; executable behaviour was not changed by cleanup.

Observed auth cases in attempt 4:

| Interface | Authorised | Missing/invalid/wrong group/human token | Restored |
|---|---|---|---|
| Real ticketing payment client → provider | 200 APPROVED | 401; consumer reports UNCERTAIN; rejected keys inspect as 404, no charge | 200 APPROVED |
| Real validator simulator → ticketing | 200 ACCEPTED | 401; no new validation attempt | 200 ACCEPTED with same key/body; one effect |
| Real RabbitMQ | Connection succeeds | Wrong password: ProbableAuthenticationError; valid credential on inaccessible vhost: ProbableAccessDeniedError | Connection succeeds |

[Final evidence](nfr-053-final.json), project `met116-bbabe4277423`, also exited
**0**: **192 passed** on PostgreSQL, all **19** auth observations succeeded,
HTTP/event mutation controls each exited **0→2→0**, Chromium exited **0**, and
cleanup exited **0**. [Final screenshot](nfr-053-final.png) is the real browser
purchase/notification result. Docker label queries verified no containers,
networks or volumes remain for any of the five task runs. Final baseline/probe/
candidate image tags were removed; all nine verified temporary host test
directories and their generated credentials were removed afterwards.

Final runtime identities (full SHA-256 image IDs, not invented release digests):

| Role | Image ID |
|---|---|
| Fixed test probe | `5ca42c45ede2039dfb11d85f1686672a1017c853f1477192d793ebc03862f4d4` |
| Ticketing API | `38918b65e793cef912bd188d7c8b5e50a50117b7d0aa9b6fd060eb629c7f3218` |
| Payment-sim | `3f0c41eb901f14214a88e1683212e76069505a8df655a1d56b43570597b1e3f7` |
| Notification consumer | `57d5acfc3056ffed67dc9ce98ae3443e4766f20b96043aeef0726c1df46ef3e0` |
| RabbitMQ | `188a8aa3939d71770319697fc2cdd47f1e5e8f1ad450c7cab802c498ccd01afc` |

JSON command arrays contain exact build/migrate/probe/test/cleanup arguments and
exit codes. Source manifests identify the uncommitted inputs; executable hashes
and the final screenshot SHA-256 were verified against the working tree. No
generated JWT/private-key material was found in the saved JSON. Report text,
the documentation pointer and evidence row were finished after the runtime
snapshot. The follow-up restores line endings only in five executable files;
their LF-normalised bytes still match the successful deployed input.

The local broker account audit observed `demo`, tag `[administrator]`, vhost `/`
permissions `configure=.*`, `write=.*`, `read=.*`. This inherited disposable
account is broad and shared; it proves authentication and vhost denial, not
per-service least privilege. Its password is freshly generated and not recorded.

Component tests were launched from fresh temporary working directories so
settings cannot auto-load an existing component dotenv. Generated `key` files
were passed as `SECRET_KEY_FILE`, payment `SERVICE_TOKEN_FILE`, and core's
required `POSTGRES_PASSWORD_FILE`; allowed hosts were localhost/testserver.
Core/notification selected `config.test_settings`; payment selected
`config.settings` and a temporary SQLite path. With `$taskRoot` set to the main
checkout, exact pytest invocations were:

```powershell
uv run --project "$taskRoot\simulators/payment-sim" --locked --with pytest --with pytest-django pytest -c "$taskRoot\simulators/payment-sim\pytest.ini" "$taskRoot\simulators/payment-sim" --no-migrations -m 'not system' -q
uv run --project "$taskRoot\apps/core-backend" --group dev pytest -c "$taskRoot\apps/core-backend\pytest.ini" "$taskRoot\apps/core-backend" -m 'not integration and not system' -q
uv run --project "$taskRoot\apps/notification-service" --group dev pytest -c "$taskRoot\apps/notification-service\pytest.ini" "$taskRoot\apps/notification-service" -m 'not integration and not system' -q
uv run --project "$taskRoot\simulators/validator-sim" --group dev pytest "$taskRoot\simulators/validator-sim\tests" -m 'not integration and not system' -q
uv run --project "$taskRoot\simulators/disruption-sim" --group dev pytest "$taskRoot\simulators/disruption-sim\tests" -m 'not integration and not system' -q
```

Observed: payment **17 passed**, core **173 passed**, notification **109 passed /
2 deselected**, disruption simulator **3 passed**; all exited 0. Core's first
invocation exited 1 during settings import because its required throw-away DB
password file had not been supplied; the corrected run is the reported pass.
The test-first payment run reproduced **2 failures / 7 passes** before the fix.

The unchanged validator simulator suite exited **1: 4 passed, 1 failed**, in
`test_client_forwards_optional_idempotency_key_header`: structlog retained the
CLI's closed pytest capture stream (`ValueError: I/O operation on closed file`).
Repeating that same invocation with `-s -q` also exited 1; it was not hidden by
changing capture mode. No test was weakened, skipped or deleted. This existing
test/CLI logging isolation issue remains separately reported.

Contract commands run:

```sh
uv run --locked --project apps/ticketing-service python contracts/generate_openapi.py --check
uv run --locked --project simulators/payment-sim python contracts/generate_openapi.py --service payment-sim --check
uv run --locked --project packages/metro_common python contracts/generate_events.py --check
uv run --locked --project packages/metro_common python contracts/generate_events.py --asyncapi --check
uv run --locked --project apps/ticketing-service --group contracts python contracts/check_payment_contract.py
uv sync --locked --project packages/metro_common --group contracts
uv run --locked --project apps/ticketing-service --group contracts python contracts/check_event_contract.py
```

All four drift checks exited 0; existing HTTP regression passed 4 cases and event
regression passed 3 cases. The first event regression invocation exited 1 because
the separate receiver environment lacked jsonschema; explicitly syncing its
contracts group corrected that environment. Current OpenAPI files describe the
existing auth boundaries and group-identity limitations. MET-132's preserved
historical baseline files remain unchanged.

Additional commands/checks: `uvx ruff check --exclude .worktrees .`,
`uvx ruff format --check --exclude .worktrees .`, and `git diff --check`.
The exclude confines local lint to this checkout; CI has no sibling worktrees.
Mixed LF/CRLF additions initially made whitespace checking fail; the first handoff
normalised the changed files. The follow-up below restores original endings in
the five pre-existing CRLF blobs to remove unrelated diff noise. The two other
worktrees remain untouched. PyYAML parsing and assertions
confirmed loopback-only published ports, the read-only hosted gate, exactly one
changed existing job command and unchanged promotion dependencies/other jobs.
The existing pure contract assertion/failure guards also passed **4 tests**.

## CI, acceptance and human evidence

The existing `deployed-contracts` job now invokes `--verify-service-auth`; it
retains the NFR-083 controls and adds auth/real-broker checks before the existing
`build-images → deploy-dev` dependency chain. No secret values or privileged
runner permissions are added. Hosted CI/publication/shared deployment were not
executed here. Shared secret provisioning, finer broker permissions, per-device
identity, JWKS discovery/rotation and production transport security are explicit
limits rather than invented completed infrastructure.

| Acceptance criterion | Code/test/evidence | Status |
|---|---|---|
| 1: actual service calls use documented identity/token/equivalent | Inventory above; payment/validator group tokens; explicit broker credentials/vhost; preserved staff harness exception | Implemented and locally exercised; no unique identity claim for shared groups |
| 2: reject absent/invalid and accept authorised service identity | Requirement-marked tests plus actual clients/broker positive/rejection/restoration observations | Locally passed for changed auth boundaries; unchanged validator CLI logging test failure separately recorded |
| 3: link decisions, implementation, tests and deployment evidence; record limits | This report, service-auth specs, JSON evidence, current/frozen contracts and CI invocation | Evidence provided; hosted CI/shared deployment/human approval not invented |

Human direction/review cannot be represented faithfully by the trailer enum
`none | edited | rewritten`: no human source edits or completed review have been
observed. Leave the final Human-Intervention trailer choice to the human. The
AI-evidence schema is unchanged; unknown effort/review/intervention values stay
`unknown`, and notes record the human's direction and control over commit/push.

## Validation follow-up: baseline reproduction and original line endings

The human requested this investigation before handoff. No validator simulator
application/test code or unrelated logging fix was changed in MET-116.

[Reproduction evidence](nfr-053-validator-logging.json) records every exact argv,
working directory, exit code, stdout/stderr, imported-module path and source hash.
Baseline is commit `5acb76648f41a8136270ee7a72f521a7d4c4206f`. An allowlisted source
snapshot of `simulators/validator-sim` and `packages/metro_common` was created
under a new OS temporary directory **outside the checkout**, using Git blobs.
Dotenv, private-key and secrets paths were excluded before reading any blob.
No branch switch, worktree, stash, commit or product-code edit was used.
The temporary snapshot was removed after the checks.

Both sources used the same existing validator virtualenv Python interpreter and
the same installed dependencies. PYTHONPATH explicitly selected each source's
simulator and metro_common directories; subprocess provenance confirmed those
exact imported files, including the baseline correlation module. Dependency
versions were: 9.2.0, structlog 26.1.0, httpx 0.29.0.

| Source | Target individually | Whole suite | CLI test then target | Target then CLI test |
|---|---|---|---|---|
| Current MET-116 | Exit 0: 1 passed | Exit 1: 4 passed, 1 failed | Exit 1: 1 passed, 1 failed | Exit 0: 2 passed |
| Baseline 5acb766 | Exit 0: 1 passed | Exit 1: 4 passed, 1 failed | Exit 1: 1 passed, 1 failed | Exit 0: 2 passed |

Target: `test_client_forwards_optional_idempotency_key_header`.
Preceding CLI test: `test_cli_validate_outputs_json_with_derived_stop`.
Exact failure in both sources: `ValueError: I/O operation on closed file` from
structlog's PrintLogger while emitting `validation_submitted`.
The client, CLI, test module and correlation module are identical to baseline
(after LF normalisation); the evidence records both hashes.

**Conclusion: independently pre-existing defect expressed as a test-order
interaction, not a MET-116 regression.** `validator_sim/cli.py:53` globally
configures `PrintLoggerFactory(file=sys.stderr)` while the CLI test's capsys
fixture is active. The factory retains that capture stream; the CLI does not
restore the previous global logging configuration. After capsys closes the
stream, the next client log at `validator_sim/client.py:140` uses the stale
factory and raises. Reversing the pair or running the target alone avoids the
stale factory, matching the observed matrix.

Any fix to scope/restore CLI logging configuration and its regression test must
remain separate from MET-116. No skip, xfail, assertion change, logging-error
suppression or fixture workaround was applied here.

Reproduction command forms (the JSON retains fully expanded exact paths):

```powershell
$python = "$taskRoot\simulators\validator-sim\.venv\Scripts\python.exe"
# $source is the main checkout or the reconstructed external baseline snapshot.
$env:PYTHONPATH = "$source\simulators\validator-sim;$source\packages\metro_common"
# Run from a fresh temporary working directory without dotenv files.
& $python -m pytest -c "$source\simulators\validator-sim\pytest.ini" "$source\simulators\validator-sim\tests\test_validator_sim.py::test_client_forwards_optional_idempotency_key_header" -m 'not integration and not system' -q --tb=short
& $python -m pytest -c "$source\simulators\validator-sim\pytest.ini" "$source\simulators\validator-sim\tests" -m 'not integration and not system' -q --tb=short
```

[Line-ending evidence](nfr-053-line-endings.json) records before/after statistics
and functional-content hashes. Original uniform CRLF endings were restored in:

- `apps/ticketing-service/common/auth.py`
- `apps/ticketing-service/common/http.py`
- `apps/ticketing-service/config/settings.py`
- `simulators/payment-sim/config/env.py`
- `simulators/payment-sim/payments/api/auth.py`

All five LF-normalised hashes match the successful deployed source snapshot.
Only endings changed in this follow-up; every functional MET-116 edit remains.
Tracked diff shrank from **425 insertions / 285 deletions** to **167 / 27**.
No repository/global Git whitespace or line-ending policy was changed.

Ruff lint and format checks pass. Default `git diff --check` exits **2** because
it treats the added CR characters in these original CRLF files as trailing
whitespace. The check with explicit CRLF recognition exits **0**, retaining
blank-at-eol, blank-at-eof and space-before-tab checks:

```sh
git -c core.whitespace=blank-at-eol,blank-at-eof,space-before-tab,cr-at-eol diff --check
```

This default-check limitation is reported rather than silently changing Git
configuration or claiming the default check passed.

[Post-restoration checks](nfr-053-followup-checks.json), run with fresh generated
credentials and working directories outside the checkout, observed:

- Ticketing auth/client/broker-config/correlation: **28 passed**, SQLite test
  settings, exit 0. No PostgreSQL concurrency claim is made for this focused rerun.
- Complete payment CI selection: **17 passed**, exit 0.
- Ticketing and payment OpenAPI drift: **both exit 0**.
- `uvx ruff check --exclude .worktrees .`: exit 0.
- `uvx ruff format --check --exclude .worktrees .`: exit 0, 440 files formatted.

Exact test/drift commands and stdout are in the linked JSON; generated temporary
credentials/directories were removed. The preceding real PostgreSQL/AMQP/browser
run remains the deployment evidence; a full deployment was not needlessly rerun
for byte-proven line-ending-only changes.

MET-116 auth validation remains successful, with the separately established
baseline logging defect and default CRLF whitespace-check behaviour recorded as
remaining limitations. Human review/closure is pending. Human intervention and
measured effort remain `unknown`; no human source edits were inferred.

## Final Git scope

Tracked modifications (new files listed separately):

```text
.github/workflows/ci.yml                           |  2 +-
 apps/core-backend/config/env.py                    |  3 +-
 apps/core-backend/config/settings.py               |  1 +
 apps/core-backend/outbox/publisher.py              |  6 ++-
 apps/notification-service/config/env.py            |  3 +-
 apps/notification-service/config/settings.py       |  1 +
 .../notifications/events/consumer.py               |  8 +++-
 apps/ticketing-service/common/auth.py              |  7 +++-
 apps/ticketing-service/common/http.py              | 19 ++++++++-
 apps/ticketing-service/common/schema.py            |  6 ++-
 apps/ticketing-service/config/env.py               |  3 +-
 apps/ticketing-service/config/settings.py          |  1 +
 apps/ticketing-service/outbox/publisher.py         |  6 ++-
 contracts/deployed/Dockerfile                      |  6 ++-
 contracts/deployed/README.md                       |  6 +++
 contracts/deployed/gate.py                         | 47 ++++++++++++++++++++++
 contracts/deployed/probe.py                        |  9 ++++-
 contracts/openapi/payment-sim.v1.json              |  2 +-
 contracts/openapi/ticketing.v1.json                |  1 +
 docs/ai-evidence/log.csv                           |  1 +
 simulators/payment-sim/config/env.py               |  7 ++++
 simulators/payment-sim/config/settings.py          |  4 +-
 simulators/payment-sim/payments/api/auth.py        | 12 +++++-
 simulators/payment-sim/payments/api/schema.py      |  2 +-
 tests/system/distributed-architecture.compose.yml  |  7 +++-
 tests/system/run_distributed_architecture.py       | 24 +++++++++--
 26 files changed, 167 insertions(+), 27 deletions(-)
```

New files (23):

- `.ai/sdd/specs/service-auth/design.md`
- `.ai/sdd/specs/service-auth/requirements.md`
- `.ai/sdd/specs/service-auth/review.md`
- `.ai/sdd/specs/service-auth/tasks.md`
- `apps/core-backend/outbox/tests/test_service_auth.py`
- `apps/notification-service/notifications/tests/test_service_auth.py`
- `apps/ticketing-service/common/tests/test_service_http_auth.py`
- `apps/ticketing-service/outbox/tests/test_service_auth.py`
- `apps/ticketing-service/tickets/tests/test_service_auth.py`
- `contracts/deployed/service_auth_probe.py`
- `docs/testing/nfr-053-attempt-1.json`
- `docs/testing/nfr-053-attempt-2.json`
- `docs/testing/nfr-053-attempt-3.json`
- `docs/testing/nfr-053-attempt-4.json`
- `docs/testing/nfr-053-attempt-4.png`
- `docs/testing/nfr-053-final.json`
- `docs/testing/nfr-053-final.png`
- `docs/testing/nfr-053-followup-checks.json`
- `docs/testing/nfr-053-line-endings.json`
- `docs/testing/nfr-053-service-authentication.md`
- `docs/testing/nfr-053-validator-logging.json`
- `packages/metro_common/metro_common/broker_auth.py`
- `simulators/payment-sim/payments/tests/test_service_auth.py`
