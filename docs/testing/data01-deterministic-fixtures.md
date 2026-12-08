# MET-172 / DATA-01: deterministic fixtures and isolated environments

Execution date: 2026-12-07. DATA-01 is verification infrastructure, not an invented
FR/NFR. Related checks exercise NFR-080/081/082/025 and implemented network,
purchase, validation and notification functions.

## Implementation and dependency

Main checkout branch: `codex/MET-172-deterministic-fixtures`, created from
`origin/codex/MET-116-service-auth` at `62c8a494a9eaa2dff4eac37929771e8ef90b1991`.
`origin/main` remained `8aa5302`; the MET-116/MET-132 deployment/auth/contract
tooling is an explicit prerequisite branch dependency. No worktree was created,
no prerequisite silently merged, and no stage/commit/push/issue update performed.
Unrelated `.codex/`, existing worktrees and the unrelated root file are preserved.

[Catalogue, seed/reset commands and expected outcomes](../../tests/fixtures/data01/README.md).
[Requirements](../../.ai/sdd/specs/deterministic-fixtures/requirements.md),
[design](../../.ai/sdd/specs/deterministic-fixtures/design.md),
[authorised tasks](../../.ai/sdd/specs/deterministic-fixtures/tasks.md).

Three native Django JSON fixture files contain 53 core, 4 ticketing and 7
notification records, with UUIDv5 references and explicit timestamps. Each service
owns its models and native `seed_data01` command. The small shared adapter uses
Django deserialization, transaction/row locks and field comparison; no shared
domain models or replacement factory framework. Existing test factories and demo
seed commands remain unchanged. The demo commands' update-or-create behaviour
cannot safely provide immutable, modified-record-refusing fixture semantics.

Fixtures contain two lines with ordered/shared stops, six trips across three
non-overlapping calendar variants, service periods, planned/active disruption
state, three entitlement types, passenger/staff identities and overlapping
subscriptions. No credentials or operational purchase/ticket/outbox/inbox results
are committed. Password hashes are generated/verified at runtime from a fresh file.

Expected results are independently specified in
[expectations.json](../../tests/fixtures/data01/v1/expectations.json). The fixed
business clock is 2026-03-16T08:00:00Z; actual service operations receive the
existing Clock protocol explicitly. JWT expiry/processing metadata remains wall
clock based. March/July Lisbon service-time offsets, single-use exhaustion,
multi-journey remainder and exact hour-pass expiry are checked without relying
on today, staff CRUD screens, fixed ports or wall-clock sleeps.

The existing architecture runner has an optional fixture callback, reusing its
allowlisted source snapshot, generated credentials, Dockerfiles, migrations,
readiness polling and owned cleanup. Ordinary auth/contract/browser mode remains
available; DATA-01 avoids extra web/browser builds. Compose explicitly uses an
empty generated dotenv input; existing dotenv/private-key/secret files are not
read. Core's test container now receives the same fresh broker credential as
the other test roles so its real outbox can publish.

## Observed real PostgreSQL/RabbitMQ verification

Authoritative command, observed **exit 0**:

```sh
uv run tests/system/run_data01.py --confirm-disposable-reset --evidence docs/testing/data01-final.json
```

[Coordinator evidence](data01-final.json) contains the actual semantic results,
physical resource identities and expectation digest. The environment lifecycle
records contain exact build/config/migrate/seed/inspect/publish/reset/cleanup
commands with exit codes, base source revision and compact source snapshot digest:
[first](data01-final-first.json), [second](data01-final-second.json),
[replacement](data01-final-restored.json). These lifecycle records prove setup and
owned cleanup; the coordinator is the fixture/business/isolation assertion result.
No complete environment, generated credential or unnecessary model/log dump is saved.

