---
name: pre-push
description: >-
  Read-only pre-commit and pre-push CI verification. Runs scripts/ci-check.sh
  and any CI gates not covered by it (web, validator-sim, verification-policy,
  coverage thresholds), plus working-tree hygiene checks, before pr-prep or
  pushing. Use when the user asks for "/pre-push", "run CI checks locally", or
  "check everything before pushing".
argument-hint: "[--all] [--allow-skip]"
---

# Pre-Push

## Deadline mode (check first)
On when the user says `fast`, `deadline` or "we are under pressure", or when the project memory has an active
deadline note (`deadline-mode`) whose end date has not passed. Then work for the **fastest safe path to merge and demo**:
- Do only what this skill needs for its result. One recommendation, not a survey of options. Short output.
- Trust green CI on the head: do not rerun gates CI already passed. Run locally only what CI does not cover, or what
  the change makes risky. Never run `scripts/ci-check.sh --all` or long Docker runs unless a blocker depends on it.
- Only "breaks something" blocks (the `review-pr` Triage). Everything else is a follow-up with a draft Linear issue
  title, or a 2-minute edit.
- Prefer work on the delivery and demo path (dev deployment, a visible end-to-end journey, delivery evidence).
- **Never relaxed:** `AGENTS.md` hard rules, never weakening tests, commit trailers, the `log.csv` row, no push or
  merge by the agent, and honest reporting of what was not run.
- Run ruff, the fast guard suites and the tests of the **changed** components only. Leave the full matrix to CI, and list what was left to it.


Arguments given: "$ARGUMENTS" (`--all` runs every component; `--allow-skip` accepts missing scanners as `SKIP`).

Verify that local changes pass the CI gates of `.github/workflows/ci.yml` before committing or pushing. Stay read-only on source files unless the user explicitly asks to fix a failure; never commit, push, or merge.

## 1. Pre-flight & Sandbox
- Run `git status -s` and `git fetch origin main`. If the Bash sandbox blocks network, `.git/` writes, `uv`/`uvx` or Docker, rerun that command with `dangerouslyDisableSandbox: true`.
- Check for untracked `.env`, `*.env`, or `secrets/**` files (never read/print their contents — just flag their path and stop if tracked/staged).
- Note any drift or conflicts against `origin/main`.
- Check which tools are on PATH (`command -v docker uv uvx gitleaks trivy podman`). If some are missing, check the project memory for the known workaround on this machine (podman, scratchpad venv) and report any workaround used, since podman is not real Docker.

## 2. Run `scripts/ci-check.sh`
- Run `bash scripts/ci-check.sh` (runs changed-component gates vs `origin/main` in clean environments) or `bash scripts/ci-check.sh --all` if the user asks for every component. It is slow: use a long Bash `timeout` (up to 600000 ms) or `run_in_background: true` and wait for the completion notification.
- Know what `scripts/ci-check.sh` runs:
  - `uvx ruff@0.16.9 check .` and `uvx ruff@0.16.9 format --check .`
  - `tests/quality` (NFR-084 static-analysis self-test)
  - `contracts` (generate `--check` + validate OpenAPI/events/AsyncAPI)
  - `contracts/deployed/tests`, `test_data01_safety.py`, `test_nfr095_environment_separation.py` (when relevant paths change)
  - `tests/deployment` (NFR-096), `tests/pipeline` (NFR-091, NFR-093), `tests/architecture` (NFR-004, NFR-020, NFR-032, NFR-090), `tests/release`, `tests/report`
  - `commit trailers` (`Req:`, `Agent:`, `Human-Intervention:` on `origin/main..HEAD`)
  - `gitleaks` (committed range + uncommitted files), `bandit==1.9.4`, `Trivy`
  - `makemigrations --check --dry-run` + pytest for changed Python components (`ticketing-service` on `postgres:17`, `occupancy-service` on `postgres:17` + `rabbitmq:4`).
- If `gitleaks` or `trivy`/Docker are unavailable locally and the user accepts a partial run, re-run with `--allow-skip` and explicitly mark those gates as `SKIPPED` (never as `PASS`).
- If `scripts/ci-check.sh` fails on `start_rabbitmq` (`No such container: ci-check-rmq-*`), run `apps/occupancy-service` directly against throw-away `postgres:17` and `rabbitmq:4` containers using the CI env vars.
- Stop only containers and processes you started.

## 3. Extra CI Gates Not in `scripts/ci-check.sh`
Check `git diff --name-only origin/main...HEAD` + uncommitted files, and run any applicable CI job from `.github/workflows/ci.yml` that `ci-check.sh` omits:
- **Verification & coverage policy (NFR-086):**
  ```bash
  uv run --no-project --python 3.13 python -m scripts.testing.check_verification_policy --check
  uv run --no-project --python 3.13 --with pytest python -m pytest tests/testing/test_verification_policy.py -o pythonpath=. -o 'markers=req: Requirement traceability' -q
  ```
- **Web app (`apps/web` changed):**
  ```bash
  npm --prefix apps/web run lint && npm --prefix apps/web run test:unit
  ```
- **Validator simulator (`simulators/validator-sim` changed):**
  Run inside `simulators/validator-sim`:
  ```bash
  uv run --group dev --with pytest-cov pytest -m "not integration and not system" --cov=. --cov-config=../../.coveragerc --cov-report=term-missing --cov-fail-under=80
  ```
- **80% coverage threshold:** If Python component code changed, verify `--cov=. --cov-config=../../.coveragerc --cov-fail-under=80` (with `--with pytest-cov`) for the affected component, since `ci.yml` enforces 80% coverage.

## 4. Hygiene & Evidence Checks
- `git diff --check` (no trailing whitespace or conflict markers).
- Check `git status -s` for accidental untracked `uv.lock` files in packages without a committed `uv.lock`.
- If `docs/ai-evidence/log.csv` changed, validate CSV syntax and that every row has 18 columns with no empty fields (`unknown` if unmeasured).
- Verify no already-merged migrations were edited (`git log origin/main -- '*/migrations/*'`).

## 5. Report
Present a concise **Pre-Push Gate Report**:
- Table of **Gate | Status (`PASS` / `FAIL` / `SKIP`) | Notes** for every check attempted.
- Explicit list of CI-only checks not run locally (e.g., full Compose `run_distributed_architecture.py` / `run_data01.py`, `run_containerised_environment.py`, `build-images`, `deploy-dev`, `integration-dev`).
- Clear verdict: **Ready for `/pr-prep` / push** or **Blocked** (with exact failing file/command and suggested fix).
