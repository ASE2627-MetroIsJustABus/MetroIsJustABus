# Design — full-system pipeline (NFR-090)

## Starting point (origin/main, 2026-12-09)

`ci.yml` already lints, checks contracts, scans secrets and dependencies, tests every component, builds six images
and deploys them to dev on push to `main`. Gaps found:

1. `tests/architecture/` (NFR-004 and NFR-032 guards, 24 tests) is not run by any CI job.
2. `build-images` does not wait for `test-web`, `test-validator-sim` or `security`, so a failing web test, validator
   test or HIGH/CRITICAL finding does not stop an image from being pushed and deployed to dev.
3. There is no single check that reports "the whole pipeline passed"; a branch-protection rule would have to list
   ~20 job names and be kept in sync by hand.
4. Nothing stops a new component, Dockerfile or job from being left out of the pipeline.

## Changes

- **`architecture` job:** runs `pytest tests/architecture` (plain pytest + PyYAML, no services).
- **`build-images.needs`** = every job except `commit-trailers` (PR-only; it would skip the build on push),
  `pipeline-gate` and `deploy-dev`.
- **`pipeline-gate` job** ("Full-system pipeline gate (NFR-090)"): `if: always()`, needs every job except
  `deploy-dev`. Runs `scripts/ci/pipeline_gate.py`, which reads `toJSON(needs)` and fails unless every result is
  `success`; the only allowed `skipped` is `commit-trailers` outside pull requests. A cancelled, failed or
  unexpectedly skipped job fails the gate and is listed. This is the one check to make required.
- **`deploy-dev`** needs `pipeline-gate` and runs only if its result is `success`, on push to `main`. The explicit
  `!cancelled() && needs.pipeline-gate.result == 'success'` avoids GitHub's implicit `success()` treating the
  skipped `commit-trailers` ancestor as a reason to skip.
- **Guard test** `tests/architecture/test_nfr090_full_system_pipeline.py` parses `ci.yml`, the component folders,
  the Dockerfiles and `deploy/stack/dev.yml`, and fails when: a component has no test job; a Dockerfile under
  `apps/` or `simulators/` or an image of the dev stack is not built; `deploy-dev` does not pull every stack image;
  `build-images` or `pipeline-gate` does not need the required jobs; `deploy-dev` is not behind the gate; a
  self-hosted runner can run on a pull request. Each check has a negative control on a mutated copy.
- **`scripts/ci-check.sh`** runs the architecture tests as a gate; AGENTS.md lists it.

## Decisions

- Gate logic is a Python script, not inline shell, so it is unit tested (stdlib only, no install step).
- `commit-trailers` stays out of `build-images.needs` (unchanged behaviour on push) but is in `pipeline-gate`, so a
  PR with bad trailers still shows a failed gate.
- Simulators without a Dockerfile (`disruption-sim`, `validator-sim`) are tested but not deployed: they are not in
  `deploy/stack/dev.yml`. The guard follows the stack file, not a list in the test.