| Check | Observed result |
|---|---|
| Fresh seed A and B | 53 core + 4 ticketing + 7 notification records created in each |
| Repeated seed | 0 new records in every service; full specified-field snapshots unchanged |
| Wrong seed target | Rejected by all three services, before successful legitimate seeding |
| Fixed-time operations | Three actual purchases through the real HTTP payment client/provider; real validations and core disruption operation |
| Entitlements | Single accepted then NO_JOURNEYS_LEFT, remainder 0; ten-journey type one distinct use + replay, remainder 9; hour pass activated 08:05, accepted 09:04, EXPIRED exactly 09:05 |
| Events and passenger result | Three TicketPurchased + one DisruptionCreated consumed through actual RabbitMQ; passenger inbox HTTP 200 with three ticket confirmations + one targeted change |
| Overlap/redelivery | One logical change notification despite line/stop/trip subscription overlap; real stored event republished, queue drained, four records/inbox items unchanged |
| Distinct physical storage | A/B PostgreSQL/payment volumes are nonempty disjoint sets; separate brokers/networks and dynamic loopback API ports |
| Broker separation | Confirmed A-only canary received in A, absent from B's identically named queue |
| Mutation | Core line deliberately changed; reseed refused and the changed name remained, not overwritten |
| Unsafe reset | Wrong/non-owned targets and missing confirmation refused; live reset checks exact generated target and actual Compose ownership labels |
| Reset/reseed | Only A's complete owned environment destroyed/recreated; full fixture state recovered and identical canonical business outcomes reproduced |
| B survives | Complete specified fixture/issued-ticket/notification state unchanged; B's persistent queued canary survived A's replacement |
| Cleanup | All three final environment lifecycle cleanup commands exited 0; coordinator worker/cleanup failure arrays empty |

Final A: `data01-fa352fd83df6`; B: `data01-8d313adb97e8`; replacement:
`data01-4c87b7a25602`. PostgreSQL and broker behaviour was not mocked. Reset is
environment replacement, not model deletion or `flush` against an arbitrary DB.
There is no arbitrary external target deletion option. Seeding itself is guarded,
repeatable and non-overwriting; operational flow actions are not fixture loading.

Development attempts retained honestly:

- `data01-attempt-1`: exited 1 before container creation because Docker's Linux
  engine was stopped; cleanup invocation also failed against that unavailable
  engine. Docker Desktop was started, then later resource audits checked those IDs.
- `data01-attempt-2`: exited 1 when core's real relay correctly refused absent
  broker credentials. The test-only Compose mount/configuration was corrected;
  both created environments cleaned up with exit 0. No auth check was weakened.
- `data01-attempt-3`: initial positive development run, exit 0, including isolation
  and replacement. The final catalogue subsequently uses just one distinct
  multi-journey validation to avoid selecting an unresolved anti-passback window,
  and strengthens complete-state/storage comparisons. It is not substituted for
  the final authoritative v1 result above.

Those attempt coordinator and per-environment JSON files are retained. The final
native fixture definitions and expected outcomes, not an old prototype, define v1.

## Focused and regression checks

Observed checks:

- Guard and contract assertion tests: **8 passed**, exit 0 (four DATA-01 reset
  cases plus four inherited contract/failure guards).
- Core fixture safety tests: **2 passed**, exit 0; full core non-integration/system
  regression selection: **175 passed**, exit 0.
- Notification non-integration/system regression selection: **109 passed,
  2 deselected**, exit 0. Deselected pre-existing integration/system cases are
  not counted as fixture interaction evidence; real DATA-01 dependencies ran above.
- Four generated-contract drift checks: all exit 0. Existing HTTP regression:
  **4 cases passed**; existing schema-only event regression: **3 cases passed**,
  both exit 0. These limited checks are distinct from the deployed DATA-01 proof.

Exact guard/contract invocations:

