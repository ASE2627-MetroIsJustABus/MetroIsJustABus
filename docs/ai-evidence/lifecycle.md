# AI across the lifecycle (NFR-110)

NFR-110 says: "LLMs and AI agents shall be used across the lifecycle (requirements, design, implementation,
testing, integration, deployment), not only for code."

For each phase, this page records what AI was used for, representative tasks, the independent validation applied
and what that validation found. It also covers how delegation changed over time and the limits of the record.

Sources:
- [`log.csv`](log.csv); "line N" is the line in the file, and the header is line 1;
- commit trailers (`git log`, 165 non-merge commits on this branch, base `b958ae1`);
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
| **Requirements** | Drafting SDD requirements, decision records and scope from the project statement: Claude (claude.ai chat, Claude Sonnet 5.5); Claude Code (claude-opus-5-5); Antigravity (gemini-4-carbon, Gemini-3.8-Flash) | 1. Ticket purchase spec, [`ticket-purchase/`](../../.ai/sdd/specs/ticket-purchase/), commit `7dda290` (2026-11-03). The tool is recorded in its `review.md`. 2. Staff usage indicators spec and FR-083 scope, `log.csv` line 32, commit `83d16f3`. 3. Decision A-06 (notification channels), commit `0b64ff4`, trailer `Antigravity/Gemini-3.8-Flash`. | AI self-review in `review.md`. A human confirmed scope in planning (line 32: "Human confirmed FR-083 (A) scope"). Human review of the purchase and validation specs is still a placeholder (see Limitations). | ticket-purchase `review.md`: 11 findings identified by AI and 1 row reserved for a human finding ("Team to add"). Line 32: 1 defect, an OpenAPI enum name collision, found by local verification. |
| **Design / models** | Domain and ownership models, component boundaries, interaction design, sequence diagrams: Codex (GPT-6), Claude Code (claude-opus-5-5), Antigravity (gemini-4-carbon) | 1. Domain, data and ownership models, [`domain-data-ownership/`](../../.ai/sdd/specs/domain-data-ownership/), commit `6542d52` (2026-11-10). 2. Sync/async interaction table and two sequence diagrams, line 35, PR [#72](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/72). 3. Validation design, [`ticket-validation/design.md`](../../.ai/sdd/specs/ticket-validation/design.md) (Claude Code, claude-opus-5-5, per its `review.md`). | A Codex "draft consistency review" (`domain-data-ownership/review.md`). AI self-review of the validation design. An architecture test that checks the ownership map against the code (line 22). The human model review is still marked "Pending" in `review.md`. | Validation design: finding F-03 (the device time would cause a false `409`) was found by AI self-review and fixed in the design. Line 22: the map and code differ for 5 entities, reported with the code left unchanged. Line 35: the live run failed once on an agent script bug, fixed. |
| **Implementation** | Whole services and features: Antigravity (Gemini-3.8-Flash in November; gemini-4-carbon and gemini-4-hydrogen in December), Claude Code (claude-opus-5-5), Codex (GPT-6) | 1. notification-service, one FR per commit, `99d868b` to `512f982` (2026-11-10 to 11-17). 2. occupancy-service MET-41 to MET-47, lines 4, 10, 12, 16, 17, PRs [#57](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/57)–[#62](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/62). 3. Understandable errors MET-124, line 33, commit `3e1e38a`. | Component tests, CI, and human PR review: 1 approval plus the required checks (human-intervention.md A1). | Human PR review found 6 (line 4), 5 (line 10), 11 (line 12), 2 (line 16) and 6 (line 17) defects, all fixed in 1–3 rework rounds. Line 33: 1 gap found by the agent's own checks (non-DRF errors returned HTML). For the November notification commits, no validation result is recorded (no `log.csv` rows yet). |
| **Testing** | Test suites, concurrency and broker tests, rule-to-test maps, checks that a planted fault is detected: Antigravity (gemini-4-carbon), Claude Code (claude-opus-5-5), Codex (GPT-6) | 1. MET-46 concurrency, retry and DLQ tests, line 15, PR [#60](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/60). 2. MET-129 unit tests and CI jobs per component, line 29, commit `09904ff`, [nfr-080-unit-tests.md](../testing/nfr-080-unit-tests.md). 3. Authorization inventory MET-113, line 37, commit `c7fc39e`. | Human PR review; CI; planted-violation and mutation checks (lines 22, 29, 33, 37). | Line 15: 8 defects from PR review. Line 29: one rule broken per component made at least one test fail in 9 of 9; a pre-existing order-dependent validator-sim failure was found. Line 37: a planted view with no permission classes fails the inventory test. |
| **Integration** | Cross-service flows, contract gates, merging and rebasing PR branches onto `main`: Codex (GPT-6), Claude Code (claude-opus-5-5), Antigravity (gemini-4-hydrogen), Copilot | 1. Integrated passenger flow across applications, commit `708c654` (MET-83). 2. Deployed-interface contract gate MET-132, lines 19–21, PR [#65](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/65). 3. Merge/rebase tasks resolving conflicts: lines 8, 13, 18, 21, 24, 25, 27, 28, 31, 34, 36, 39, 41, 42. | CI; `scripts/ci-check.sh` before push (lines 8, 24, 27); human PR review. | PR #65 review: the secret scan failed (`probe.py` host:port read as a key), plus a merge conflict; fixed (human-intervention.md C2). Line 8: commit scans missed line allowlists (diff lines start with `+`); fixed. Line 20: 1 formatting defect. |
| **Deployment / infra** | CI jobs, deploy steps, migrations, Docker hygiene, independent deployment checks, the local gate runner: Claude Code (claude-opus-5-5), Codex (GPT-6), Antigravity (gemini-4-hydrogen) | 1. Ticketing migrations as a Swarm job before deploy, commit `e08eae9` (MET-137, `Human-Intervention: edited`). 2. Prune of old Docker images in `deploy-dev`, line 3, commit `890eb0c`. 3. Independent supporting-service deployment MET-84, lines 5–8, PR [#54](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/54), [nfr-002-component-boundaries.md](../testing/nfr-002-component-boundaries.md). 4. Local CI gate runner, lines 30–31, PR [#69](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/69). | Human PR review; manual checks; local live stack runs. Dev-VM evidence is not available (line 20: "dev-VM evidence remains unavailable (MET-147)"). | PR #54: changes requested (nginx resolved upstreams only at start-up, so a recreated backend broke web); fixed (line 7). Line 30: PR #69 review found 4 defects (`.gitleaks.toml` conflict, security job not run, SKIP still printed "All gates passed", no log row); fixed in 1 round. Line 3: none found (manual). |
| **Review / process** | Agent instructions and evidence process, working agreement, review-fix tasks, documentation of agent context and human intervention: Claude Code (claude-opus-5-5), Copilot, Antigravity (gemini-4-hydrogen) | 1. AI evidence setup (AGENTS.md, `log.csv`, trailer CI job, spec-reviewer subagent), line 2, PR [#47](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/47). 2. Working agreement, commit `f37dcfa`, PR [#56](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/56). 3. PR #65 review fixes, line 20 (Copilot). 4. MET-150 and MET-152 evidence pages, lines 38 and 40. | Human PR review; the `commit-trailers` CI job (from line 2 on). | Line 2: 2 defects from human review (a wrong React web claim; rollout impact on old commits), fixed in 1 round. PR #56: changes requested ("Branch protection is described wrongly"). Lines 38 and 40: draft claims not supported by sources were corrected before reporting. |

The `review` activity appears in one row only (line 20). The spec-reviewer subagent exists (line 2), but no row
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
| 2026-12-07 | lines 4–6, 10, 12, 15–17, 19, 23, 26; 31 commits | L3 (Antigravity), `unknown` (Codex) | requirements/design + code + test + infra + docs in one task | Whole tickets: spec, service, tests and CI job (for example line 4); 14.0 files on average, 52 at most |
| 2026-12-08 | lines 7–9, 11, 13, 14, 18, 20–22, 24, 25, 27–42; 16 commits | L3 (one Codex row `unknown`) | test, docs, infra, integration (merges) | Ticket-sized test/doc/architecture tasks with self-checks and live runs; many merge/rebase tasks; 6.2 files on average |

How delegation changed:
1. In November the agent commits built notification-service one requirement at a time. Each commit subject names
   one FR or NFR (`99d868b` … `fe87a30`), and no validation was recorded for them.
2. On 2026-12-07 delegation became whole tickets that bundle spec, code, tests and CI. Line 4 is an example: "Create
   occupancy SDD specs and bootstrap apps/occupancy-service … and PostgreSQL/RabbitMQ CI job". In those rows, human PR
   review was the check that found the defects: 2 to 11 per PR (lines 4, 10, 12, 15, 16, 17).
3. Several December rows corrected an earlier validation claim, because CI had not run (lines 12, 15). Others left
   the tests to CI because uv/pytest were missing locally (lines 9, 11, 13, 14, 18, 21). The local gate runner
   `scripts/ci-check.sh` was added on 2026-12-07 with the recorded trigger "PRs kept failing on gates that were never
   run before pushing" (agent-context.md, `9f3fce7`). Later rows record running it (lines 8, 24, 27, 29).
4. On 2026-12-08, delegated tasks also had to show that their checks catch a broken rule, by planting a violation
   or mutating code (lines 22, 29, 33, 37), and to run live checks on the local stack (line 35). Merging PR branches
   with `main` was routinely delegated too: 14 rows.
5. The autonomy column does not show this change. Every row with a value is `L3` (34 of 41) and the other 7 are
   `unknown`. The change is visible in task scope and in the validation asked of the agent, not in the L-level.

## Limitations

- **Time coverage.** `log.csv` starts on 2026-12-06. 98 of the 165 non-merge commits on this branch carry no
  `Agent:` trailer, all dated before the trailer rule (2026-10-13 to 2026-12-06). For them, AI use is **not
  recorded** unless a spec `review.md` names the tool.
- **Thin phases.**
  - The `requirements` activity appears in 1 row (line 32), `design` in 2 (lines 26, 32) and `review` in 1
    (line 20).
  - Requirements and design evidence before December comes from spec `review.md` files, and their human-review rows
    are unfilled:
    - ticket-purchase: "Not yet verified by a human";
    - ticket-validation: "Human decisions: **Pending.**";
    - domain-data-ownership: "Team model and ownership review: Pending";
    - component-boundaries: "Human architecture review: … Pending".
- **Deployment.** There is no evidence from the shared dev VM (line 20). Deployment evidence comes from local stacks
  and CI only.
- **Unknown values.**
  - `human_minutes` is `unknown` in all 41 rows.
  - `defects_found` is `unknown` in 15 rows and `rework_iterations` in 16.
  - `autonomy` is `unknown` in 7 rows, and `validation_result` in 6.
  - `pr_or_commit` is `unknown` or "uncommitted" in 7 rows (lines 19, 22, 23, 26, 29, 33, 37).
- **Retroactive rows.** Lines 5 and 6 (MET-84) were written later, from commit trailers.
- **Single autonomy level.** No row records `L1` or `L2`, so the scale cannot show a change in autonomy.
- **Prompts are not stored** in the repository (agent-context.md). What the agent was asked is known only from the
  `delegated_task` field and the commit messages.
- **Validation depth varies.** 20 rows record `partial`. Many of them are merge tasks validated with `manual` checks
  and the full suites left to CI.
