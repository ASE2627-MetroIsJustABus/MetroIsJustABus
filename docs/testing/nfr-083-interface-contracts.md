# MET-132 / NFR-083: independently deployed interface contracts

Requirement: “Interface and contract tests shall verify interactions between
independently deployed components.” Local execution date: 2026-12-07.

## Source and design

Worktree: `.worktrees/MET-132-interface-contracts`, branch
`codex/MET-132-interface-contracts`, based on `origin/main` at
`8aa5302375990cbf66b56aee59431c9c75e8fa36`. The required purchase, relay, consumer,
web and migration implementations exist on this base; no prerequisite branches
were merged or cherry-picked. No staging, commit, push, PR or shared deployment.

The existing [HTTP check](../../contracts/check_payment_contract.py) stubs the
payment operation and uses an in-process transport. The existing
[event check](../../contracts/check_event_contract.py) exchanges a synthetic
producer message with a schema-only receiver. They remain useful regressions,
but cannot prove actual broker delivery, payment persistence or notification
consumer compatibility. An inherited successful browser demonstration alone
also cannot establish incompatible-release detection.

The [existing deployment runner](../../tests/system/run_distributed_architecture.py)
now has `--verify-contracts`, calling [the focused gate](../../contracts/deployed/gate.py).
It reuses the existing Compose infrastructure, application Dockerfiles and
service-owned stores. The [fixed probe](../../contracts/deployed/probe.py) invokes
the production ticketing HTTP client over TCP. Request/response hooks only inspect
real traffic. For events it buys a ticket over HTTP, binds an exclusive audit
queue before the purchase, captures the actual outbox relay message, and verifies
the real notification API's persisted result. The subsequent Chromium purchase,
outbox commit-before-relay, redelivery and single-charge checks still run.

Temporary source overlays remove `paymentId` from the provider response or
`passengerId` from the producer payload. Each separately tagged candidate replaces
only its API service; the consumer implementation and probe image stay fixed.
Readiness must succeed before the same probe runs. The gate requires exit 2 and
the exact expected missing-field assertion, then restores the compatible image
and requires exit 0. For the event candidate it additionally requires actual DLQ
delivery and zero corresponding inbox/notification rows in the receiver's store.
Infrastructure failures cannot count as successful negative controls.

## Interface inventory and coverage

| Actual consumer → provider/producer | Supported declaration | Coverage and exclusions |
|---|---|---|
| Ticketing payment client → payment-sim | [Payment API v1, document 1.0.0](../../contracts/openapi/payment-sim.v1.json) | New real client/provider TCP tests with real SQLite payment storage: approval 200, decline 200/reason, simulated error 500→UNCERTAIN, changed idempotent request 409→UNCERTAIN, malformed request 400/VALIDATION_ERROR; request/response field/type/UUID checks; incompatible response and restoration. Not every declared error status or timing failure. |
| Notification consumer ← ticketing relay | [TicketPurchased v1](../../contracts/events/ticket-purchased.v1.schema.json), [AsyncAPI v1](../../contracts/events/ticketing.asyncapi.v1.json); `metro.events`, `ticketing.ticket.purchased` | New actual purchase → transactional outbox → production relay → RabbitMQ → production consumer → persisted passenger inbox. Envelope, payload, correlation, AMQP messageId/persistence and ticket identity checked. Missing passengerId candidate rejected and restored. |
| Ticketing/notification JWT validation ← core identity | Real core RS256 tokens, configured issuer and mounted public key; [`common/auth.py`](../../apps/ticketing-service/common/auth.py) | Real registration/login and subsequent authorized purchase/inbox calls exercise current token interoperability. No preserved JWT/JWKS compatibility baseline, auth mutation, rotation or complete claim/error matrix. Core exposes `/api/core/v1/auth/jwks`; consuming services currently use configured public-key files, not automatic JWKS fetching/cache. |
| Browser web → core/ticketing/notification APIs | Web's committed generated TypeScript API definitions; ticketing `/api/ticketing/v1` | Existing actual Chromium registration/login/purchase/inbox/sign-out is rerun. This is flow regression coverage, not independent historical web-client compatibility. Core/notification generated definitions are under `apps/web/src/api/generated/`; no corresponding committed central OpenAPI files were found. |
| Notification ← core domain events | Core Pydantic v1 event classes in [`metro_common/events/core.py`](../../packages/metro_common/metro_common/events/core.py); core outbox publishers | Implemented disruption, trip, schedule/network events and notification dispatch have component tests (e.g. FR-064/FR-069/FR-093). No deployed negative-control matrix or frozen JSON schemas added here; explicitly excluded from this focused gate. |
| Validator simulator → ticketing; disruption simulator → core | Real HTTP clients in `simulators/validator-sim/validator_sim/client.py` and `simulators/disruption-sim/disruption_sim/client.py` | Existing simulator/component tests; not run as independently deployed compatibility pairs by this gate. |
| Future occupancy and other proposed worker interfaces | Architecture proposals | No occupancy-service implementation exists in this base. No claimed contract/deployment evidence for planned interfaces, TicketValidated consumers or external e-mail delivery. |