```sh
uv run --no-project --python 3.13 --with pytest --with cryptography --with 'jsonschema[format]>=4.23,<5' python -m pytest tests/system/tests/test_data01_safety.py contracts/deployed/tests -o 'pythonpath=. tests/system' -o 'markers=req: Requirement traceability' -q
uv run --locked --project apps/ticketing-service --group contracts python contracts/generate_openapi.py --check
uv run --locked --project simulators/payment-sim python contracts/generate_openapi.py --service payment-sim --check
uv run --locked --project packages/metro_common --group contracts python contracts/generate_events.py --check
uv run --locked --project packages/metro_common --group contracts python contracts/generate_events.py --asyncapi --check
uv run --locked --project apps/ticketing-service --group contracts python contracts/check_payment_contract.py
uv run --locked --project apps/ticketing-service --group contracts python contracts/check_event_contract.py
```

Core/notification regressions used the existing prepared component virtualenv
Python (`.venv/Scripts/python.exe -m pytest`), the component's `pytest.ini`, absolute
component path and `-m 'not integration and not system' -q`. They ran from fresh
temporary working directories with generated SECRET_KEY_FILE/POSTGRES_PASSWORD_FILE,
allowed localhost/testserver and `config.test_settings`; no existing dotenv input.
This avoids generating new untracked lockfiles. The small initial core fixture
test used the same settings/temporary-file setup and `uv run --project <core>
--group dev pytest .../network/tests/test_data01.py --no-migrations -q`.

The existing non-fixture auth/contract/browser regression passed (exit 0),
including the PostgreSQL ticketing CI selection, auth checks, intentional contract
failures and restoration, and Chromium purchase-to-inbox flow. Cleanup exited 0.
The concise results are in [data01-regressions.json](data01-regressions.json).
Command: `uv run tests/system/run_distributed_architecture.py --verify-service-auth --evidence <temporary-directory>/evidence.json`. No whole-repository test-suite or hosted-CI success is inferred.

## CI and secret scanning

The existing hosted, read-only `deployed-contracts` job adds reset guards and the
focused DATA-01 runner, preserving its original auth/contract steps and upload.
It still gates `build-images → deploy-dev`. No other job or shared deployment
service is changed. Hosted Actions and real shared dev/prod were not executed.

The scanner is exactly CI-pinned **Gitleaks 8.30.1**. The official Windows archive
was verified against release checksum
`d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e`;
the release manifest's Linux checksum was cross-checked against CI's pinned value.
The executable's `version` command observed 8.30.1.

CI-equivalent prospective main-target PR history command, observed **exit 0**:

```sh
gitleaks git --redact -v --log-opts="--no-merges origin/main..HEAD" .
```

It scanned **six commits**, no findings. A metadata audit established 60 changed
paths and zero dotenv/private-key/secrets paths before approval of Git-only input.
The first invocation was automatically rejected due to possible protected-file
reads; inspection established its actual Git-log input scope and the retry was
approved. No protected files were read to establish that proof.

Because MET-172 is deliberately uncommitted, a supplemental `gitleaks stdin`
scan covers actual tracked diffs and complete new task files, with explicit path
validation before reading. It excludes unrelated worktrees, `.codex`, dotenv,
private-key and secrets paths. The current repository config/built-in rules remain
enabled; no broad evidence exemption, disabled rule or new allowlist is used.
The final supplemental scanner report is empty (no findings), including the
report, evidence row and JSON artefacts. A Windows console encoding error affected
printing the scanner output after execution; the redacted JSON report was inspected.

## Final handoff checks

Ruff check passed; Ruff format check reports 456 files already formatted (existing
unrelated worktrees excluded). CI YAML parses and comparison with HEAD confirms
only the two DATA-01 steps changed. Real Compose configuration validation ran in
the environment lifecycle commands. Default `git diff --check` flags the preserved
CRLF on one added ticketing settings line; the CRLF-aware equivalent passes:
`git -c core.whitespace=blank-at-eol,blank-at-eof,space-before-tab,cr-at-eol -c core.safecrlf=false diff --check`.
Original settings endings are preserved instead of normalising unrelated lines.

