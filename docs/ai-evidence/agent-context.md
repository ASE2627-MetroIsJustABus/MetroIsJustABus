# Agent context: what agents are given, which version, and how it is kept current (NFR-111)

Linear: [MET-150](https://linear.app/metroisjustabus-ase/issue/MET-150). NFR-111: agents are given project context and
constraints (requirements, architecture, coding rules) through maintained, version-controlled artefacts.
Facts below come from the repository at `origin/main` `7a45ef1` (2026-12-08), from `docs/ai-evidence/log.csv`
and from the GitHub pull requests. Where those do not say something, this page says "not recorded".

## 1. Context artefacts

| Artefact | What it gives an agent |
|---|---|
| [AGENTS.md](../../AGENTS.md) | Router: reading order, spec-driven flow, test and lint commands per component (from `ci.yml`), hard rules (no secrets or `.env`, no push or merge, no edits to merged migrations, never weaken tests), evidence duty |
| [CLAUDE.md](../../CLAUDE.md) | Only `@AGENTS.md`, so Claude Code loads the same router |
| [.ai/steering/product.md](../../.ai/steering/product.md) | What the product is and is not; scope boundaries |
| [.ai/steering/principles.md](../../.ai/steering/principles.md) | 12 non-negotiable rules, including 10 (nothing is correct because an AI produced it), 11 (stop and ask on open assumptions), 12 (out of scope when unsure) |
| [.ai/steering/conventions.md](../../.ai/steering/conventions.md) | API, database, code, events, tests, Git rules, including the commit trailers `Req:` / `Agent:` / `Human-Intervention:` |
| [.ai/steering/tech-stack.md](../../.ai/steering/tech-stack.md) | Architecture, component roles, chosen tools and their reasons |
| [.ai/steering/decisions/](../../.ai/steering/decisions/) | Approved assumption decisions A-01, A-02, A-03, A-04, A-06, A-07, A-14 |
| [.ai/sdd/specs/](../../.ai/sdd/specs/) | Per feature: `requirements.md`, `design.md`, `tasks.md`, `review.md` (call-timeouts, component-boundaries, domain-data-ownership, health-metrics, notifications, occupancy, service-auth, ticket-purchase, ticket-validation) |
| [docs/process/working-agreement.md](../process/working-agreement.md) | Workflow, required CI checks, definition of done, how agents get context and how evidence is recorded |
| [docs/ai-evidence/README.md](README.md) | Column rules of `log.csv` (live vs retroactive rows, `unknown` instead of estimates) |
| [.claude/agents/spec-reviewer.md](../../.claude/agents/spec-reviewer.md) | Read-only reviewer subagent: checks a change against the feature spec, conventions and principles |
| [.claude/settings.json](../../.claude/settings.json) | Claude Code permissions: allowed test/lint/read-only git commands, ask before commit, deny push and reads of `.env` / secrets |
| [.gitleaks.toml](../../.gitleaks.toml) | Which test-evidence values are not secrets; everything else is reported |
| `.codex/` | Not tracked in the repository: Codex settings are not part of the versioned context |
| `scripts/ci-check.sh` | Not on `main` yet; it is on branch `ci-local-check` (commit `9f3fce7`) |

CI enforces part of this context: [ci.yml](../../.github/workflows/ci.yml) jobs
- `lint` (ruff);
- `contracts` and `deployed-contracts` (interface drift and compatibility);
- `secret-scan` (gitleaks with `.gitleaks.toml`);
- `commit-trailers` (the trailer rule of conventions.md);
- `security` (bandit, Trivy);
- `makemigrations --check` in the service test jobs.

## 2. Identifying the context version of a task

A task's context version is the commit its branch was based on. For merged PRs it is the PR's base commit on GitHub
(`base.sha`) or `git merge-base` of the merge commit's two parents; `log.csv` gives the PR or commit in `pr_or_commit`.
Then:

```bash
git show <base>:AGENTS.md                                  # the router the agent read
git show <base>:.ai/steering/conventions.md                # any other artefact, as it was
git log --oneline <base> -- AGENTS.md CLAUDE.md .ai .claude .gitleaks.toml docs/process   # guidance history up to then
git diff <base> origin/main -- AGENTS.md .ai               # what changed since
```

The commit trailer `Agent: <tool>/<model>` names the tool and model of each commit after 2026-12-06. The CI
`commit-trailers` job has checked it on pull requests since PR #47.

## 3. History of the guidance

`git log --no-merges --format='%h %ad %s' --date=short -- AGENTS.md CLAUDE.md .ai/steering .claude .gitleaks.toml docs/process`,
plus the CI jobs that enforce rules. The trigger is quoted from the commit or PR when they give one.

| Commit | Date | Change | Trigger |
|---|---|---|---|
| `0cf50d3`, `8ed6a7b`, `a5f4767`, `b3e5b05` | 2026-10-13 | Project structure, product, tech stack, conventions and principles created | not recorded |
| `023a325` | 2026-10-13 | Steering aligned with the SDD tutorial: principles cut from 18 to 12, outbox/inbox names fixed, stack marked adopted | Alignment with the SDD tutorial (commit message) |
| `854ca6e` | 2026-10-13 | Reliability guarantees and development conventions clarified | not recorded |
| `80e9d38` | 2026-11-10 | `secret-scan` job added to CI ("ci-fix") | not recorded |
| `99d868b` | 2026-11-10 | Decision A-06 (notification channels) added with the notification skeleton | not recorded |
| `aec4b8a`, `21ab6c0`, `2d37dd3`, `c144207`, `a8620dd`, `c6bcd76` | 2026-11-17 to 2026-11-19 | Decisions A-07, A-14, A-01, A-02, A-03, A-04 recorded | Open assumptions in requirements v0.2 that block implementation (each decision's context section) |
| `8d701ae` | 2026-12-01 | gitleaks run as a pinned CLI instead of the GitHub Action | `gitleaks-action@v2` needs a paid licence for organisations (comment in `ci.yml`) |
| `3adace5` (PR #47) | 2026-12-06 | `AGENTS.md`, `CLAUDE.md`, `.claude/` (settings, spec-reviewer), evidence log, trailer rule and `commit-trailers` job | NFR-110 to NFR-114 evidence duty (commit `Req:`); review found 2 defects, see task 1 below |
| `40bf23f` | 2026-12-06 | `makemigrations --check` gate in the ticketing CI job | A model defect from AI-generated code (`79536b6`, index name over 30 characters) was not caught because CI ran without migrations or system checks (commit message) |
| `e55d976` | 2026-12-07 | `.gitleaks.toml` added | The secret scan failed on 16 false positives in test evidence (commit message) |
| `efd4d1a` | 2026-12-07 | `security` CI job (bandit, Trivy) | NFR-055 / MET-118 (commit `Req:`); further reason not recorded |
| `f37dcfa` | 2026-12-07 | `docs/process/working-agreement.md`, linked from `AGENTS.md` | MET-168; found: `main` unprotected, 0 of 52 merged PRs reviewed (commit message) |
| `d190edf` | 2026-12-07 | `tech-stack.md`: purchase reconciler role | OQ-02 resolved by team decision 2026-12-07 (commit message) |
| `5acb766` | 2026-12-07 | `deployed-contracts` CI job | Detect incompatible candidates before image build and deployment (commit message, MET-132) |
| `5d73aa1` | 2026-12-07 | `.gitleaks.toml` exceptions scoped to synthetic fixtures | not recorded beyond the subject |
| `9f3fce7` (branch `ci-local-check`) | 2026-12-07 | `scripts/ci-check.sh` runs the CI gates locally | "PRs kept failing on gates that were never run before pushing" (contracts, gitleaks on evidence, leaking test environments) |
| `3111fa9` (PR #54) | 2026-12-08 | `.gitleaks.toml` narrowed to file-path digests and `idempotency_key` UUIDs | PR #54 review: the earlier allowlist accepted any 64-hex or UUID value in evidence |

## 4. Representative delegated tasks

From `log.csv`. "Context version" is the PR's base commit on GitHub; the guidance present at that commit is
checked with `git show <base>:<file>`.

| # | Task (log row) | Kind | Tool / model | Context version | Artefacts that applied | Constraints that mattered | Validation (log) |
|---|---|---|---|---|---|---|---|
| 1 | AI evidence setup, PR #47 (row 2) | infra + docs | claude-code / claude-opus-5-5 | `49fc74e` (2026-12-06): `AGENTS.md` empty, no `.gitleaks.toml`, no trailer job | steering files and decisions (`AGENTS.md` empty at the base); the task created `AGENTS.md`, `CLAUDE.md`, `.claude/` | not recorded (PR #47 description holds only trailers) | manual + review, pass; 2 defects found by review, 1 rework |
| 2 | Occupancy capacity and estimates, MET-41, PR #57 (row 4) | code | antigravity / gemini-4-carbon | `6df0d31` (2026-12-08): `AGENTS.md` 45 lines with working agreement, trailer and security jobs | `AGENTS.md`, steering, A-03, occupancy spec created in the PR (`.ai/sdd/specs/occupancy/*`) | A-03 attribution rules; NFR-024 stale/unknown states; NFR-032 ownership (row `req_ids`) | tests + ci + review, pass; 6 issues found in review, 2 rework |
| 3 | Occupancy idempotency and concurrency tests, MET-46, PR #60 (row 15) | test | antigravity / gemini-4-carbon | `c67630f` | same guidance as row above | FR-055, NFR-013/014/016/022 (`req_ids`); review asked for PostgreSQL concurrency and real RabbitMQ tests | tests + review, partial; 8 defects, 2 rework; CI did not run on `2640bd9` (notes) |
| 4 | PR #54 review fix (nginx re-resolve, gitleaks allowlist), MET-84 (row 8) | infra (review fix) | claude-code / claude-opus-5-5 | `2d4cdc4` | `AGENTS.md` hard rules, `.gitleaks.toml`, MET-83 system test | One gitleaks config shared by several branches; planted values must still be reported (notes) | tests + manual, pass; defects unknown |
| 5 | PR #65 review fixes, MET-132 (row 20) | review + code + test | copilot / unknown | `e984c98` | `ci.yml` `deployed-contracts` job, contracts, evidence | Dev-VM evidence unavailable (MET-147) (notes) | tests, pass; 1 defect (formatting), 1 rework |

No row has activity `requirements` or `design` alone; spec work appears inside code rows (task 2).

## 5. Keeping the guidance current

- **Who:** any team member, through a pull request. `CODEOWNERS` lists all five members on `/.ai/`, `/AGENTS.md`,
  `/.github/workflows/` and the other guidance paths, so a change needs one owner's review. Branch protection is not
  enabled yet (working agreement, open point 1).
- **When:** when a decision is taken (open questions resolved in a spec, ADRs), when a review or a CI failure shows a
  rule is missing (history above: trailer job, migration check, gitleaks config, `ci-check.sh`), or when the stack
  changes.
- **How agents see it:** they read the files at the branch's base commit. An outdated branch is refreshed by merging
  or rebasing on `main`, which also updates its context.

## 6. Limitations

- **The prompts given to agents are not stored in the repository.** Only the result (commits, PRs, `log.csv` notes)
  is. A task can be reviewed against the artefacts at its base commit, but its exact instructions cannot be
  reproduced.
- **Tool-side context is not versioned here:** `.codex/` settings, personal Claude Code memory and IDE configuration.
- **`log.csv` rows do not record the base commit** (the column layout is fixed); it has to be derived from the PR.
- **Some fields are unknown:** `task_id` and `human_minutes` are `unknown` in several rows, and row 19 has no PR or
  commit.
- **For squash-merged PRs**, the original fork point is not visible in `main`'s history; the GitHub PR base is used.