## Version and compatibility matrix

No trustworthy released image/version baseline was established. `git tag --list`
returned no tags; registry/deployed release history was not verified. These are
**preserved initial consumer expectations**, not released-version compatibility.
The frozen files in [contracts/deployed/baselines](../../contracts/deployed/baselines)
are copies from base revision `8aa5302`; generators do not update them.

| Fixed expectation/consumer | Provider/producer candidate | Expected outcome |
|---|---|---|
| Preserved payment API v1 + real ticketing client | Current payment-sim source | Pass |
| Same image and expectations | Temporary payment-sim image omitting required paymentId | Fail specific contract assertion |
| Same image and expectations | Restored original payment-sim image | Pass |
| Preserved TicketPurchased v1 + unchanged real notification consumer | Current ticketing purchase producer/relay | Pass and persisted confirmation |
| Same probe/receiver | Temporary ticketing image omitting required passengerId | Fail schema assertion; real receiver dead-letters without processing |
| Same probe/receiver | Restored original ticketing image | Pass and persisted confirmation |
| Already released consumers, v2 APIs/events, rolling upgrade/rollback | Any | Not established; no compatibility claim |

Payment OpenAPI uses the existing JSON Schema-compatible Draft 4 subset with
reference resolution and format checking; this is not a general OpenAPI 3.0
validator for every keyword (notably nullable/readOnly). Events use Draft 2020-12.
Historical baseline files must not be regenerated alongside an incompatible
candidate to make it pass. Supporting a new version requires deliberate review.

## Reproducible commands and evidence

From the worktree root; Docker server observed: **29.9.3**. Each run generates
fresh credentials/keys in its own temporary directory, publishes host ports only
on `127.0.0.1`, migrates the databases, and removes its Compose containers,
network, volumes and image tags in `finally`. No existing dotenv/private-key or
secret values are inputs. Images use `met83/` names to reuse the existing harness.

```sh
# Initial implementation verification: observed exit 0.
uv run tests/system/run_distributed_architecture.py --verify-contracts --evidence docs/testing/nfr-083-attempt-1.json

# Top-level gate rejection: observed exit 1; probe exit 2 (expected).
uv run tests/system/run_distributed_architecture.py --verify-contracts --contract-candidate http --evidence docs/testing/nfr-083-gate-rejection.json

# Final restored verification: observed exit 0.
uv run tests/system/run_distributed_architecture.py --verify-contracts --evidence docs/testing/nfr-083-final.json
```

[Initial evidence](nfr-083-attempt-1.json) records both interactions' child exit
codes **0 → 2 → 0** and the successful subsequent browser/redelivery flow.
[Gate rejection evidence](nfr-083-gate-rejection.json) records the deliberately
broken initial provider failing its ordinary baseline check, before any browser
flow. Exact observed assertions:

```text
PAYMENT_RESPONSE_CONTRACT: 'paymentId' is a required property
EVENT_CONTRACT: 'passengerId' is a required property
DEPLOYED_CONTRACT_GATE: PAYMENT_RESPONSE_CONTRACT: 'paymentId' is a required property
```

[Final evidence](nfr-083-final.json), project `met132-4b2063e07867`, observed:

| Interaction | Baseline | Incompatible | Restored |
|---|---|---|---|
| Real payment client/provider | Exit 0 | Exit 2, missing paymentId assertion | Exit 0 |
| Real producer/relay/receiver | Exit 0, persisted inbox | Exit 2, missing passengerId assertion; DLQ and zero processed records | Exit 0, persisted inbox |

The final runner exited **0**, Chromium exited **0**, the subsequent redelivery
kept exactly one record for that browser purchase, and the second relay pass
reported `published=0, failed=0`. Cleanup exited **0** for all three runs. Docker
label queries confirmed no task containers/networks/volumes remain; final image
tag inspection confirmed all final-run baseline/probe/candidate tags are gone.
No generated JWT or private-key material was found in the saved JSON evidence.
The [final screenshot](nfr-083-final.png) shows the actual browser purchase and
matching ticket confirmation; it supports the flow regression, not historical
compatibility by itself.

Final runtime image IDs (SHA-256; full provenance also in JSON):

| Image role | Digest |
|---|---|
| Fixed probe | `18e5259b72208a0f378086092e2737e90ed31b38b4b73d31abea320a46a7f2e3` |
| Payment compatible/restored | `74015b8eddfbce190008f087a4fcb49fddeb9ae83c7343b703811cc72b02a1d4` |
| Payment incompatible | `1e6397a13a963cee42c898ff0d552cbcf22793bbe5c3210d4be34bec1fcca161` |
| Ticketing compatible/restored | `b097180aded2768b85d611619283ddffb3b9cbe7b9a8ce6d4b01849bc3f1870c` |
| Ticketing incompatible | `29323f3171948cbc6fec1e48ab6faf49fb5dc87b5e6a6eeaae9bd614a0ba609c` |

