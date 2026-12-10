# NFR-084: static analysis and code-quality checks on every change

NFR-084 (Must) says: "Automated static analysis and code quality checks shall run on every change." This page
records the agreed gates, where their configuration lives, the proof that a violation fails a gate, where the
results are kept, and the open points (MET-133, 2026-12-09). Tasks:
[.ai/sdd/specs/static-analysis/tasks.md](../../.ai/sdd/specs/static-analysis/tasks.md).

**Scope decision.** The requester chose this scope in the MET-133 session: the gates CI already ran are the
agreed baseline. This change pins ruff, proves the gates block, and keeps their results. It adds no new analyser and
does not widen any rule set. mypy and wider rules are open points (below).

## Gates

Every gate runs on every pull request to `main` and on every push to `main` (`.github/workflows/ci.yml`, `on:`).

| Check | CI job | Tool and version | Configuration (versioned) | Fails on | Blocks `build-images` |
|---|---|---|---|---|---|
| Python lint | `lint` | ruff 0.16.9 (pinned by this change) | `ruff.toml`: `E4, E7, E9, F, I`, line length 120 | any finding (exit 1) | yes |
| Python format | `lint` | ruff 0.16.9 | `ruff.toml` | any file that would be reformatted | yes |
| Python security static analysis | `security` | bandit 1.9.4 | flags in ci.yml: `-lll -ii`, excludes `tests/`, `test_*.py`, `migrations/`, `.venv/`, `node_modules/` | HIGH severity with at least medium confidence | no (open team decision, [nfr-055-security.md](nfr-055-security.md)) |
| Dependency CVEs | `security` | Trivy 0.77.0 (SHA-256 checked) | flags in ci.yml | HIGH/CRITICAL in committed lockfiles | no (same decision) |
| Secrets in commits | `secret-scan` | gitleaks 8.30.1 (SHA-256 checked) | `.gitleaks.toml` | any finding in the PR or push range | yes |
| TypeScript lint | `test-web` | ESLint 9 (`apps/web/package-lock.json`) | `apps/web/eslint.config.js` | any error | no (job added in MET-129, outside `needs`) |
| Model/migration drift | `test-ticketing`, `test-occupancy` | Django `makemigrations --check` plus system checks | the models | a model change without a migration | yes |
| Contract drift | `contracts` | repository generators | `contracts/` | generated contract differs from the committed one | yes |
| Gate self-test (new) | `quality-gate-selftest` | pytest + the ci.yml commands | `tests/quality/` | a gate that no longer fails on a seeded violation | yes |

"Blocks `build-images`" means the image build (and so the dev deployment on `main`) waits for the job. Every job
fails its own check on the PR. GitHub does not stop a merge on a failed check: `main` has no branch protection or
required checks ([working-agreement.md](../process/working-agreement.md), section 5, open point 1).

## A violation fails the gate

`tests/quality/test_nfr084_static_analysis_gates.py` (all tests `@pytest.mark.req("NFR-084")`) reads the ruff lint,
ruff format and bandit commands from ci.yml. It runs them unchanged on a temporary tree that holds the repository's
`ruff.toml` and one seeded file:

| Seeded violation | Gate | Expected | Observed (local, 2026-12-09) |
|---|---|---|---|
| none (clean control file) | ruff lint, ruff format, bandit | pass | pass |
| unused import (F401) | ruff lint | exit 1, GitHub annotation on file and line | exit 1, `::error title=ruff (F401),file=…violation.py,line=2,…` |
| undefined name (F821) | ruff lint | exit 1 | exit 1 |
| unsorted imports (I001) | ruff lint | exit 1 | exit 1 |
| unformatted code | ruff format | exit 1 | exit 1, `Would reformat: apps/demo/unformatted.py` |
| `hashlib.md5` (B324, HIGH) | bandit | exit 1 | exit 1 |
| `eval` (B307, MEDIUM) | bandit | pass: below threshold, listed in the report | pass |
| `hashlib.md5` under `tests/` | bandit | pass: path excluded | pass |

Other tests in the file check that:
- no gate command has `--exit-zero` or `|| true`;
- ruff and bandit are pinned, with the same versions in `scripts/ci-check.sh`;
- `ruff.toml` still selects `F`, `I` and `E9`;
- the gate jobs are not conditional, and `build-images` needs `lint`, `secret-scan`, `contracts` and
  `quality-gate-selftest`.

