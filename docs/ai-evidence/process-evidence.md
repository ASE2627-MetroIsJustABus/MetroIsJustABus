# Process evidence: delegation, intervention, validation and pipeline behaviour (NFR-114)

NFR-114: collect evidence on delegated tasks, autonomy, human intervention, validation results, defects, rework,
effort and pipeline behaviour. Linear: [MET-153](https://linear.app/metroisjustabus-ase/issue/MET-153).
Companion page: [validation-register.md](validation-register.md) (NFR-112).

**Base and observation period:**

| Source | Covers | Snapshot |
|---|---|---|
| [`log.csv`](log.csv) | 102 rows, 2026-12-06 to 2026-12-10 | `origin/main` `cf17ac3` |
| Git history of `main` | 208 non-merge commits and 190 merge commits, 2026-10-13 to 2026-12-10 | `origin/main` `cf17ac3` |
| GitHub Actions | 332 workflow runs (`total_count` 332, all runs), 2026-12-01 to 2026-12-10 | Public REST API, read 2026-12-10 ~02:15 UTC |
| Pull requests | 129 PRs (#1–#129) | Public REST API, same read |
| PR reviews | PRs #89–#129 from the API (41 PRs); PRs #54–#75 from [human-intervention.md](human-intervention.md) | — |

The API is unauthenticated (60 requests per hour). 57 requests were used and the reading stopped at the budget, so
the review and job data are **partial** (see "Missing data"). The responses were cached outside the repository.

**Measured vs estimated:** every number on this page is counted from the sources above. Nothing is estimated.
Durations are measured by the API timestamps (`run_started_at` to `updated_at`), so they include queue time inside
a run.

## 1. Delegated tasks (`log.csv`)

102 rows. `recorded`: 99 `live`, 3 `retroactive`.

| Dimension | Counts |
|---|---|
| member | xia 46 · Lostirsan 30 · unknown 13 · alexwfaustino 7 · judigive-prog 3 · Eevuskha 2 · jpx2026 1 |
| tool | antigravity 56 · claude-code 31 · codex 10 · Codex 4 · copilot 1 (`codex`/`Codex` written two ways) |
| model | gemini-4-hydrogen 49 · claude-opus-5-5 26 · GPT-6 14 · gemini-4-carbon 7 · unknown 6 |
| activity (parts of the combined value, counted once per row) | docs 92 · test 62 · infra 61 · code 26 · design 14 · requirements 6 · review 1 · ci 1 |
| autonomy | L3 85 · unknown 17 · L1 0 · L2 0 |
| human_intervention | none 81 · edited 13 · unknown 8 · rewritten 0 |
| validation (parts) | manual 85 · tests 80 · ci-check 23 · review 8 · ci 7 |
| validation_result | partial 62 · pass 32 · unknown 8 · fail 0 |
| defects_found | known in 76 rows, sum **71**; 28 rows > 0, 48 rows 0; **unknown 26** |
| rework_iterations | known in 74 rows, sum **36**; 28 rows > 0; **unknown 28** |
| human_minutes | **unknown 101**, 1 row measured (62 min) |
| task_id / pr_or_commit unknown | 4 / 24 |

**Defects stated per member and tool:**

| Member | Tool | Defects |
|---|---|---|
| alexwfaustino | antigravity | 40 (all from human PR reviews #57–#60) |
| Lostirsan | claude-code | 16 |
| xia | antigravity | 6 |
| judigive-prog | claude-code | 2 |
| Eevuskha | antigravity | 2 |
| Lostirsan | codex | 1 |
| Lostirsan | copilot | 1 |
| unknown | codex | 1 |
| unknown | Codex | 1 |
| unknown | claude-code | 1 |
| jpx2026 | antigravity | 0 |

**Note on partial results:** 62 rows (61 %) have `validation_result` `partial`. 40 of the 45 `partial` rows by
`xia` say that tools were missing locally or that checks remain to run in CI.

## 2. Commit trailers (git)

The rule that every commit carries `Agent:` (and `Human-Intervention:` when an agent is named) was merged in PR #47
(`99a6edc`, 2026-12-07 09:31 UTC). Commits are split by commit time. Splitting by ancestry from `99a6edc` gives the
same 118 / 90.

| Non-merge commits on `main` | Total | No `Agent:` | claude-code | antigravity | codex | `Agent: none` |
|---|---|---|---|---|---|---|
| Before the rule | 118 | 98 | 3 | 17 | 0 | 0 |
| After the rule | 90 | **0** | 41 | 30 | 18 | 1 |

| `Human-Intervention:` | none | edited | rewritten | other | missing |
|---|---|---|---|---|---|
| Before the rule | 18 | 1 | 0 | 1 (`checked and edited`) | 98 |
| After the rule | 56 | 33 | 0 | 0 | 1 (the `Agent: none` commit, allowed) |

**After the rule, every commit is attributed:** 89 of 90 name an AI agent and 1 is `Agent: none`. Model spelling
varies: `claude-code/claude-opus-5-5` 29, `claude-code` 7 and `claude-code/unknown` 4, so the model is missing in 11
of the 41 claude-code commits.

## 3. Pipeline behaviour (GitHub Actions)

| Workflow / event | Runs | Success | Failure | Cancelled | Median duration (success / failure) |
|---|---|---|---|---|---|
| CI / pull_request | 218 | 157 (72 %) | 53 (24 %) | 7 | 4.5 / 0.8 min |
| CI / push (`main` only) | 109 | 78 (72 %) | 10 (9 %) | 21 | 2.4 / 8.0 min |
| Promote to production / workflow_run | 5 | 0 | **5 (100 %)** | 0 | — / 0.2 min |
| **All** | **332** | **235** | **68** | **28** | — |

One run was still in progress.

- **Failures by day:** 12-01 10 · 12-03 4 · 12-04 5 · 12-05 4 · 12-06 2 · 12-07 11 · 12-08 6 · 12-09 24 ·
  12-10 2. The rise on 12-09 coincides with 94 runs that day, the most in the period.
- **Branches with the most failed PR runs:** MET-59, MET-195, MET-41, codex/MET-116-service-auth,
  MET-118-web-security, MET-11, MET-66-tests, MET-29, with 2–3 each, across 116 PR branches. Failures are spread
  out, not concentrated.
- **Which jobs failed:** jobs were read for the 10 most recent failed runs only.
  - **Promote to production:** all 5 failed in job "Promotion gate (NFR-093)", step "Check every required gate".
    No run of this workflow has succeeded since its first run (2026-12-09 21:42 UTC).
  - **CI push on `main`:** in 1 of the 5 runs, the visible failed job is "Integration and system tests (dev VM)",
    step "Check that this runner is the development environment". In the other 4, the failing job is not among the
    first 30 jobs the API returned (CI has 33–36 jobs), so it is **not recorded** here.
  - **The commit history** has `cf17ac3` (2026-12-10, `fix(ci): unblock deploy-dev…`). It guards `deploy-dev` and
    `verify-dev` so that PR-only skipped jobs do not block them. The history does not say which of the failed runs
    this addresses.
- **Earlier PR-run failures,** 53 runs: the failing jobs were not read (API budget). The commit history and the
  [ci-local-check spec](../../.ai/sdd/specs/ci-local-check/tasks.md) (line 6) name contracts (MET-91) and gitleaks
  (MET-84, MET-118) failures before `ci-check.sh` existed.

### PR review rounds

| PR range | Source | Reviewed PRs | Changes requested | Approvals | Comments | Reviewers |
|---|---|---|---|---|---|---|
| #54–#75 | [human-intervention.md](human-intervention.md) C2 | as listed there | **9 PRs** with changes requested (#54, #56, #57, #58, #59, #65, #66, #67, #69); review findings as a comment on #60 | per PR in C2 | — | jpx2026 only |
| #89–#129 | API | 20 of 41 have a review; 21 none | **0** | 26 | 2 | jpx2026 18, alexwfaustino 10 |
| #1–#53 | human-intervention.md | none | — | — | — | — |
| #76–#88 | — | **not read** | — | — | — | — |

- **129 PRs in total:** 107 merged, 20 open, 2 closed without merge.
- **Authors:** Lostirsan 46, jpx2026 39, Eevuskha 24, judigive-prog 13, alexwfaustino 7.

## 4. Critical analysis

Each point cites its record.

### What worked

1. **Running the system found what unit tests did not.**
   - Live stack runs found 5 stated defects before review: `socket.gaierror` (MET-91), the scrape timeout
     (MET-127), and three in the dind exercise (MET-145).
   - They also found 3 gaps that were recorded instead of hidden: the DLQ without retry (MET-94), 500 instead of
     503, and a missing correlation_id (MET-127).
   - All are kept as attempts in the evidence. Register rows 1, 11–13; `log.csv` L48–L50.
2. **Human PR review found the most defects:** 37 stated defects in 9 register rows. It was strongest on the
   occupancy work (#57–#60: 6 + 5 + 11 + 8), where it found lost updates, misrouted dead letters and missing boarding
   data reported as zero. `log.csv` L8, L14, L16, L19.
3. **Checks that checked the checks.**
   - A planted value showed that the gitleaks allowlist missed commit-mode scans (MET-84, `log.csv` L12).
   - Breaking one rule per component showed that all 9 component test suites catch it (MET-129, `log.csv` L33).
4. **Attribution became complete once it was enforced:** no `Agent:` trailer missing after 2026-12-07, against 98
   of 118 before (section 2). A CI job (C5) enforces it.
5. **Running the gates locally followed from CI failures.** Contracts and gitleaks failures in CI led to
   `ci-check.sh` (`753035e`, ci-local-check spec line 6). Later `log.csv` rows record `ci-check` as a validation
   (23 rows).

### What did not work, or is weak

1. **Production promotion has never succeeded:** 5/5 runs failed at the same gate step (section 3).
2. **Most validation results are `partial`:** 62/102 rows. One member's second-tool checks are mostly syntax and
   format checks, with the real suites "remaining to run in CI". Their later CI outcome is not linked (`log.csv`,
   for example L13–L25, L74–L75).
3. **Review depth fell, or is not visible:** #54–#75 had 9 PRs with changes requested (plus findings on #60); #89–#129 had 0 changes
   requested in 28 reviews, and 21 of those 41 PRs had no review at the time of reading. Whether that reflects
   better PRs or lighter review is **not recorded**.
4. **Defects surfaced only after merge.**
   - TV-AC-10b came from MET-92 and was fixed in MET-195 (`log.csv` L39, `040e0bc`).
   - Merging MET-195 then broke the MET-98 probe's expectation (`b1b47e4`, PR #106).
   - MET-196 (unknown terms keys giving an unlimited ticket) is fixed only on an unmerged branch (`4404a3f`).
   - Register rows 7, 10, 15.
5. **A review claim was wrong:** a PR description claimed tests that did not exist (PR #80, `log.csv` L56), and two
   rows correct earlier validation claims ("CI did not run on …", L16, L19). An AI or author statement about
   validation was not reliable on its own; the reviewer's check found it.

### Interventions

- **Commit content:** after the rule, 33 of 90 commits are `Human-Intervention: edited` and 0 are `rewritten`
  (section 2).
- **Delegated tasks:** 13 of 102 rows are `edited`.
- **Policy-level interventions** (stop-and-ask decisions, review requests) are listed in
  [human-intervention.md](human-intervention.md) C2.
- **`none` does not mean no human involvement:** it means the committed content was not edited (human-intervention.md
  Part B).

### Which controls helped (from [validation-register.md](validation-register.md) section 3)

| Control | Defects stated |
|---|---|
| Human PR review | 37 |
| Live stack runs | 5 (+ gaps) |
| Component tests | 3 |
| Planted-violation checks | 1 (+ confirming 9/9 suites) |
| Spec review | 1 |
| CI | 1 (+ failures with no count) |
| Manual output check | 1 |
| Second-tool re-runs | 0 (no defect found in the 2 rows listed) |

## 5. Missing data

- **Effort:** `human_minutes` is measured in 1 of 102 rows. **No effort analysis is possible.**
- **Unknown values in `log.csv`:** `defects_found` in 26 rows, `rework_iterations` in 28, `autonomy` in 17,
  `human_intervention` in 8, `validation_result` in 8, `member` in 13, `pr_or_commit` in 24.
- **Autonomy values:** no row uses L1 or L2, so the scale gives no variation to analyse.
- **API coverage:**
  - reviews of PRs #76–#88 were not read;
  - failing jobs of 58 of the 68 failed runs were not read;
  - for 4 CI runs the failing job lies beyond the first page of jobs.

  A second read after the rate-limit reset, or an authenticated `gh`, would complete these.
- **Coverage periods differ:** Actions history starts 2026-12-01, `log.csv` 2026-12-06, and git 2026-10-13, so
  earlier work has no pipeline or task records.
- **Instructions and prompts** given to agents are not stored. The planning chat's independent re-checks are not
  recorded in the repository.
- **Work on unmerged branches is not counted,** for example MET-196, and the MET-103, MET-120 and MET-121 branches
  written on 2026-12-09/10.
