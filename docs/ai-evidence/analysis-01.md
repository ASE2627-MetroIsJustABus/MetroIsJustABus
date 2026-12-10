# AI Effectiveness, Defects, Effort & Pipeline Analysis (ANALYSIS-01)

- **Linear Issue:** [MET-175](https://linear.app/metroisjustabus-ase/issue/MET-175)
- **Repository Snapshot:** `HEAD` at `e4be531`
- **Git Commit Observation Period:** `2026-10-13` to `2026-12-10` (210 non-merge commits)
- **`log.csv` Observation Period:** `2026-12-06` to `2026-12-10` (107 delegated task rows)
- **Related Evidence Pages:** [`lifecycle.md`](lifecycle.md), [`human-intervention.md`](human-intervention.md), [`contributions.md`](contributions.md), [`recording-practice.md`](recording-practice.md)

---

## 1. Definitions & Measurement Boundaries

- **Autonomy (`L1`/`L2`/`L3`):** `L1` = AI suggested, human wrote; `L2` = AI produced, human edited; `L3` = AI produced end-to-end, human reviewed.
- **Human Intervention (`none`/`edited`/`rewritten`):** Describes committed output relative to AI output (`none` = kept as produced; `edited` = modified by human; `rewritten` = replaced).
- **Validation Result (`pass`/`partial`/`fail`):** `pass` = all targeted checks ran and passed; `partial` = subset passed locally while CI/Docker/DB gates remain pending; `fail` = verification failed.
- **Non-extrapolation rule:** Metrics below report exact counts over **known** rows only (`n` stated explicitly); `unknown` fields are never estimated or used to infer project-wide success rates.

---

## 2. Quantitative Summary

### 2.1 Git Commit Trailers (`git log --no-merges`)

| Metric | Count |
|---|---|
| Total non-merge commits | 210 |
| Commits with `Agent:` trailer | 112 |
| Pre-rule commits without `Agent:` trailer | 98 |
| `Human-Intervention: checked and edited` | 1 |
| `Human-Intervention: edited` | 34 |
| `Human-Intervention: missing` | 1 |
| `Human-Intervention: none` | 76 |

### 2.2 `log.csv` Autonomy, Intervention, Validation & Tools

| Dimension / Value | Rows |
|---|---|
| `autonomy=L3` | 90 |
| `autonomy=unknown` | 17 |
| `human_intervention=edited` | 14 |
| `human_intervention=none` | 85 |
| `human_intervention=unknown` | 8 |
| `validation_result=partial` | 67 |
| `validation_result=pass` | 32 |
| `validation_result=unknown` | 8 |
| `tool=Codex` | 4 |
| `tool=antigravity` | 61 |
| `tool=claude-code` | 31 |
| `tool=codex` | 10 |
| `tool=copilot` | 1 |

### 2.3 Defects, Rework & Effort (Known-Sample Totals Only)

| Metric | Known Rows (`n`) | Unknown Rows | Total (Known) | Mean (Known) |
|---|---|---|---|---|
| `defects_found` | 81 | 26 | 72 | 0.89 |
| `rework_iterations` | 79 | 28 | 36 | 0.46 |
| `human_minutes` | 1 | 106 | 62 | 62.00 |

---

## 3. Where Agents Helped, Failed, or Required Intervention (Linked Cases)

| Date | Task | Reqs | Tool / Model | Autonomy / Intervention | Validation | Defects / Rework | Link |
|---|---|---|---|---|---|---|---|
| 2026-12-07 | MET-42 | FR-051;NFR-006;NFR-014;NFR-015;NFR-016;NFR-022;NFR-056 | antigravity/gemini-4-carbon | L3 / none | tests+review (partial) | 11 / 3 | PR #59 |
| 2026-12-07 | MET-46 | FR-055;NFR-013;NFR-014;NFR-016;NFR-022 | antigravity/gemini-4-carbon | L3 / none | tests+review (partial) | 8 / 2 | PR #60 |
| 2026-12-07 | MET-45 | FR-054;FR-101;FR-103;NFR-057 | antigravity/gemini-4-carbon | L3 / none | tests+review (partial) | 5 / 1 | PR #58 |
| 2026-12-09 | unknown | NFR-083 | antigravity/gemini-4-hydrogen | L3 / none | tests+manual (partial) | 3 / 1 | unknown |
| 2026-12-08 | MET-195 | FR-045;NFR-013 | antigravity/gemini-4-hydrogen | unknown / none | review (partial) | 2 / 1 | d782f095f17de439c5b4ffc1652267b0a6f83fb3 |
| 2026-12-08 | ci-local-check | NFR-080;NFR-081;NFR-083;NFR-084;NFR-054;NFR-055 | antigravity/gemini-4-hydrogen | L3 / none | tests+manual (partial) | 1 / 1 | PR #69 |
| 2026-12-08 | MET-92 | NFR-013 | claude-code/claude-opus-5-5 | L3 / none | tests+ci-check (partial) | 1 / unknown | unknown |
| 2026-12-09 | MET-144 | NFR-096;NFR-054;NFR-004;NFR-032 | claude-code/claude-opus-5-5 | L3 / none | tests+manual (partial) | 1 / 1 | commit dde6d14 (evidence fce78eb; 318d6ff) on branch MET-144-containerisation |

### Verification Controls That Caught or Prevented Problems
- **Human PR Review:** Caught multi-defect logic and domain gaps in early whole-service delegations (for example `MET-41` PR #57, `MET-45` PR #58, `MET-46` PR #60) and nginx upstream caching in `MET-84` PR #54.
- **Automated CI & Security Gates (`ci.yml`, `scripts/ci-check.sh`):** `gitleaks` flagged false-positive credential patterns (`MET-132` PR #65); `commit-trailers` enforced `Req:`/`Agent:`/`Human-Intervention:` attribution; `ruff` and contract checks caught OpenAPI/formatting drift.
- **Architecture & Planted-Fault Tests:** Ownership and authz inventory checks (`MET-86`, `MET-113`, `MET-129`) verified that planted rule violations fail tests rather than passing silently.
- **Local Gate Runner (`scripts/ci-check.sh`):** Introduced after repeated push-then-fail cycles so agents run `ruff`, contracts, and unit/integration checks before pushing.

---

## 4. Pipeline & Deployment Outcomes

- **Local & DinD Stack Verification:** `MET-145` (`PR #87`, [`docs/deploy/dev-host-setup.md`](../deploy/dev-host-setup.md)) verified all 16 services (`1/1` converged), 6/6 `/health/ready` 200 responses, 0 unapplied migrations across 5 Django DB services, and idempotent host setup.
- **Deployment Limitation:** Shared dev/prod VM deployment remains unverified in repo artefacts because the shared VM environment is external to local/CI DinD runs.

---

## 5. Missing Data & Methodological Limitations

- **Effort (`human_minutes`):** Unrecorded (`unknown`) in 106 of 107 `log.csv` rows (recorded in 1 row(s)); overall human time cost cannot be quantified.
- **Pre-rule history:** 98 non-merge commits predating the 2026-12-06 trailer rule lack `Agent:` trailers and `log.csv` entries.
- **Single recorded autonomy level:** All non-unknown `log.csv` rows record `L3` (0 `L1`, 0 `L2`), so autonomy progression must be inferred from task scope and validation rigor rather than L-level.
- **Partial local runs:** Several rows on Windows/restricted hosts record `validation_result=partial` when `uv`, Docker, or PostgreSQL were unavailable locally and full verification was deferred to GitHub CI.

---

## 6. Final Contribution & Evidence Snapshot Review (for `DEL-03` & `DEL-06`)

- Cross-check [`contributions.md`](contributions.md) (generated by `scripts/evidence/contributions.py`), [`lifecycle.md`](lifecycle.md), and [`human-intervention.md`](human-intervention.md) alongside this analysis for the final report (`DEL-03`) and individual defence (`DEL-06`).
