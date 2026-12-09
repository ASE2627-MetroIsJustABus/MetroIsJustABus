# AI across the lifecycle (NFR-110)

NFR-110 says: "LLMs and AI agents shall be used across the lifecycle (requirements, design, implementation,
testing, integration, deployment), not only for code."

For each phase, this page records what AI was used for, representative tasks, the independent validation applied
and what that validation found. It also covers how delegation changed over time and the limits of the record.

Sources:
- [`log.csv`](log.csv); "line N" is the line in the file, and the header is line 1 (58 rows through `origin/main` at `6d37199`, lines 2–59);
- commit trailers (`git log`, 175 non-merge commits on `origin/main`, base `6d37199`);
- the specs and their `review.md` under [`.ai/sdd/specs/`](../../.ai/sdd/specs/);
- [`docs/testing/`](../testing/);
- [agent-context.md](agent-context.md) (MET-150);
- [human-intervention.md](human-intervention.md) (MET-152), which holds the PR review record taken from the GitHub
  API.

Where a source does not say something, this page says **not recorded**. PR links point to
`https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/<n>`.

## Phases

| Phase | AI used for (tool / model) | Representative tasks | Independent validation | What validation found |
|---|---|---|---|---|
| **Requirements** | Drafting SDD requirements, decision records and scope from the project statement: Claude (claude.ai chat, Claude Sonnet 5.5); Claude Code (claude-opus-5-5); Antigravity (gemini-4-carbon, Gemini-3.8-Flash); Codex (GPT-6) | 1. Ticket purchase spec, [`ticket-purchase/`](../../.ai/sdd/specs/ticket-purchase/), commit `7dda290` (2026-11-03). The tool is recorded in its `review.md`. 2. Staff usage indicators spec and FR-083 scope, `log.csv` line 36, commit `83d16f3`. 3. Decision A-06 (notification channels), commit `0b64ff4`, trailer `Antigravity/Gemini-3.8-Flash`. 4. A-12 release-scope exclusions proposal (MET-165), line 48, commit `96699a1`. | AI self-review in `review.md`. A human confirmed scope in planning (line 36: "Human confirmed FR-083 (A) scope"; line 48: "Human approved academic release exclusions"). Human review of the purchase and validation specs is still a placeholder (see Limitations). | ticket-purchase `review.md`: 11 findings identified by AI and 1 row reserved for a human finding ("Team to add"). Line 36: 1 defect, an OpenAPI enum name collision, found by local verification. |
| **Design / models** | Domain and ownership models, component boundaries, interaction design, sequence diagrams: Codex (GPT-6), Claude Code (claude-opus-5-5), Antigravity (gemini-4-carbon) | 1. Domain, data and ownership models, [`domain-data-ownership/`](../../.ai/sdd/specs/domain-data-ownership/), commit `6542d52` (2026-11-10). 2. Sync/async interaction table and two sequence diagrams, line 40, PR [#72](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/72). 3. Validation design, [`ticket-validation/design.md`](../../.ai/sdd/specs/ticket-validation/design.md) (Claude Code, claude-opus-5-5, per its `review.md`). 4. Private data ownership audit (MET-86), line 58. | A Codex "draft consistency review" (`domain-data-ownership/review.md`). AI self-review of the validation design. An architecture test that checks the ownership map against the code (line 26). The human model review is still marked "Pending" in `review.md`. | Validation design: finding F-03 (the device time would cause a false `409`) was found by AI self-review and fixed in the design. Line 26: the map and code differ for 5 entities, reported with the code left unchanged. Line 40: the live run failed once on an agent script bug, fixed. |
| **Implementation** | Whole services and features: Antigravity (Gemini-3.8-Flash in November; gemini-4-carbon and gemini-4-hydrogen in December), Claude Code (claude-opus-5-5), Codex (GPT-6) | 1. notification-service, one FR per commit, `99d868b` to `512f982` (2026-11-10 to 11-17). 2. occupancy-service MET-41 to MET-47, lines 8, 14, 16, 20, 21, PRs [#57](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/57)–[#62](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/62). 3. Understandable errors MET-124, line 37, commit `3e1e38a`. | Component tests, CI, and human PR review: 1 approval plus the required checks (human-intervention.md A1). | Human PR review found 6 (line 8), 5 (line 14), 11 (line 16), 2 (line 20) and 6 (line 21) defects, all fixed in 1–3 rework rounds. Line 37: 1 gap found by the agent's own checks (non-DRF errors returned HTML). For the November notification commits, no validation result is recorded (no `log.csv` rows yet). |
| **Testing** | Test suites, concurrency and broker tests, rule-to-test maps, checks that a planted fault is detected: Antigravity (gemini-4-carbon, gemini-4-hydrogen), Claude Code (claude-opus-5-5), Codex (GPT-6) | 1. MET-46 concurrency, retry and DLQ tests, line 19, PR [#60](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/60). 2. MET-129 unit tests and CI jobs per component, line 33, commit `09904ff`, [nfr-080-unit-tests.md](../testing/nfr-080-unit-tests.md). 3. Authorization inventory MET-113, line 42, commit `c7fc39e`. | Human PR review; CI; planted-violation and mutation checks (lines 26, 33, 37, 42). | Line 19: 8 defects from PR review. Line 33: one rule broken per component made at least one test fail in 9 of 9; a pre-existing order-dependent validator-sim failure was found. Line 42: a planted view with no permission classes fails the inventory test. |
| **Integration** | Cross-service flows, contract gates, merging and rebasing PR branches onto `main`: Codex (GPT-6), Claude Code (claude-opus-5-5), Antigravity (gemini-4-hydrogen), Copilot | 1. Integrated passenger flow across applications, commit `708c654` (MET-83). 2. Deployed-interface contract gate MET-132, lines 4, 23–25, PR [#65](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/65). 3. Merge/rebase tasks resolving conflicts: lines 12, 13, 15, 17, 22, 25, 28, 29, 31, 32, 35, 38, 41, 44, 46, 47, 49, 51, 53, 54, 55, 57, 59. | CI; `scripts/ci-check.sh` before push (lines 12, 28, 31); human PR review. | PR #65 review: the secret scan failed (`probe.py` host:port read as a key), plus a merge conflict; fixed (human-intervention.md C2). Line 12: commit scans missed line allowlists (diff lines start with `+`); fixed. Line 24: 1 formatting defect. |
| **Deployment / infra** | CI jobs, deploy steps, migrations, Docker hygiene, independent deployment checks, the local gate runner: Claude Code (claude-opus-5-5), Codex (GPT-6), Antigravity (gemini-4-hydrogen) | 1. Ticketing migrations as a Swarm job before deploy, commit `e08eae9` (MET-137, `Human-Intervention: edited`). 2. Prune of old Docker images in `deploy-dev`, line 3, commit `890eb0c`. 3. Independent supporting-service deployment MET-84, lines 9–12, PR [#54](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/54), [nfr-002-component-boundaries.md](../testing/nfr-002-component-boundaries.md). 4. Local CI gate runner, lines 34–35, PR [#69](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/69). 5. Dev environment stack and checks MET-147, lines 56–57. | Human PR review; manual checks; local live stack runs. Dev-VM evidence is not available (line 24: "dev-VM evidence remains unavailable (MET-147)"; line 56: Swarm deploy not verified). | PR #54: changes requested (nginx resolved upstreams only at start-up, so a recreated backend broke web); fixed (line 11). Line 34: PR #69 review found 4 defects (`.gitleaks.toml` conflict, security job not run, SKIP still printed "All gates passed", no log row); fixed in 1 round. Line 3: none found (manual). |
| **Review / process** | Agent instructions and evidence process, working agreement, review-fix tasks, documentation of agent context and human intervention: Claude Code (claude-opus-5-5), Copilot, Antigravity (gemini-4-hydrogen) | 1. AI evidence setup (AGENTS.md, `log.csv`, trailer CI job, spec-reviewer subagent), line 2, PR [#47](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/47). 2. Working agreement, commit `f37dcfa`, PR [#56](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/56). 3. PR #65 review fixes, line 24 (Copilot). 4. MET-150 and MET-152 evidence pages, lines 43 and 45. | Human PR review; the `commit-trailers` CI job (from line 2 on). | Line 2: 2 defects from human review (a wrong React web claim; rollout impact on old commits), fixed in 1 round. PR #56: changes requested ("Branch protection is described wrongly"). Lines 43 and 45: draft claims not supported by sources were corrected before reporting. |

The `review` activity appears in one row only (line 24). The spec-reviewer subagent exists (line 2), but no row
records running it: **not recorded**.

## Autonomy over time

`log.csv` starts on 2026-12-06. AI use before that is visible only in commit trailers and in the specs' `review.md`.
"Files" below is the mean number of files changed per agent-trailered commit (`git show --name-only`).

| Period | Source | Autonomy (`log.csv`) | Activity | Task size |
|---|---|---|---|---|
| 2026-10-13 | 1 commit (`023a325`, steering alignment) | no row | docs (steering) | 4 files; trailer `checked and edited` |
| 2026-11-03 to 11-10 | Spec `review.md` (purchase, validation); `6542d52` (domain models) | no row | requirements, design | Whole spec sets (requirements, design, tasks, review); commits carry no trailer |
| 2026-11-10 to 11-21 | 17 commits `Antigravity/Gemini-3.8-Flash` | no row | code, test, docs (notification-service) | One FR or NFR per commit; 8.8 files on average, 59 at most (skeleton `99d868b`) |
| 2026-12-06 | lines 2 and 3; 3 commits | L3 | infra, docs | 5.3 files per commit; line 2 `edited`, 2 defects |
| 2026-12-07 | lines 4–6, 8–10, 14, 16, 19–21, 23, 27, 30; 31 commits | L3 (Antigravity), `unknown` (Codex) | requirements/design + code + test + infra + docs in one task | Whole tickets: spec, service, tests and CI job (for example line 8); 14.0 files on average, 52 at most |
| 2026-12-08 | lines 7, 11–13, 15, 17, 18, 22, 24–26, 28, 29, 31–47, 50, 52, 54, 56, 58; 23 commits | L3 (Antigravity, Claude Code), `unknown` (Codex, Eevuskha MET-195) | test, docs, infra, integration (merges), architecture/resilience | Ticket-sized test/doc/architecture tasks with self-checks and live runs; many merge/rebase tasks; 7.0 files on average, 26 at most |
| 2026-12-09 | lines 48, 49, 51, 53, 55, 57, 59; 3 commits | L3 (`xia`), `unknown` (Codex) | requirements/design + docs (A-12 scope), integration (PR merges/rebases) | A-12 scope exclusion proposal (`MET-165`) and PR #79–#84 conflict/CI syncs; 5.0 files on average, 11 at most |

How delegation changed:
1. In November the agent commits built notification-service one requirement at a time. Each commit subject names
   one FR or NFR (`99d868b` … `fe87a30`), and no validation was recorded for them.
2. On 2026-12-07 delegation became whole tickets that bundle spec, code, tests and CI. Line 8 is an example: "Create
   occupancy SDD specs and bootstrap apps/occupancy-service … and PostgreSQL/RabbitMQ CI job". In those rows, human PR
   review was the check that found the defects: 2 to 11 per PR (lines 8, 14, 16, 19, 20, 21).
3. Several December rows corrected an earlier validation claim, because CI had not run (lines 16, 19). Others left
   the tests to CI because uv/pytest were missing locally (lines 13, 15, 17, 18, 22, 25). The local gate runner
   `scripts/ci-check.sh` was added on 2026-12-07 with the recorded trigger "PRs kept failing on gates that were never
   run before pushing" (agent-context.md, `9f3fce7`). Later rows record running it (lines 12, 28, 31, 33).
4. On 2026-12-08, delegated tasks also had to show that their checks catch a broken rule, by planting a violation
   or mutating code (lines 26, 33, 37, 42), and to run live checks on the local stack (line 40). Merging or rebasing
   PR branches with `main` was routinely delegated too: 23 rows across 2026-12-08 and 2026-12-09.
5. The autonomy column does not show this change. Every row with a value is `L3` (44 of 58) and the other 14 are
   `unknown`. The change is visible in task scope and in the validation asked of the agent, not in the L-level.

## Limitations

- **Time coverage.** `log.csv` starts on 2026-12-06. 98 of the 175 non-merge commits on `origin/main` (base `6d37199`)
  carry no `Agent:` trailer, all dated before the trailer rule (2026-10-13 to 2026-12-06). For them, AI use is **not
  recorded** unless a spec `review.md` names the tool.
- **Thin phases.**
  - The `requirements` activity appears in 2 rows (lines 36, 48), `design` in 6 (lines 6, 7, 30, 36, 48, 58) and `review`
    in 1 (line 24).
  - Requirements and design evidence before December comes from spec `review.md` files, and their human-review rows
    are unfilled:
    - ticket-purchase: "Not yet verified by a human";
    - ticket-validation: "Human decisions: **Pending.**";
    - domain-data-ownership: "Team model and ownership review: Pending";
    - component-boundaries: "Human architecture review: … Pending".
- **Deployment.** There is no evidence from the shared dev VM (line 24; line 56 notes Swarm deploy unverified without
  the VM). Deployment evidence comes from local stacks and CI only.
- **Unknown values.**
  - `human_minutes` is `unknown` in all 58 rows.
  - `defects_found` is `unknown` in 22 rows and `rework_iterations` in 25.
  - `autonomy` is `unknown` in 14 rows, and `validation_result` in 7.
  - `pr_or_commit` is `unknown` or "uncommitted" in 16 rows (lines 4–7, 23, 26, 27, 30, 33, 37, 39, 42, 48, 52, 56, 58).
- **Retroactive rows.** Lines 9 and 10 (MET-84) and line 50 (MET-195) were written later, from commit trailers.
- **Single autonomy level.** No row records `L1` or `L2`, so the scale cannot show a change in autonomy.
- **Prompts are not stored** in the repository (agent-context.md). What the agent was asked is known only from the
  `delegated_task` field and the commit messages.
- **Validation depth varies.** 33 rows record `partial`. Many of them are merge tasks validated with `manual` checks
  and the full suites left to CI.
