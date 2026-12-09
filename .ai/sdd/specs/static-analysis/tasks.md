# Static analysis and code-quality gates (NFR-084, MET-133) — design note and tasks

NFR-084 (Must): "Automated static analysis and code quality checks shall run on every change."

**Scope.** The requester chose this scope in the MET-133 session on 2026-12-09: the gates that CI already runs
are the agreed baseline. This change adds proof that they block, and keeps their results. It does **not** add new
analysers or widen rule sets. mypy and a wider ruff rule set are open points for the team (see
[docs/testing/nfr-084-static-analysis.md](../../../docs/testing/nfr-084-static-analysis.md)).

**Design.**
- **Baseline gates (unchanged rules):** ruff lint (`ruff.toml`), ruff format, ESLint for `apps/web`
  (`apps/web/eslint.config.js`), bandit (HIGH severity and HIGH confidence, `security` job), Trivy (HIGH/CRITICAL
  dependency CVEs), gitleaks (`.gitleaks.toml`), `makemigrations --check` and contract drift. The tool configuration
  is versioned in those files and in `.github/workflows/ci.yml`.
- **Pinned tool versions:** CI ran `uvx ruff` unpinned, so a new ruff release could change the gate without a commit.
  ruff is pinned to `0.16.9`, the version the current tree passes with, in ci.yml and `scripts/ci-check.sh`. bandit
  (1.9.4), Trivy (0.77.0) and gitleaks (8.30.1) were pinned already.
- **Gate self-test:** `tests/quality/test_nfr084_static_analysis_gates.py` reads the ruff and bandit commands from
  ci.yml. It runs them on a temporary tree that holds the repository's `ruff.toml` and one seeded file. It asserts
  that a representative violation fails each gate and that the same tree without the violation passes. Because it
  uses the commands in ci.yml, a change that weakens a gate makes this test fail. Examples: `--exit-zero`, a removed
  rule, a removed step, or a gate that `build-images` no longer needs. The CI job `quality-gate-selftest` runs it.
- **Feedback tied to a revision:** ruff reports violations as GitHub annotations on the PR diff
  (`--output-format=github`). The `lint` and `security` jobs upload their full ruff and bandit reports and a
  `revision.json` (commit SHA, PR head SHA, run id) as the artifact `nfr084-static-analysis-<job>-<sha>`, even when
  the gate fails. The bandit report lists all severities; the gate fails only on HIGH.

## Tasks

| ID | Task | Done when |
|---|---|---|
| T-01 | Pin ruff in ci.yml and `scripts/ci-check.sh` | both use `ruff@0.16.9`; the self-test checks that they match |
| T-02 | Gate self-test with seeded violations (ruff F401/F821/I001, ruff format, bandit B324) and a clean control; also record the thresholds (MEDIUM bandit and `tests/` paths do not fail) | `@pytest.mark.req("NFR-084")` tests pass |
| T-03 | CI job `quality-gate-selftest`, needed by `build-images`; same gate in `scripts/ci-check.sh` | job in ci.yml; gate in the script summary |
| T-04 | Upload ruff and bandit reports with revision metadata from the `lint` and `security` jobs, also on failure | `upload-artifact` steps with `if: always()` |
| T-05 | Evidence in `docs/testing/nfr-084-static-analysis.md`: gate inventory, local demonstration, limitations | page lists observed results and open points |
| T-06 | Open (team): mypy (installed, never run), wider ruff rules, ESLint self-test, required status checks | recorded as open points; not done here |
