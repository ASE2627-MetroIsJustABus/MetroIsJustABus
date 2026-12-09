# Working agreement — MetroIsJustABus

MET-168 (PLAN-01). Covers repository workflow, component ownership, definition of done and agent evidence.
Evidence snapshot: `origin/main` at `ec050cb` (2026-12-07) and the GitHub API for PRs #1–#54.
Rules live in the linked files; this document only connects them and records what practice shows.

## 1. Repository and workflow

**Repository:** https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus, default branch `main`.

**Branches.** [conventions.md](../../.ai/steering/conventions.md) (Git and traceability) asks for
`feat/{component}-{short-name}`, `fix/...`, `chore/...`. Practice in the 54 PRs differs:

| Pattern | PRs | Example |
|---|---|---|
| `MET-<n>` or `MET-<n>-<text>` | 47 | `MET-107`, `MET-137-deploy-migrations` |
| `chore/...` | 3 | `chore/ci-dev-docker-prune` |
| `feat/MET-<n>-...` | 2 | `feat/MET-83-distributed-architecture` |
| `fix/...` | 1 | `fix/deploy-private-ghcr` |
| `codex/...` | 1 | `codex/MET-84-component-boundaries` |

Commit subjects are also mixed: `MET-<n>: ...` and Conventional Commits such as `feat(ticketing): ...`.
Which form is the rule is an open point (section 5).

**Pull requests** target `main`. Per conventions.md, a PR lists the requirement IDs it covers, the tests that
verify them and the contract files it changes, and the pipeline must pass before merge.

**Review rule.** [.github/CODEOWNERS](../../.github/CODEOWNERS) lists all five owners (`@judigive-prog`,
`@Lostirsan`, `@alexwfaustino`, `@jpx2026`, `@Eevuskha`) on every path, so a change needs approval from one
owner who is not the author. That only works with branch protection "Require review from Code Owners".
**Practice:** the GitHub API reports `main` as not protected, with no required checks and no rulesets,
and none of the 52 merged PRs has a GitHub review. See section 5.

**CI** ([ci.yml](../../.github/workflows/ci.yml)) runs on pull requests to `main` and on pushes to `main`:

| Job | Name in GitHub | Runs on |
|---|---|---|
| `lint` | Lint and format (ruff) | PR, push |
| `contracts` | Versioned interface contracts (NFR-006) | PR, push |
| `secret-scan` | Secret scan (gitleaks) | PR, push |
| `commit-trailers` | Commit trailers (NFR-110 to NFR-114) | PR only |
| `test-metro-common`, `test-disruption-sim`, `test-payment-sim`, `test-ticketing`, `test-core`, `test-notification` | Tests (...) | PR, push |
| `build-images` | Build image (...) | needs every job above except `commit-trailers` |
| `deploy-dev` | Deploy to dev | push to `main` only, self-hosted runner, environment `dev` |
| `verify-dev` | Verify dev deployment (NFR-093) | push to `main` only, after `deploy-dev`, self-hosted runner, environment `dev` |
| `pipeline-guards` | Pipeline gate and artefact guards (NFR-091) | PR, push (runs `tests/pipeline`: NFR-091 and NFR-093) |
| `gate`, `deploy-prod` (`promote-prod.yml`) | Promotion gate, Deploy to production | after CI of a push to `main`; prod runner, environment `production` (MET-141) |
| `integration-dev` | Integration and system tests (dev VM) | push to `main` only, self-hosted runner, environment `dev`; needs `build-images` ([environments.md](../deploy/environments.md)) |

None of these is configured as a *required* status check in GitHub today. `apps/web` has no CI job.

**Build and test:** [AGENTS.md](../../AGENTS.md) (Commands) for the Python components;
[apps/web/README.md](../../apps/web/README.md) for the web app; [contracts/README.md](../../contracts/README.md)
(Reproduce) for contract generation and checks.

**Where things live**