Command (CI job `quality-gate-selftest`, and a gate in `scripts/ci-check.sh`):

```bash
uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/quality -o 'markers=req: Requirement traceability' -q
```

Result: 11 passed.

### The self-test catches a weakened gate

Each change below was made on purpose, the self-test was run, and the file was restored from a copy. Afterwards
`git status` showed no change to these files.

| Change made (then reverted) | Result | Failing tests |
|---|---|---|
| ci.yml: ruff lint gets `--exit-zero` | 4 failed, 7 passed | `test_gates_are_pinned_and_cannot_be_turned_into_warnings`, `test_ruff_lint_gate_fails_on_a_seeded_violation` (F401, F821, I001) |
| ci.yml: bandit gets `--exit-zero` | 2 failed, 9 passed | `test_gates_are_pinned_…`, `test_bandit_gate_fails_on_a_high_severity_finding` |
| ruff.toml: `F` removed from `select` | 3 failed, 8 passed | `test_ruff_rule_set_still_covers_the_seeded_violations`, `test_ruff_lint_gate_fails_…` (F401, F821) |
| ci.yml: `quality-gate-selftest` removed from `build-images.needs` | 1 failed, 10 passed | `test_static_analysis_gates_block_the_image_build` |
| `apps/core-backend/common/permissions.py`: `import json` added on line 1, then the real gate `uvx ruff@0.16.9 check . --output-format=github` on the repository | exit 1 | annotations for F401 (`json` imported but unused), I001 and F404 on that file |

## Feedback tied to a source revision

- **On the PR:** ruff runs with `--output-format=github`, so each finding appears as an annotation on the changed
  line in the PR "Files changed" view and in the check run of that commit.
- **Kept per revision:** with `if: always()`, so also when the gate fails, the `lint` job uploads
  `nfr084-static-analysis-lint-<sha>` (`ruff-check.json`, `ruff-format.txt`, `revision.json`). The `security` job
  uploads `nfr084-static-analysis-security-<sha>` (`bandit.json` with all severities, `revision.json`). `revision.json`
  holds the commit SHA (`GITHUB_SHA`, the merge commit on a PR), the PR head SHA, the event, the ref, the run id and the
  tool version. Each job writes a one-line count to its run summary. Artifacts follow the repository's artifact
  retention setting (GitHub default: 90 days).
- **Local run of the two report steps** (the step scripts taken from ci.yml, with the GitHub variables set by hand,
  on `0117c19`): both exit 0. `ruff-check.json` holds 0 findings. `bandit.json` holds 34 findings, all LOW. The
  run summary lines were `ruff findings: 0` and `bandit findings by severity: LOW=34`.

## Not verified here

- **No GitHub Actions run yet.** The new job, the annotations and the artifacts were checked locally only. The
  branch was not pushed from the agent session (AGENTS.md hard rule). The first CI run on the PR gives the
  revision-linked evidence: the check run of `quality-gate-selftest`, and the two `nfr084-static-analysis-*`
  artifacts. Link that run here. To show a blocked PR, push a throw-away commit with an unused import to a test
  branch: the `lint` check goes red with an annotation, and `build-images` is skipped.
- `scripts/ci-check.sh` was run as described in the PR; Trivy and gitleaks are not installed in the agent container.

## Open points for the team

1. **mypy.** conventions.md says "mypy and ruff pass with no new ignores". mypy is a dev dependency of core-backend,
   notification-service, occupancy-service, disruption-sim and validator-sim, but no job runs it and there is no
   mypy configuration. Without django-stubs, `mypy . --ignore-missing-imports` reported 173 errors in core-backend
   and 130 in notification-service, and none in disruption-sim and validator-sim (2026-12-09). Decide: add a gate
   for the clean components, configure django-stubs, or change conventions.md.
2. **Wider ruff rules.** Adding `B, UP, C90, SIM, S` gives 4 018 findings today, 3 795 of them `S101` (`assert`,
   mostly in tests). Each rule family needs a decision and per-path ignores.
3. **ESLint has no self-test.** `test-web` runs `npm run lint`, but `tests/quality` does not seed a TypeScript
   violation (that would need `npm ci` in the job). `test-web` is also outside `build-images.needs`.
4. **Required checks.** Until `main` is protected with required status checks, a red gate shows on the PR but does
   not stop a merge (working-agreement open point 1).
5. **`security` in `build-images.needs`.** Left as it was: an open decision recorded in
   [nfr-055-security.md](nfr-055-security.md).
