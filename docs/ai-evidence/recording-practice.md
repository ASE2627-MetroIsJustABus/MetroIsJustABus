# Contribution and AI-engineering records: practice (LOG-01)

This page sets out how per-member contributions and AI-assisted work are recorded, reviewed and kept free of personal
data. The generated per-member snapshot is in [contributions.md](contributions.md), and the evidence log format in
[README.md](README.md). Related pages:
- [agent-context.md](agent-context.md): context artefacts and versions (NFR-111);
- [human-intervention.md](human-intervention.md): when humans must act and what they did (NFR-113);
- the testing evidence in [`docs/testing/`](../testing/).

Rules apply from 2026-12-08. They do not rewrite earlier rows.

## Update and review practice

| What | Who | When | How |
|---|---|---|---|
| A `log.csv` row | The member who delegated the task (column `member` = their GitHub handle) | For every delegated AI task, in the **same PR** as the work | All 18 columns ([README](README.md)); `recorded` = `live`. Unknown values are written as `unknown`, never estimated. |
| Required fields | — | — | `date`, `member`, `task_id` (MET-…), `req_ids`, `activity`, `tool`, `model`, `delegated_task`, `autonomy`, `human_intervention`, `validation`, `validation_result`, `pr_or_commit`, `recorded`. `defects_found` and `rework_iterations` are integers, or `unknown` when not counted. |
| `human_minutes` | The same member | When the task ends | **Measured** time spent on prompting, review and rework, from a timer or time log. Otherwise `unknown`. An estimate is never written in this column. An estimate that someone wants to keep goes in `notes`, labelled "estimate". |
| Corrections | Whoever finds the error | Any time | Edit the row in a commit whose message says what was corrected and why. Rows are never deleted ([README](README.md) rules). |
| Commit trailers | The committer | Every commit | `Req:`, `Agent:` and, when `Agent` is not `none`, `Human-Intervention:` ([conventions.md](../../.ai/steering/conventions.md)). The `commit-trailers` CI job checks them. |
| Review | The PR reviewer | In each PR, like code | The reviewer checks that the row matches the PR: tool, validation actually run, defects found in review. If review finds defects, the author updates `defects_found`, `rework_iterations` and `human_intervention` in the same PR. |
| Snapshot | The member preparing a milestone or delivery | Before each milestone or delivery | `uv run --no-project python scripts/evidence/contributions.py --api-cache <file outside the repo>`, then commit `contributions.md`. Its header names the date and the source commit. |
| Retroactive rows | Any member | Only with a link to a real artefact (commit, PR, spec review, transcript) | `recorded` = `retroactive`. Numbers that were not measured at the time stay `unknown` ([README](README.md) rules). |

What the records must not do:
- invent retrospective rows or numbers;
- describe work done by an assistant as a human's work, or a human's work as an assistant's. The `member` is the
  person who delegated and owns the result. `tool`, `model`, `autonomy` and `human_intervention` say what the AI did.

## Privacy and redaction

- **Identity:** members appear by GitHub handle only. E-mail addresses and full names are not written into evidence.
  `contributions.py` uses them in memory only to group commits, and refuses to write output that contains an e-mail
  address.
- **Never in evidence:** tokens, passwords, keys, secret values, `.env` content, real passenger data or personal data
  of anyone outside the team. This applies to `log.csv`, docs, JSON evidence, screenshots and PR text.
- **Redact before committing:**
  - log excerpts: replace values with `<redacted>`, as the system-test runners do;
  - screenshots: show only synthetic fixtures;
  - JSON evidence: keep IDs and status codes, not credentials.

  gitleaks runs in CI and in `scripts/ci-check.sh` as a backstop, not as the only check.
- **If something leaks:**
  1. **Rotate** the value at its source (Swarm secret, GitHub token, key pair) and treat the old one as compromised.
  2. **Rewrite** or remove it from the branch before merge. If it is already on `main`, ask the repository admins to
     rewrite history and to contact GitHub support for cached views.
  3. **Record** what leaked (by name, never by value), when, where and what was rotated, in the PR or the task.
     Add a `log.csv` correction if a row was involved.

## Representative AI tasks