| What | Path |
|---|---|
| Product, principles, conventions, stack | [.ai/steering/](../../.ai/steering/) |
| Architecture and component boundaries | [component-boundaries/design.md](../../.ai/sdd/specs/component-boundaries/design.md), [domain-data-ownership/design.md](../../.ai/sdd/specs/domain-data-ownership/design.md), [tech-stack.md](../../.ai/steering/tech-stack.md) |
| Feature specs (requirements, design, tasks, review) | [.ai/sdd/specs/](../../.ai/sdd/specs/) |
| Assumption decisions (A-xx) | [.ai/steering/decisions/](../../.ai/steering/decisions/) |
| Other decision records | [docs/decisions/](../decisions/) |
| Interface contracts (OpenAPI, events, AsyncAPI) | [contracts/](../../contracts/) |
| Test and verification evidence | [docs/testing/](../testing/), [docs/benchmarks/](../benchmarks/) |
| Deployment (dev Swarm stack) | [deploy/stack/dev.yml](../../deploy/stack/dev.yml), `deploy-dev` job in ci.yml |
| Local container environment (every component and supporting service, NFR-096) | [deploy/compose/](../../deploy/compose/README.md), `containerisation` job in ci.yml |
| AI evidence | [docs/ai-evidence/](../ai-evidence/) |

## 2. Component ownership

**Proposed from repository history - to be confirmed by the team.** Primary owner = most non-merge commits on
the path; backup reviewer = second most. Where the path has only one author, there is no backup by evidence.
Names are git author names. GitHub handles are given only where the history links them (same commit e-mail,
or a GitHub noreply address containing the handle).

