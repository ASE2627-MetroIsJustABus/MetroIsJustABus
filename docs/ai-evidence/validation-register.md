# Validation register: independent checks of AI-generated artefacts (NFR-112)

NFR-112: "AI-generated artefacts shall be validated independently and never assumed correct." Linear:
[MET-151](https://linear.app/metroisjustabus-ase/issue/MET-151).

**Base:** `origin/main` `cf17ac3` (2026-12-10).

**Sources:**
- [`log.csv`](log.csv) (cited as `log.csv L<n>`, the line number in the file);
- commit messages and trailers;
- `docs/testing/*` and `.ai/sdd/specs/*`;
- the public GitHub REST API, read on 2026-12-10 (see "Gaps").

Where a source is silent, this page says **not recorded**. A case where validation found nothing is listed as
**no defect found**. No defect or success is added that a source does not state.

Links: `PR #n` = `https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/n`; commits are short SHAs on
`main` unless marked otherwise.

## 1. Validation controls in place

| # | Control | What it checks | Where it runs | Source |
|---|---|---|---|---|
| C1 | Component unit tests | Each component's own rules, marked with requirement IDs (`@pytest.mark.req`) | Local (`scripts/ci-check.sh`) and CI, one job per component | [AGENTS.md](../../AGENTS.md) test table; [nfr-080-unit-tests.md](../testing/nfr-080-unit-tests.md) |
| C2 | Integration tests | Real PostgreSQL, RabbitMQ and payment-sim, throw-away; a skip fails the run | CI `integration-dev` on the self-hosted dev runner; local `scripts/ci/run-dev-integration.sh` | AGENTS.md "Integration tests" |
| C3 | `scripts/ci-check.sh` | The CI gates on the developer machine before a push: ruff, contracts, deployed-contracts guards, containerisation, pipeline and architecture guards, trailers, gitleaks, bandit, Trivy, `makemigrations --check`, tests of changed components | Local | Commit `753035e`; its spec says PRs failed in CI on gates not run before pushing ([ci-local-check/tasks.md](../../.ai/sdd/specs/ci-local-check/tasks.md) line 6) |
| C4 | CI jobs | Lint (ruff), contracts (OpenAPI/AsyncAPI drift and validation), deployed interface contracts (Compose system run), gitleaks, security (bandit, Trivy), commit trailers, component tests, image build, deploy-dev and verify-dev, promotion gate | GitHub Actions ([ci.yml](../../.github/workflows/ci.yml)); the `main` ruleset requires 10 status checks | [human-intervention.md](human-intervention.md) A1 |
| C5 | Commit-trailer check | Every commit in a PR range carries `Req:` and `Agent:`, plus `Human-Intervention:` when an agent is named | CI job `commit-trailers`; ci-check | [conventions.md](../../.ai/steering/conventions.md); PR #47 (`99a6edc`) |
| C6 | `spec-reviewer` agent | A change against the feature's `requirements.md`/`design.md`, the conventions and the principles; read-only, reports findings | Local, on request | [.claude/agents/spec-reviewer.md](../../.claude/agents/spec-reviewer.md); 13 `review.md` files under `.ai/sdd/specs/` |
| C7 | Planted-violation and broken-rule checks | That a gate or test really fails when its rule is broken: a planted secret for gitleaks; one rule broken per component for the unit tests; static-analysis self-tests | Local; NFR-084 self-test in ci-check | `log.csv` L12 (MET-84), L33 (MET-129); [tests/quality](../../tests/quality/test_nfr084_static_analysis_gates.py) |
| C8 | Live stack runs | Whole flows on disposable stacks: Compose (MET-83 runner and derivatives), docker:dind Swarm, Prometheus alert runs | Local; CI `deployed-contracts` for the Compose system run | `docs/testing/*` evidence JSON (for example [nfr-012-timeouts.md](../testing/nfr-012-timeouts.md)) |
| C9 | Security scanners | ZAP baseline, bandit, Trivy, input tests | CI `security` job; local ZAP | [nfr-055-security.md](../testing/nfr-055-security.md) |
| C10 | Human PR review | At least 1 approving review before merge into `main` | GitHub, since the ruleset (2026-12-07) | [human-intervention.md](human-intervention.md) A1, C2 |
| C11 | Second-tool verification | A different member and tool re-runs checks on another member's AI output (for example `antigravity/gemini-4-hydrogen` re-running tests on `claude-code` PRs) | Local | `log.csv` rows by `xia` (for example L54, L57, L71) |
| C12 | Independent re-check by the planning chat | **Not recorded** in the repository: no file, commit or `log.csv` field shows this check or its results | — | — |

## 2. Register of AI-generated artefacts and their validation

Tool/model come from the `Agent:` trailer of the commit(s) or the `log.csv` row. "Defects" are those the source
states; "n/r" means **not recorded**.

| # | Artefact | Tool / model | Independent validation | Result | Resolution | Source |
|---|---|---|---|---|---|---|
| 1 | MET-91 call timeouts: relays and consumer (PR #68, `c7e5cc5`, `e1228e6`) | claude-code / claude-opus-5-5 | C8 live stack run 1 | **1 defect:** `publish_outbox --once` with RabbitMQ stopped exited 1 with an unhandled `socket.gaierror` (pika raises the resolver error, not an `AMQPError`) | Relays and consumer treat `OSError` as an unavailable broker; a test in each component; final run on fixed code | [nfr-012-timeouts.md](../testing/nfr-012-timeouts.md) "Defect found by the first run"; [run-1 evidence](../testing/nfr-012-timeouts/run-1-before-oserror-fix/results.json) |
| 2 | MET-91, same relay code | claude-code / claude-opus-5-5 | Spec review (who performed it: n/r) | **1 defect:** a connection lost *while publishing* made the relay fail every remaining row and reconnect in-process | The relay stops the pass and exits (CT-05), with tests | Same section of nfr-012-timeouts.md |
| 3 | MET-91 PR #68 | claude-code / claude-opus-5-5 | C4 CI contracts job | **Failed in CI** (the failing detail: n/r) | Led to running the CI gates locally (C3, `753035e`) | [ci-local-check/tasks.md](../../.ai/sdd/specs/ci-local-check/tasks.md) line 6 |
| 4 | MET-84 gitleaks allowlist for test evidence (`e55d976`) | claude-code / claude-opus-5-5 | C10 review of PR #54 | **1 defect:** value-only exemptions too broad (the commit had reported a passing scan) | Corrected in the review-fix task | `log.csv` L10 |
| 5 | MET-84 review fix (PR #54) | claude-code / claude-opus-5-5 | C7 gitleaks in git (commit) mode, with planted 64-hex/UUID values | **1 defect:** line allowlists missed commit scans, because diff lines start with `+` | Optional `+` prefix; PR, MET-116 and MET-172 ranges clean; planted values detected | `log.csv` L12 |
| 6 | MET-84 component boundaries: web proxy (PR #54) | codex / GPT-6 (`5c0e241`) | C10 review, changes requested 2026-12-07 | **1 defect named:** nginx resolves upstreams only at start-up, so a recreated backend breaks the web app. Also evidence-log, gitleaks and report items (count n/r). | Re-resolve and an IP-change test. The PR description item was not done before merge. | [human-intervention.md](human-intervention.md) C2 |
| 7 | MET-92 retry-safety tests (PR #79, `5b46b96`) | claude-code / claude-opus-5-5 (`ba716ff`) | C1 new tests on PostgreSQL | **1 defect in service code:** a validation retry with the same key and a later device time returns 409 (TV-AC-10b; the hash included `usedAt`) | Test kept in the doc, not the branch; fixed in MET-195 | `log.csv` L39; [nfr-013-retry-safety.md](../testing/nfr-013-retry-safety.md) |
| 8 | MET-195 fix: hash only `ticketId` (PR #80, `d782f09`) | antigravity / gemini-4-hydrogen | C10 review of PR #80, changes requested | **2 defects:** unit/integration tests claimed in the PR description were missing; `log.csv` row missing (stale `main` checks also noted) | Tests added (`1b321c9`, TV-AC-10b); merged `040e0bc` | `log.csv` L56 |
| 9 | MET-195 after review (`1b321c9`) | antigravity / gemini-4-hydrogen | C11 re-run: 54 ticketing unit tests, contracts guards, ruff | **No defect found.** Integration tests needing PostgreSQL were left to CI. | — | `log.csv` L57 |
| 10 | MET-98 duplicate-effects probe (`6d37199`) after MET-195 | codex / GPT-6 (probe); antigravity / gemini-4-hydrogen (fix) | Which control detected the conflict: n/r | **1 conflict:** the probe expected 409 for the same key with a later device time; after MET-195 the API answers 200 with the first result | `b1b47e4` (PR #106, "validation conflict"): the probe asserts 200, and checks 409 with a distinct ticketId | Diff of `b1b47e4`; PR #106 title |
| 11 | MET-94 cross-component consistency (`8970b33`) | claude-code / claude-opus-5-5 | C8 live run `met83-cfee0e59f8d4` (relay stopped; consumer stopped) | **0 defects recorded; 2 rework rounds** (a draft test patched the wrong ORM method; a test expected a raised exception where the handler returns 500). **Gap found, not fixed:** notification nacks transient failures to the DLQ without retry or replay tool. | Gap recorded | `log.csv` L48 |
| 12 | MET-127 failure detection (Prometheus rules; `2ac2715`, PR #89) | claude-code / claude-opus-5-5 | C8 live alert run, attempt 1 | **1 defect:** 4 s scrape timeout < 5 s DB connect timeout made `up` flap and delayed firing to +143.9 s. **2 findings not fixed** (service code out of scope): ticket-types returns 500 not 503 during a DB outage; payment-sim logs no correlation_id. | 10 s/8 s scrape; final run fired at +43 s | `log.csv` L49 |
| 13 | MET-145 reproducible dev host (`f6e4f9b`, PR #87) | claude-code / claude-opus-5-5 | C8 docker:dind exercise, attempts 1–3 | **3 defects:** CRLF secret names (script), migration job started before ticketing-db, relative `CreatedAt` comparison (exercise) | Fixed; attempt 3 passed; gap MET-147 recorded | `log.csv` L50 |
| 14 | MET-145 on the PR head | antigravity / gemini-4-hydrogen | C11 re-run of `dind_exercise.py` on another machine | **No defect found** (16/16 services, 0 unapplied migrations, 0 changes on second setup) | — | `log.csv` L71 |
| 15 | MET-196 ticket-type terms validation (`4404a3f`, branch `judigive/met-196-…`, **not on `main`**) | claude-code / claude-opus-5-5 | Detection control: n/r | **1 defect stated in the fix commit:** the staff API stored unknown terms keys, so `{"journey": 3}` created an unlimited ticket | Rejected with 422 plus tests (FR-048, FR-080) on the branch. The link to MET-40 is **not recorded** in any source. | Commit `4404a3f` message |
| 16 | MET-174 contribution snapshot generator (`4872e30`, PR #88) | claude-code / claude-opus-5-5 | Manual check of the output | **1 defect:** PRs merged into stacked bases were counted twice | Fixed before commit | `log.csv` L72 |
| 17 | MET-129 component unit tests in CI (`09904ff`) | claude-code / claude-opus-5-5 | C7 broken-rule check: one rule broken per component | **No defect found in the tests:** 9/9 components failed at least one test when a rule was broken. Running the suites also exposed **1 pre-existing order-dependent validator-sim test** (structlog bound to a closed captured stream). | conftest reset, no assertion changed | `log.csv` L33 |
| 18 | MET-118 web security (`efd4d1a`, PR #63) | claude-code / claude-opus-5-5 (plus codex / GPT-6 in `5d73aa1`) | C9 ZAP, bandit, Trivy; C10 review | **12 findings rows:** 2 fixed (1 of them partly), 2 accepted, 4 deferred, 2 false positives, 2 recorded as follow-up (team decisions). The review approved with non-blocking requests. | As in the findings table | [nfr-055-security.md](../testing/nfr-055-security.md) "Findings"; human-intervention.md C2 |
| 19 | AI evidence setup (PR #47, `3adace5`) | claude-code / claude-opus-5-5 | C10 review | **2 defects:** wrong React web claim in AGENTS.md; rollout impact on commits without trailers not considered | Fixed in 1 iteration | `log.csv` L2 |
| 20 | MET-41 occupancy estimates (PR #57) | antigravity / gemini-4-carbon | C10 review | **6 defects**, for example missing boarding data reported as 0, lost update before the lock | All fixed and verified | `log.csv` L8 |
| 21 | MET-45 capacities (PR #58) | antigravity / gemini-4-carbon | C10 review | **5 defects**, for example past service-date rewrite, 500 on overflow | Fixed; CI pending at the time | `log.csv` L14 |
| 22 | MET-42 boarding attribution (PR #59) | antigravity / gemini-4-carbon | C10 review | **11 defects:** 9 initial, 2 follow-up faults. Also a corrected claim: CI did not run on `6c4b20c`. | Fixes pending CI at the time | `log.csv` L16 |
| 23 | MET-46 occupancy events (PR #60) | antigravity / gemini-4-carbon | C10 review | **8 defects**, including lost counts and events on real PostgreSQL/RabbitMQ and misrouted dead letters | Fixed; approved | `log.csv` L19; human-intervention.md C2 |
| 24 | MET-132 deployed interface contracts (PR #65) | codex / GPT-6; copilot | C1 during development; C4 CI; C10 review | **1 invalid UUID fixture** (L23); **1 ruff formatting** correction (L24); **secret scan failure** in review (`probe.py` host:port read as a key) | Fixed; final CI gates and one deployed run passed | `log.csv` L23–L24; human-intervention.md C2 |
| 25 | MET-137 ticketing migrations (`40bf23f`) | claude-code / claude-opus-5-5 | Migration run (who and how: n/r) | **1 defect:** an AI-generated index name blocked migrations | Renamed in `40bf23f`. Who decided: n/r (no `log.csv` row). | human-intervention.md "Gaps" |

**Not listed: MET-65 review findings.** No source on `main` records review findings for MET-65: PR #42 predates
the review ruleset, no `log.csv` row has task `MET-65`, and no `review.md` names it. The only MET-65 references are
scope notes (`.ai/sdd/specs/staff-usage-indicators/`).

## 3. Defects by detecting control

These are the counts stated in the sources of section 2. A case whose count is not recorded adds nothing to the
number column and is listed in the last column.

| Control | Register rows | Defects stated | Also found, count n/r |
|---|---|---|---|
| C10 Human PR review | 4, 6, 8, 19, 20, 21, 22, 23, 24 | 37 (1+1+2+2+6+5+11+8+1) | #54 evidence-log, gitleaks and report items; #63 non-blocking requests |
| C8 Live stack runs (Compose, dind, alert runs) | 1, 11, 12, 13 | 5 (1+1+3) | MET-94 DLQ gap; MET-127 2 findings not fixed |
| C1 Component tests (incl. new tests) | 7, 17, 24 | 3 (TV-AC-10b; order-dependent validator-sim test; invalid UUID fixture) | — |
| C7 Planted-violation / broken-rule checks | 5, 17 | 1 (allowlist missed commit scans) | MET-129: 9/9 components caught the broken rule (no defect in the tests) |
| Spec review | 2 | 1 | — |
| C4 CI jobs | 3, 24 | 1 (ruff formatting) | MET-91 contracts failure; gitleaks failures in MET-84/MET-118 (ci-local-check tasks.md line 6) |
| C9 Security scanners | 18 | 12 findings rows (2 fixed) | — |
| Manual check of output | 16 | 1 | — |
| Detection control not recorded | 10, 15, 25 | 3 | — |
| C11 Second-tool re-run | 9, 14 | 0 (no defect found) | — |

### By the phase in which it was found

| Phase | Register rows | Defects stated |
|---|---|---|
| Before the PR (agent's own runs: tests, live runs, spec review, planted checks, manual checks) | 1, 2, 5, 7, 11, 12, 13, 16, 17, 24 (L23) | 13 |
| In CI | 3, 24 (L24) | 1 (+ MET-91 contracts failure, count n/r) |
| In PR review | 4, 6, 8, 18, 19, 20, 21, 22, 23, 24 (review) | 37 + 12 security findings rows |
| After merge (integration of separately merged work, or later tickets) | 10, 15, 25 | 3 |

Requirements and design defects found by spec review: row 2 only. Other spec reviews (13 `review.md` files) were not
analysed one by one for this register.

## 4. Limitations

- **Reviews come from few people.**
  - In the PRs whose reviews were read, all reviews are by `jpx2026` (PRs #54–#75, human-intervention.md) or by
    `jpx2026` and `alexwfaustino` (PRs #89–#129).
  - PRs #1–#53 had no reviews.
  - PRs #76–#88 were not read for this page.
  - The ruleset requires 1 approval and no code owner.
- **Approvals with 0 changes requested** in PRs #89–#129: 26 approvals and 2 comments on 20 of the 41 PRs; 21 PRs
  had no review at the time of reading. Whether an approval followed an actual check of the content is not recorded.
- **Defect counts depend on the author writing them down.** `defects_found` is `unknown` in 26 of 102 `log.csv` rows.
  Rows marked `L3`/`none` by the same team member are not independently confirmed.
- **Effort is unmeasured:** `human_minutes` is `unknown` in 101 of 102 rows.
- **Some controls came late:**
  - commit trailers from 2026-12-07 (PR #47);
  - the `main` ruleset and required reviews from 2026-12-07;
  - local CI gates (`ci-check.sh`) from 2026-12-07;
  - component unit tests for every component in CI from MET-129, 2026-12-08.

  Of the 208 non-merge commits on `main`, 118 predate the trailer rule.
- **Some validation was deferred to CI:** 40 of the 45 `partial` rows by `xia` (`antigravity`) say that tools (uv,
  pytest, Docker, gitleaks, Trivy) were not installed or not running locally, or that checks "remain to run" in CI
  (for example L13, L15, L17, L22, L25, L74, L75). The later CI outcome of those exact commits is not linked in the
  rows.
- **The planning-chat re-check (C12)** is not recorded anywhere in the repository.
- **The GitHub API was read partially** (60 requests an hour, unauthenticated). Reviews were read for PRs #89–#129
  only; failing CI jobs for 10 failed runs only. See [process-evidence.md](process-evidence.md).