Frozen payment expectation SHA-256:
`c76527139e570ad72d9ffaf8ecbd033814034ab6c9297e289ed34914d371e17f`.
Frozen event expectation SHA-256:
`f84b08b1e82bcf17f016ddd9241d0517a14d4e3ee39f92b430fb1ed250d0fad1`.
Byte comparisons confirmed both still match their original committed contracts.

The JSON command arrays contain exact Docker build/Compose/probe/migrate/cleanup
arguments and observed exit codes, including the unique task project names and
temporary overlay paths. They also record base revision, uncommitted file list,
source SHA-256 manifest, runtime container/image IDs and candidate overlay hashes.
`deployed_contracts.phases` records every baseline/candidate/restoration result;
`candidates` identifies the changed file and before/after hashes. Final evidence
also records the fixed probe image ID and frozen expectation hashes. This
identifies source beyond the uncommitted branch HEAD without inventing a commit.
The executable probe, gate, test Dockerfile and runner hashes were compared
against the final working tree and match. Documentation and the live evidence
row were completed after the runtime source snapshot.

Focused checks executed:

```sh
uv run --no-project --python 3.13 --with pytest --with 'jsonschema[format]>=4.23,<5' python -m pytest contracts/deployed/tests -o pythonpath=. -o 'markers=req: Requirement traceability' -q
uvx ruff check .
uvx ruff format --check .
uv sync --locked --project packages/metro_common --group contracts
uv sync --locked --project apps/ticketing-service --group contracts
uv sync --locked --project simulators/payment-sim
uv run --locked --project apps/ticketing-service --group contracts python contracts/check_payment_contract.py
uv run --locked --project apps/ticketing-service --group contracts python contracts/check_event_contract.py
uv run --locked --project packages/metro_common python contracts/generate_events.py --check
uv run --locked --project packages/metro_common python contracts/generate_events.py --asyncapi --check
uv run --locked --project apps/ticketing-service python contracts/generate_openapi.py --check
uv run --locked --project simulators/payment-sim python contracts/generate_openapi.py --service payment-sim --check
```

Focused tests: **4 passed**, no skips. The first development run had 3 passes and
1 failure because the synthetic approval fixture used a non-UUID paymentId; the
fixture was corrected to a valid UUID. No validation was weakened. Existing HTTP
regression: **4 cases passed**, with stubbed payment operation. Existing event
regression: **3 cases passed**, schema-only receiver. Those limited regressions
are distinct from the real deployed results above.
All four generator drift checks exited **0**. Final Ruff lint exited **0**
(`All checks passed!`); format check exited **0** (`427 files already formatted`).
`git diff --check` exited **0**. The first sandboxed attempt to append the evidence
row could not access uv's interpreter cache; it wrote no row. The subsequent
direct patch added one row, verified by CSV parsing, with human effort and
validation result left `unknown`.

## CI gate and promotion

[CI](../../.github/workflows/ci.yml) adds `deployed-contracts` on the existing
pull_request/push triggers, a read-only hosted runner, no deployment credentials,
and checkout with `persist-credentials: false`. It runs the focused assertions
then the same deployed gate, preserving redacted evidence even on failure.

The dependency chain is **deployed-contracts → build-images → deploy-dev**.
`build-images` publishes SHA-tagged backend images on push to main only; it now
requires this gate, so a failed contract test blocks that publication and the
existing dev deployment. No other existing job logic or deployment service was
changed. Local PyYAML parsing and graph assertions verified this dependency chain,
least privilege and equality of all other pre-existing jobs against HEAD.

Actual GitHub Actions execution, registry publication and self-hosted dev
deployment were not run. No production promotion job or real rolling deployment
was exercised. The gate verifies builds from the same source, not a pulled GHCR
artifact with byte-identical digest; future artifact-promotion verification and
released consumer matrices remain separate work.
No dev-VM deployment evidence exists yet: the current dev stack lacks RabbitMQ,
relays and web; this limitation is tracked by MET-147.

## Acceptance status and limits

| Criterion | Implementation/evidence | Status |
|---|---|---|
| 1: interactions between separately deployed components | Real payment HTTP client/provider; real purchase/relay/RabbitMQ/notification path; [probe](../../contracts/deployed/probe.py), local JSON evidence | Implemented and observed locally |
| 2: incompatibility fails; versions documented | Same probe exits 0→2→0 for HTTP and event; preserved initial matrix above | Implemented and observed locally |
| 3: candidate caught before promotion | Local outer gate rejection exit 1; CI needs chain prevents image publication/deploy after failure | Locally verified; hosted CI execution pending |

No all-interface, released-version, JWKS rotation, shared-dev, production rollout,
TLS/Traefik or performance/reliability-SLA claim is made. Dependency/base image
downloads still require registry/package access. Human review/closure is pending.

MET-132 is ready for human review against the supplied environment-neutral
acceptance criteria. All three criteria have local observed evidence; hosted CI
and actual promotion remain unexecuted. [AI evidence](../ai-evidence/log.csv)
contains one live MET-132 row; no human review has been invented.