[Cleanup audit](data01-cleanup.json): no containers, networks or volumes remain
under any of the eleven generated DATA-01/auth-regression project labels.
Tracked diff stat: 10 files changed, 100 insertions, 26 deletions. New files are
native fixtures, independent expectations, seed/inspection/scenario commands,
shared seed/clock adapter, safety tests, coordinator, specs, runbook and actual
JSON evidence. Git diff stat excludes these untracked new files; see the inventory
below. Unrelated untracked paths remain untouched.

## Acceptance and unresolved prerequisites

| Criterion | Status and evidence |
|---|---|
| 1: version compact network/calendars/trips/disruptions/types/identities | Implemented; native definitions, independent expectations, real fresh/repeated seeds and actual selectors/role logins |
| 2: known ticket/subscription/event/occupancy outcomes after assumptions | Ticket/subscription/event outcomes observed; **occupancy portion blocked/provisional** until A-03 approval and occupancy implementation exist; no fabricated allocation/counts |
| 3: document commands/clocks/roles/resources; no real data/credentials | Catalogue/runbook + generated runtime secrets, physical resource checks and redacted evidence |
| 4: explicit provisional assumptions and reusable/resettable isolation | Guard tests, mutation refusal, real concurrent A/B comparison, broker canaries and guarded replacement |

A-04 and A-06 are approved. A-01/A-02/A-07 remain proposed records: existing
non-overlapping calendar conditions, roles and operations are exercised without
claiming approval of unresolved precedence/source/role policy. No transfer or
anti-passback window is invented. Occupancy assertions are explicitly excluded.
Email is disabled here; SMTP delivery is not implemented/verified by this task.
Worker images inherit an API HTTP healthcheck; actual message consumption, rather
than that worker health flag, establishes readiness for these checks.

The fixture/isolation foundation is ready for human review; full DATA-01 closure is not claimed while occupancy prerequisites remain.
The human supplied direction and controls review/commit/push. No human edits,
approval or measured effort are invented; the evidence row leaves those values
unknown and no submission is performed.

## New-file inventory

- `.ai/sdd/specs/deterministic-fixtures/design.md`
- `.ai/sdd/specs/deterministic-fixtures/requirements.md`
- `.ai/sdd/specs/deterministic-fixtures/review.md`
- `.ai/sdd/specs/deterministic-fixtures/tasks.md`
- `apps/core-backend/network/data01.py`
- `apps/core-backend/network/fixtures/data01-v1.json`
- `apps/core-backend/network/management/commands/seed_data01.py`
- `apps/core-backend/network/tests/test_data01.py`
- `apps/notification-service/subscriptions/data01.py`
- `apps/notification-service/subscriptions/fixtures/data01-v1.json`
- `apps/notification-service/subscriptions/management/commands/seed_data01.py`
- `apps/ticketing-service/ticket_types/data01.py`
- `apps/ticketing-service/ticket_types/fixtures/data01-v1.json`
- `apps/ticketing-service/ticket_types/management/commands/seed_data01.py`
- `docs/testing/data01-attempt-1-first.json`
- `docs/testing/data01-attempt-1-second.json`
- `docs/testing/data01-attempt-1.json`
- `docs/testing/data01-attempt-2-first.json`
- `docs/testing/data01-attempt-2-second.json`
- `docs/testing/data01-attempt-2.json`
- `docs/testing/data01-attempt-3-first.json`
- `docs/testing/data01-attempt-3-restored.json`
- `docs/testing/data01-attempt-3-second.json`
- `docs/testing/data01-attempt-3.json`
- `docs/testing/data01-cleanup.json`
- `docs/testing/data01-deterministic-fixtures.md`
- `docs/testing/data01-final-first.json`
- `docs/testing/data01-final-restored.json`
- `docs/testing/data01-final-second.json`
- `docs/testing/data01-final.json`
- `docs/testing/data01-regressions.json`
- `packages/metro_common/metro_common/testdata.py`
- `tests/fixtures/data01/README.md`
- `tests/fixtures/data01/v1/expectations.json`
- `tests/system/data01.py`
- `tests/system/run_data01.py`
- `tests/system/tests/test_data01_safety.py`
