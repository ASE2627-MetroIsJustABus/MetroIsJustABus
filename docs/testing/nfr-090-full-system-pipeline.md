# NFR-090 — Automate full-system build and tests (MET-138)

Linear: [MET-138](https://linear.app/metroisjustabus-ase/issue/MET-138). NFR-090 (Must): a CI/CDE/CD pipeline shall
automatically build and test the complete system from the repository. Spec:
[full-system-pipeline](../../.ai/sdd/specs/full-system-pipeline/). Branch `claude/quirky-meitner-7h5v4d`, base
`6d37199` (which includes the unmerged MET-147, MET-86, MET-98, MET-113 and MET-195 commits), 2026-12-09.

## Pipeline after this change

[.github/workflows/ci.yml](../../.github/workflows/ci.yml) runs on every pull request to `main` and every push to `main`.

```
lint, contracts, deployed-contracts{-architecture,-data01,-duplicates,} (NFR-083), containerisation (NFR-096),
pipeline-guards (NFR-091/093), quality-gate-selftest (NFR-084), architecture (NFR-004/032/090), secret-scan, security,
test-{metro-common, disruption-sim, validator-sim, web, payment-sim, ticketing, core, notification, occupancy}
        │ all must succeed
        ▼
build-images  (8 images; pushed as ghcr.io/<repo>/<component>:<git sha> on push only)
        ├───(push to main)───▶ integration-dev (self-hosted dev VM integration + system tests)
        ▼
artefact-manifest (NFR-091)
        │
        ▼
pipeline-gate (always runs; also needs commit-trailers) ── fails on any failed / cancelled / unexpected skipped job
        │ success, push to main only
        ▼
deploy-dev    (self-hosted dev VM: pre-checks, migrations, docker stack deploy of that sha, post health checks)
        │
        ▼
verify-dev    (self-hosted dev VM: digest check + smoke checks for production promotion)
```

| Acceptance criterion | Where it is met | Verified by |
|---|---|---|
| AC-1 builds and tests the complete system on repository events | triggers `pull_request`/`push` on `main`; a test job per component (9); `architecture` job (new) runs `tests/architecture`; `deployed-contracts` runs full-stack Compose system checks; `build-images` builds every Dockerfile under `apps/` and `simulators/` | `test_pipeline_runs_on_repository_events`, `test_every_component_is_tested`, `test_architecture_guards_run_in_ci`, `test_every_deployable_image_is_built_and_deployed` |
| AC-2 a failure is reported and blocks progression | `build-images` now needs every quality and test job (added `architecture`, `security`, `test-validator-sim`, `test-web`); `pipeline-gate` (new) reports every job's result and fails on any problem; `deploy-dev` runs only on `pipeline-gate` success | `test_failures_block_build_and_deploy`, gate script tests, negative controls |
| AC-3 deployable containerised version deployed to dev | push to `main`: images tagged with the commit SHA, then `deploy-dev` pulls and deploys exactly that tag | `test_every_deployable_image_is_built_and_deployed`; dev deployment evidence: MET-147 |

Before this change, a failing web test, validator-sim test or HIGH/CRITICAL security finding did not stop images
from being pushed and deployed to dev, and the 24 NFR-004/NFR-032 architecture guards ran in no CI job.

## Guards (tests/architecture/test_nfr090_full_system_pipeline.py)

The checks read the repository, not a list in the test: component folders (`apps/*`, `simulators/*`, `packages/*`
with `pyproject.toml` or `package.json`), Dockerfiles, and the `ghcr.io/${REPO}/<name>:${TAG}` images of
`deploy/stack/dev.yml`. So a new component, Dockerfile, stack service or CI job that is not wired into the pipeline
fails CI. Each check has a negative control that mutates a parsed copy of the workflow (job removed from `needs`,
image dropped from the matrix, gate without `if: always()`, deploy not behind the gate, self-hosted job on pull
requests, new component without tests) and asserts the exact problem is reported.

`scripts/ci/pipeline_gate.py` (stdlib only) is unit tested for: all success; failure; cancelled; `commit-trailers`
skipped on push (allowed) and on pull request (blocked); another skipped job (blocked); no jobs (blocked); exit codes.

`deploy-dev` uses `!cancelled() && needs.pipeline-gate.result == 'success' && push && main` instead of the implicit
`success()`, so the skipped `commit-trailers` ancestor on push does not also skip the deployment.

## Observed results (local, 2026-12-09)

| Check | Result |
|---|---|
| New guards against the previous ci.yml (test first) | 6 failed, 20 passed: no architecture job; `build-images` not waiting for `security`, `test-validator-sim`, `test-web`; no gate |
| `pytest tests/architecture` after the change | 50 passed (24 existing + 26 new) |
| `actionlint` 1.7.12 on ci.yml | only the pre-existing custom runner label `dev` warning (unchanged line) |
| `ruff check .`, `ruff format --check .` | pass |
| `contracts/deployed/tests`, `test_data01_safety.py`, metro_common, validator-sim tests | 4, 5, 11, 5 passed |
| Event and AsyncAPI contract drift checks (metro_common) | pass |
| `bash scripts/ci-check.sh --allow-skip` | ruff, architecture, trailers, bandit PASS; gitleaks and Trivy SKIP (not installed); uv-based gates FAIL in this sandbox because its `clean_env` drops the TLS proxy settings (`invalid peer certificate: UnknownIssuer`), not because of the change |

Not observed here: the GitHub Actions run of this branch, Docker image builds, the full-stack Compose system checks
and a dev deployment. Confirm them on the PR's CI run and on the first push to `main` after merge (there
`pipeline-gate` should list `commit-trailers: skipped` and pass, and `deploy-dev` should run).

## Limitations

- **Depends on MET-147:** on `origin/main` today `apps/web/Dockerfile` exists but is not built; the guard reports
  that. The web image build comes from MET-147, which this branch is based on.
- **Reproducibility:** `core-backend`, `notification-service`, `disruption-sim` and `validator-sim` have no
  committed `uv.lock`, so their CI jobs and images resolve dependencies at run time. Two clean runs can install
  different versions. Fixing this (commit lockfiles, `--locked` in CI and Dockerfiles) changes dependency versions and
  Trivy coverage, so it is left for a separate change. GitHub Actions are pinned by major tag, not by SHA.
- **Required check not enforced:** `main` has no branch protection (working-agreement.md, open point 1). Making
  `Full-system pipeline gate (NFR-090)` the required status check is a repository-settings decision for the team.
- **Simulators not deployed:** `disruption-sim` and `validator-sim` are tested but have no image and are not in
  `deploy/stack/dev.yml`.
- **Integration tests on the dev VM** (`integration-dev`, commented out in ci.yml) are still not enabled; post-deploy
  verification is the health and replica check in `scripts/deploy/check-dev-environment.sh post`.
- Production deployment, versioned release artefacts and source-to-deployment traceability are NFR-091/NFR-094+
  (MET-139 and later), not this issue.

## Reproduce

```bash
uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/architecture -q
```
