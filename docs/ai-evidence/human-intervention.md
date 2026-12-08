# Human intervention: when it is required and when it happened (NFR-113)

Linear: [MET-152](https://linear.app/metroisjustabus-ase/issue/MET-152). NFR-113: the team defines when human
intervention is required and records when it happens. Base: `origin/main` `7a45ef1`, 2026-12-08.

Sources:
- repository files and git history (`git log` trailers);
- `docs/ai-evidence/log.csv`;
- GitHub, read through the public REST API because `gh` is not installed on the machine that wrote this page:
  the `main` branch rules, PR reviews of #54 to #75, and PR states.

Where a source does not say something, this page says "not recorded".

**Part A is the policy** (what the team requires). **Part C is observed execution** (what the records show).
They are kept apart on purpose.

## Part A — Policy: when a human must act

| # | Trigger | Rule | Source | Who acts |
|---|---|---|---|---|
| A1 | Merging into `main` | A pull request with 1 approving review and 10 required status checks (commit trailers, ruff, contracts, gitleaks, the six component test jobs); force push and deletion blocked. Code-owner review is not required by the ruleset. | GitHub ruleset `protect-main` (rules API); [working-agreement.md](../process/working-agreement.md) Definition of Done item 1 | A team member other than the author approves; a human merges |
| A2 | Push, merge or approving a merge | Agents never push, merge, or open or approve merges | [AGENTS.md](../../AGENTS.md) hard rules; [.claude/settings.json](../../.claude/settings.json) denies `git push` | Human |
| A3 | Committing | Claude Code asks before `git commit` | `.claude/settings.json` (`ask`) | Human approves or commits |
| A4 | Secrets and `.env` | Agents never read, print or edit `.env`, `*.env`, secret files or `secrets` paths | AGENTS.md hard rules; `.claude/settings.json` denies those reads | Human handles secrets |
| A5 | Open assumptions, unclear scope | Stop and ask; do not decide in code. When unsure whether something is in scope, it is not | [principles.md](../../.ai/steering/principles.md) 11 and 12; AGENTS.md spec-driven flow | Team decides (recorded as ADR, spec decision or resolved open question) |
| A6 | Spec conflicts with conventions; no approved tasks | Stop and ask which one to update; no code without approved tasks | [conventions.md](../../.ai/steering/conventions.md) first paragraph; AGENTS.md | Team |
| A7 | A merged migration would need changing | Never edit it; add a new migration (expand/contract) | AGENTS.md hard rules; conventions.md (Database) | Agent adds a migration; human reviews |
| A8 | A test fails and the only fix would weaken it | Never weaken, skip or delete tests; report the failure | AGENTS.md hard rules | Human decides |
| A9 | Any AI-generated change | Reviewed like any other change; passes tests, static analysis and human review before merge | principles.md 10; conventions.md (Git and traceability) | Reviewer |
| A10 | Deployment to dev | Runs only after a merge to `main`, in GitHub environment `dev` | [ci.yml](../../.github/workflows/ci.yml) `deploy-dev` (comment: "protected environment: add required reviewers in repo settings") | Whether required reviewers are configured on `dev` is not recorded (not visible without repository admin access) |
| A11 | Recording intervention | Every commit carries `Agent:`; any value other than `none` also carries `Human-Intervention`. Every delegated task adds a `log.csv` row | conventions.md; [README.md](README.md) | Author of the commit or task |

## Part B — Definitions

From [README.md](README.md):

| Field | Values |
|---|---|
| `human_intervention` (log.csv) and `Human-Intervention:` (commit trailer) | `none`: AI output kept as produced. `edited`: the human changed it. `rewritten`: the human replaced it. |
| `autonomy` (log.csv) | `L1`: AI suggested, human wrote. `L2`: AI produced, human edited. `L3`: AI produced end to end, human only reviewed. |

A trailer can hold only one of these three values, and `none` describes the committed content only. Decisions,
corrections and instructions a human gave the agent during the task (for example choosing an option the agent
asked about) are not visible in the trailer. They belong in the `notes` of the task's `log.csv` row, in the PR
review, or in the spec or commit message that records the decision.

## Part C — Observed

### C1. Commit trailers

Counted per commit with `git log --format='%(trailers:key=Human-Intervention,...)'`.

| Range | Commits (non-merge) | `Agent:` present | `Human-Intervention: none` | `edited` | `rewritten` | Other value | No trailer |
|---|---|---|---|---|---|---|---|
| `origin/main` (all history) | 152 | 54 | 40 | 13 | 0 | 1 (`checked and edited`, `023a325`, 2026-10-13, before the rule) | 98 |
| `main` since the rule (`99a6edc`, PR #47, 2026-12-06) | 35 | 35 | 23 | 12 | 0 | 0 | 0 |
| Open PR branches (#67, #69, #71–#75), one commit each | 7 | 7 | 6 | 1 (#67) | 0 | 0 | 0 |

The 98 commits without trailers are older than the rule; the `commit-trailers` CI job checks only PR ranges.
No commit records `rewritten`.

### C2. Actual interventions

| Task | Trigger (policy row) | What the human did | Reason (as recorded) | Outcome | Source |
|---|---|---|---|---|---|
| AI evidence setup, PR #47 | A9 review | Review findings | "wrong React web claim in AGENTS.md; rollout impact on existing commits without trailers not considered" | Fixed in 1 iteration | log.csv row 2 |
| MET-84 component boundaries, PR #54 | A1/A9 review, 2026-12-07 | Changes requested | nginx resolves upstreams only at start-up, so a recreated backend breaks the web app; plus evidence-log, gitleaks and report items | Fixed (re-resolve, IP-change test, narrowed gitleaks); approved 2026-12-08 | PR #54 reviews; commit `3111fa9` |
| MET-84, PR #54 | A1 review, 2026-12-08 | Approval whose text still lists a blocker | "Empty PR description" | **Not done**: the PR description is still empty; merged 2026-12-08 | PR #54 review and body |
| MET-168 working agreement, PR #56 | A1/A9 review, 2026-12-07 | Changes requested | "Branch protection is described wrongly" (ruleset active since 2026-12-07 12:00 UTC); missing evidence row and PR description; ownership criterion not met | Approved 2026-12-08 with the same text. **Not fixed on `main`**: working-agreement.md still says `main` is not protected; PR description still empty | PR #56 reviews and body; working-agreement.md lines 30–32, 130–132 |
| MET-41 occupancy, PR #57 | A9 review | Changes requested | Missing boarding data reported as a complete zero (principle 9, A-03); nothing feeds trips to the service | Fixed and approved; unmet criteria "accepted as follow-up PRs, keep MET-41 open" (**deferred**) | PR #57 reviews; log.csv row 4 (6 issues) |
| MET-45, PR #58 | A9 review | Changes requested | Past trips rewritten, concurrent override lost, 500 on some inputs, no CI run | Fixed; approved | PR #58 reviews; log.csv rows 10–11 |
| MET-42, PR #59 | A9 review | Changes requested | `TicketValidated` unroutable until the occupancy queue exists; relay starvation; no trip feed; no CI | Fixed; approved | PR #59 reviews; log.csv rows 12–14 |
| MET-46, PR #60 | A9 review (comment) | Review findings | Lost counts and events on real PostgreSQL/RabbitMQ; blocked queue; misrouted dead letters; no CI | Fixed; approved | PR #60 reviews; log.csv row 15 (8 defects) |
| MET-132, PR #65 | A9 review | Changes requested | Secret scan fails (`probe.py` host:port read as a key); merge conflict | Fixed; approved | PR #65 reviews; log.csv row 20 |
| MET-116, PR #66 | A1 review | Changes requested | Two merge conflicts with `main` (`.gitleaks.toml`, runner) | Fixed; approved | PR #66 reviews |
| MET-172, PR #67 | A1 review | Changes requested | Two merge conflicts with `main` | **Pending** (PR open) | PR #67 review |
| `ci-local-check`, PR #69 | A1 review | Changes requested | `.gitleaks.toml` conflict; new security job not run on the head | **Pending** (PR open) | PR #69 review |
| PRs #61, #62 | A1 review | Approved into a stacked base, "do NOT merge into main yet" | Fixes needed in the stack first | Merged 2026-12-08 into their stacked bases (MET-46, MET-47) | PR #61, #62 reviews and states |
| PRs #63, #64, #68, #70 | A1/A9 review | Approved with non-blocking requests (evidence row, branch update) | as recorded in each review | Not recorded per item | PR reviews |
| OQ-02 purchase reconciler | A5 open question | Team decision 2026-12-07: background reconciler role, not lazy on read | Principle 3 | Recorded in requirements.md and tech-stack.md; implemented | commit `d190edf` |
| MET-91 call timeouts | A5 open questions | Team decisions D-CT-1 to D-CT-7 (timeout values, simulators unchanged, 202 kept pending OQ-01, payment-sim 409 left as a known issue, JWKS/SMTP out of scope) | "Decisions taken for this spec (team, 2026-12-07)" | Implemented as decided | [call-timeouts/requirements.md §3](../../.ai/sdd/specs/call-timeouts/requirements.md) |
| MET-118 security findings | A5/A9 decision | Team choices: nginx mainline 1.31.7; payment-sim error shape kept; base-image findings as a follow-up | Recorded as "team decision" / "team choice" in the findings table | Finding 27 partly fixed; 2 accepted; 28 and 32–33 follow-up | [nfr-055-security.md](../testing/nfr-055-security.md) findings 2, 27, 28, 32–33 |

## Gaps and limitations

- **Review state and content disagree.** In PRs #54 and #56 the approving review still contains blocking text, and
  the named items (PR description; branch-protection statement) were not done before merge. The working agreement on
  `main` therefore still describes branch protection wrongly. This page records it; correcting the working agreement
  is a separate change.
- **The reviewer is always the same person.** All reviews in #54–#75 are by one member (`jpx2026`); PRs #1–#53 had
  none. The ruleset needs 1 approval and does not require a code owner.
- **A decision that is not recorded:** MET-137's commit `40bf23f` renames an AI-generated index name that blocked
  migrations, but neither the commit (`Human-Intervention: none`) nor `log.csv` (no MET-137 row) records who decided
  that model change.
- **Effort is not measured:** `human_minutes` is `unknown` in every `log.csv` row.
- **Unknown values:** `task_id`, `autonomy`, `defects_found` or `pr_or_commit` are `unknown` in some rows (for example
  rows 5–8, 19, 22).
- **Instructions are not stored.** The prompts and in-task decisions given to agents are not in the repository; only
  what reached a commit, a PR review, a spec or a `log.csv` note is visible.
- **`Human-Intervention: none` means the committed content was not edited**, not that no human was involved (see Part B).
- **Reviews before #54 and after #75** were not fetched; PR comments other than reviews were not read.
- **Environment reviewers:** whether `dev` has required reviewers configured is not recorded (A10).