| Component | Proposed primary owner | Proposed backup reviewer | Evidence (non-merge commits on `origin/main`; other sources) |
|---|---|---|---|
| `apps/core-backend` | João Pedro Xia (`@jpx2026`) | — (no second author) | Xia 46; ADRs A-01/A-02/A-03/A-07/A-14 author "Core Backend Lead" |
| `apps/ticketing-service` | Elizabeth Kokkonen (handle unconfirmed) | João Pedro Xia (`@jpx2026`) | Kokkonen 19, Xia 8, Lostirsan 4, judit.giner 3, Faustino 1; validation PRs #15, #21, #29–#41 opened by `@Eevuskha` |
| `apps/notification-service` | Alexandre Faustino (`@alexwfaustino`) | João Pedro Xia (`@jpx2026`) | Faustino 13, Xia 7, Lostirsan 2, judit.giner 1; ADR A-06 decider "M4 - Notification & Occupancy" |
| `apps/occupancy-service` | — | — | Not in the repository; ADR A-06 names Alexandre Faustino for "Notification & Occupancy" |
| `apps/web` | Lostirsan (`@Lostirsan`) | — (no second author) | Lostirsan 1 (MET-83, PR #51) |
| `packages/metro_common` | João Pedro Xia (`@jpx2026`) | — (tie: judit.giner 1, Lostirsan 1) | Xia 3, judit.giner 1, Lostirsan 1 |
| `simulators/payment-sim` | — (tie) | — (tie) | judit.giner 3, Lostirsan 3, Xia 1 |
| `simulators/disruption-sim` | João Pedro Xia (`@jpx2026`) | — (no second author) | Xia 2 (MET-76, PR #10) |
| `simulators/validator-sim` | Elizabeth Kokkonen (handle unconfirmed) | — (no second author) | Kokkonen 3 |
| `contracts/` | João Pedro Xia (`@jpx2026`) | Elizabeth Kokkonen (handle unconfirmed) | Xia 3, Kokkonen 2, Lostirsan 1, Faustino 1 |
| `.github/workflows/` (CI/CD) | João Pedro Xia (`@jpx2026`) | Lostirsan (`@Lostirsan`) | Xia 6, Lostirsan 5, judit.giner 4 |
| `deploy/` | — (tie) | — (tie) | judit.giner 1, Lostirsan 1, Xia 1 |
| `.ai/sdd/specs/` | — (tie) | — (tie) | Lostirsan 3, Xia 3, judit.giner 2, Faustino 2 |

Counts: `git log origin/main --no-merges --format='%an' -- <path>`, with "Xia", "xia", "João Pedro Xia" and
"jpx2026" merged (one shared commit e-mail). PR authors: GitHub API `pulls?state=all`.
Unconfirmed links: Elizabeth Kokkonen ↔ `@Eevuskha` (her commits appear only in PRs opened by `@Eevuskha`)
and judit.giner ↔ `@judigive-prog`. Linear assignees were not used.

## 3. Definition of Done

An issue is done when every applicable item holds. Each item names how to check it.

| # | Item | How to verify |
|---|---|---|
| 1 | Merged through a PR to `main`, approved by a code owner who is not the author | PR page: an "Approved" review from another CODEOWNERS member before the merge |
| 2 | CI green on the PR's last commit | PR checks: all jobs in section 1 passed (none skipped by failure) |
| 3 | Each requirement ID the issue covers has a test with `@pytest.mark.req("<ID>")` that passes in CI (or a recorded manual verification where no automated test is possible) | `grep -rn 'req("<ID>")'` in the PR; CI test job log |
| 4 | Contracts regenerated and committed if an HTTP or event interface changed | `contracts` job green; PR lists the changed files under `contracts/` |
| 5 | Every commit carries `Req:` and `Agent:`, plus `Human-Intervention:` when `Agent:` is not `none` | `commit-trailers` job green |
| 6 | Delegated AI work has one row in `docs/ai-evidence/log.csv` | Row with the issue's `task_id` and the PR in `pr_or_commit` |
| 7 | Operational impact handled: migrations added (never editing merged ones), new configuration and secrets documented, deployment changes made or tracked in a linked issue | PR description; `deploy/` diff or linked issue |
| 8 | Known limitations and pending evidence recorded | Section in the PR description, spec `review.md` or a `docs/testing/` page |
| 9 | No unresolved critical blocker | Linear: no open "blocked by" relation and no open critical finding on the PR |
| 10 | Linear issue linked to the PR with its evidence, and moved to Done only after the merge | Linear issue: PR link, evidence links, Done date not before the merge date |

## 4. Agent context and evidence

- **Context:** agents start at [AGENTS.md](../../AGENTS.md), which routes to the steering files, the decisions
  and the feature folder in `.ai/sdd/specs/<feature>/`. [CLAUDE.md](../../CLAUDE.md) only imports AGENTS.md.
  The read-only reviewer is [.claude/agents/spec-reviewer.md](../../.claude/agents/spec-reviewer.md); tool
  permissions are in [.claude/settings.json](../../.claude/settings.json).
- **When an agent must stop and ask:**
  - a requirement depends on an open assumption ([principles.md](../../.ai/steering/principles.md), 11);
  - scope is unclear (principle 12);
  - an approved spec conflicts with conventions.md (its first paragraph);
  - there are no approved tasks for the change (AGENTS.md, spec-driven flow).
  AGENTS.md's hard rules apply throughout: no secrets, no push or merge, no editing merged migrations, no weakening tests.
- **Recording:** commit trailers record AI involvement and the human intervention per commit
  ([conventions.md](../../.ai/steering/conventions.md), checked by `commit-trailers`). One row per delegated
  task in [log.csv](../ai-evidence/log.csv) records autonomy, intervention, validation, defects, rework and
  human minutes ([column rules](../ai-evidence/README.md)). Review effort and rework follow NFR-112 to NFR-114.

## 5. Open points for the team

1. **Branch protection is off.** `main` is not protected, so CODEOWNERS approval and CI are not enforced, and
   52 of 52 merged PRs have no GitHub review. Decide whether to enable "Require a pull request",
   "Require review from Code Owners" and required status checks, and which jobs are required.
2. **Branch and commit naming:** keep conventions.md (`feat/{component}-...`), or adopt the `MET-<n>` form used
   in 47 of 54 PRs (Linear also proposes branch names). Then update conventions.md or the practice.
3. **Confirm the ownership table.** Two git names are not linked to GitHub handles by evidence (Elizabeth Kokkonen,
   judit.giner). Several paths have ties or a single author, so they have no backup reviewer yet.
4. **Occupancy-service has no code and no owner by evidence;** ADR A-06 is the only hint.
5. **Web app outside CI and the agent instructions:** `apps/web` has no CI job and is not in AGENTS.md's command
   table, and AGENTS.md still calls the web UI "planned and not yet in the repository".
6. **Linear as a source:** assignees and the "Engineering Evidence and Individual Contributions Register" were
   not used here; the team may want the table checked against them.
7. **Evidence log coverage:** `log.csv` has 2 rows on `main`. Earlier AI-assisted work is not recorded, and any
   retroactive rows must follow the README rules (real artifact links, no estimated numbers).