These are the same five tasks as [agent-context.md §4](agent-context.md#4-representative-delegated-tasks), which
gives their full context. The table adds the criterion-2 fields from `log.csv` (the "line" is the file line, header =
line 1) and links to the review, test and pipeline evidence. "Source version" is the PR base commit recorded in
agent-context.md.

| # | Task | Tool / model, context | Delegated scope | Autonomy | Interventions | Validation | Defects / rework | Evidence (source version) |
|---|---|---|---|---|---|---|---|---|
| 1 | AI evidence setup, PR [#47](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/47) (line 2) | claude-code / claude-opus-5-5; base `49fc74e` | AGENTS.md, `log.csv` and README, trailer rule and CI job, CLAUDE.md, spec-reviewer | L3 | `edited`: human review found 2 defects (wrong React web claim; rollout impact) | manual + review, pass | 2 / 1 | Review: [human-intervention.md C2](human-intervention.md); pipeline: `commit-trailers` job in `ci.yml` |
| 2 | Occupancy capacity and estimates, MET-41, PR [#57](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/57) (line 4) | antigravity / gemini-4-carbon; base `6df0d31` | Occupancy SDD specs and service bootstrap, staff API, OpenAPI, PostgreSQL/RabbitMQ CI job | L3 | `none` in code; human PR review requested changes | tests + CI + review, pass | 6 / 2 | Review: [occupancy review.md](../../.ai/sdd/specs/occupancy/review.md); tests: `apps/occupancy-service/occupancy/tests/`; pipeline: `test-occupancy` job |
| 3 | Idempotency and concurrency tests, MET-46, PR [#60](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/60) (line 15) | antigravity / gemini-4-carbon; base `c67630f` | Split-share, 8-way PostgreSQL concurrency, out-of-order and RabbitMQ retry/DLQ tests | L3 | `none`; review requested the concurrency and real-broker tests | tests + review, partial (CI did not run on `2640bd9`) | 8 / 2 | Tests: [`test_idempotency.py`](../../apps/occupancy-service/occupancy/tests/test_idempotency.py); review: [human-intervention.md C2](human-intervention.md) |
| 4 | PR [#54](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/54) review fix, MET-84 (line 8) | claude-code / claude-opus-5-5; base `2d4cdc4` | Merge `main`, resolve nginx/runner/gitleaks conflicts, one shared gitleaks config | unknown | `none` in code; earlier review on PR #54 requested changes (nginx upstream resolution) | tests + manual, pass | unknown / unknown | Test: [nfr-002-component-boundaries.md](../testing/nfr-002-component-boundaries.md), [nfr-002-review-fixed-verified.json](../testing/nfr-002-review-fixed-verified.json) |
| 5 | PR [#65](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/65) review fixes, MET-132 (line 20) | copilot / unknown; base `e984c98` | Apply review fixes to the deployed-contract system test and evidence | L3 | `none`; review found a secret-scan failure and a conflict | tests, pass | 1 / 1 | Test: [nfr-083-interface-contracts.md](../testing/nfr-083-interface-contracts.md), [nfr-083-final.json](../testing/nfr-083-final.json); pipeline: `deployed-contracts` job |

No deployment evidence from the shared dev VM exists yet. Line 20 notes "dev-VM evidence remains unavailable".

## Limitations

- **Effort is not recorded.** `human_minutes` is `unknown` in every `log.csv` row, and no source holds an estimate.
  The snapshot's effort column says "not recorded", and its estimate column is empty by design.
- **The log starts on 2026-12-06** (PR #47). Earlier AI use is visible only in commit trailers (from 2026-10-13) and
  spec `review.md` files. Commits before the trailer rule mostly carry no `Agent:` trailer.
- **Handles from git data.** The current [contributions.md](contributions.md) was generated with `--no-api`.
  Git maps an author to a handle through a GitHub no-reply address, an author name that is itself a known handle, or
  the team-maintained alias file [author-handles.json](author-handles.json) (git author name or `log.csv` label ->
  GitHub handle; never e-mail addresses). With it, every commit author is mapped.
  - The aliases `Xia`/`xia` -> `jpx2026`, `Elizabeth Kokkonen` -> `Eevuskha` and `judit.giner` -> `judigive-prog`
    were added during review by the planning agent (claude-code) from the handles already used in the project (PR reviews, Linear, merge commits); each member should confirm their own entry in the PR.
  - PR authorship from git data is the member with most commits on the merged branch. The `<owner>/` in "Merge pull
    request #N from <owner>/<branch>" names the repository the branch lived in (23 PRs came from the team's earlier
    repository `judigive-prog/MetroIsJustABus`), not the PR author, so it is not used for authorship.
  - Running the generator with the GitHub API (`GITHUB_TOKEN`) maps authors by GitHub's own records instead.
- **PR reviews are not in the snapshot.** The GitHub API was rate-limited (60 requests per hour unauthenticated), so
  the snapshot was generated from git data only. Its review column points to [human-intervention.md](human-intervention.md),
  which holds the PR review record (MET-152).
- **The team register is outside the repository.** The Linear document "Engineering Evidence and Individual
  Contributions Register" is linked by title only, and its content is not reproduced here.
- **Prompts are not stored** in the repository ([agent-context.md](agent-context.md)).
