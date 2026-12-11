# MET-148 / NFR-100 verification

Branch `MET-148-deployment-recovery`; clean starting base `f4ae5951173d1095b4042f1464ac1f024e8ef23f`. Human request authorises implementation and disposable local resources; human review/effort/code intervention remain unknown. No stage/commit/push/PR/issue change.

## Source and release-path audit

Original project brief v1.1 pp9–10, SHA-256 `741e07b02fec62088465246ef39ea486d1ed01596449f9038a7828af6ab86f4d`: automated build/test, versioned artefacts, gates, traceability, deployment validation and recovery mechanisms are general obligations. NFR-100 is the team's derived requirement; Swarm, directory locks and saved ServiceSpecs are implementation choices, not assignment-mandated rollback technology.

Existing build-images uses SHA tags, immutable digest artefact records, normal failing-step semantics and no continue-on-error. deploy-dev depends on build-images, artefact-manifest and pipeline-gate; production reuses the gated dev digests without rebuilding. Existing NFR-098 Swarm policies roll individual services back; NFR-073 post/smoke checks and manual rollback preserve a last-good commit. Gaps: no automatic whole-application recovery, no attempt-wide lock, unresolved partial updates, and dev promotion before final smoke. The new coordinator runs those checks before accepted-state replacement and promotion. Legacy specifications/records alone are not verified acceptance.

The existing host-only legacy script and new coordinator now share a lock. Existing pipeline guards were adapted to assert the new guarded boundary and its prepare hook, preserving order/failure/promotion assertions. No released contract/model/migration or infrastructure stack definition changed.

## Focused verification and failures during development

- Tests first: new test module could not load the not-yet-created coordinator (collection failure). After code, 11 coordinator checks passed; the remaining workflow test failed until integration. Final targeted command: `uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/pipeline/test_nfr100_deployment_recovery.py -q`: **17 passed, exit 0**.
- Initial Windows full pipeline run: **33 failed, 121 passed** (WSL bash selected, HTTP subprocesses missing Windows SYSTEMROOT, plus one stale workflow-step assertion). Git Bash retry: **19 failed, 135 passed**; remaining platform-specific fake executable paths and clean HTTP subprocesses are not Swarm evidence. A narrow HTTP diagnostic exposed WinError 10106. No assertions were weakened or tests skipped. A proposed smoke implementation change was reverted entirely; final validation uses a clean Linux snapshot as described below.
- First real startup-failure run found recovery incorrectly rejecting Swarm's already-started automatic rollback. This was an implementation defect; recovery now waits for that transition and verifies exact accepted specs. Unit regression covers it. A final audit found digest-only references broke existing SHA-tag promotion comparisons; pins now retain both SHA tag and immutable digest, with a dedicated test. Failure/recovery smoke outputs now have separate numbered filenames, and readiness logs survive failed commands; the focused regression asserts retained failure output and nonzero exit. Final coordinator type hints pass `uvx mypy scripts/deploy/recover_release.py` (no issues); final fixture exercise passed after these changes.
- Runner development also caught missing Python imports/quote errors before the final pass. These were corrected; they are not reported as successful deployment tests.

## Real Docker/Swarm exercise

`docker context show` reported `desktop-linux`; outer daemon **29.9.3**, Swarm **inactive**. Only labelled disposable nested `docker:29-dind` daemons were initialized. An overlay service actually converged; missing `/proc/net/ip_vs` before module use was not treated as proof of inability. No outer swarm init/leave, shared service, registry tag or dev/prod mutation.

Command: `uv run tests/system/run_deployment_recovery.py --out docs/testing/nfr-100-deployment-recovery/runtime.json` (**exit 0; all assertions pass; cleanup exit 0**). The runner asserts ownership before use/removal and always removes the daemon and anonymous data volumes, including failure paths. Outer host ports are not published; HTTP is reached inside the isolated daemon. This is a **synthetic HTTP API + worker + durable SQLite fixture**, using the actual production coordinator, real image builds, Docker Engine updates and Swarm scheduling. It is not a full Django-stack or GitHub/VM E2E proof. Existing production readiness/business smoke defaults are unchanged; fixture checks explicitly override them to exercise real readiness/catalogue reads/version and persisted data.

[Raw evidence](nfr-100-deployment-recovery/runtime.json) records commands/child exit codes, image manifests, accepted specs, observed 503s, post-recovery API/config/data and cleanup. Baseline synthetic revision is `a` repeated 40 times, startup candidate `b` repeated 40 times, readiness candidate `c` repeated 40 times. They identify built fixture artefacts, not source commits. Final manifest identities (derived from the recorded Docker build output):

- `a`: `sha256:2a6a51e269903897b78e3369b848fee53c6f55878beca5af8c13caaf408f0573`
- `b`: `sha256:6fad81b73cf82b448457d7838cf9627d3a08ad47865ba58090ce24aeb3f23d6e`
- `c`: `sha256:0774b7d4986b206a95762b59990eac88e5af1bad7972bd7c56b04567bb8bc6d8`

Recovered API/worker image references retain the baseline SHA tag and its exact `a` manifest digest; complete recovered specs equal the accepted record.

| Scenario | Expected failure / independent checks |
| --- | --- |
| A: real failed build | Dockerfile COPY of deliberately absent input exits nonzero; promotion sentinel absent; accepted record byte-identical; old revision and durable catalogue still answer |
| B: failed deployment | worker startup exception triggers Swarm rollback; coordinator detects failure and restores **both** API and worker specs/configuration; candidate remains exit 1, recovery separately pass |
| C: started but unready | both candidate tasks run; API /health/ready returns 503; coordinator fails readiness and restores accepted specs; catalogue read, old revision and original configuration pass |
| Data/identity | same durable catalogue row survives both updates/recoveries; recovered complete ServiceSpecs equal acceptance; no database/broker/volume rollback or data deletion |

Configuration checks: `docker stack config -c deploy/stack/dev.yml` and the same command with `-c deploy/stack/prod.override.yml` both exited **0** with task-only REPO/TAG/host placeholders; rendered configuration was not printed. `bash -n scripts/deploy/rollback.sh` exited **0**. Final worktree `uvx ruff@0.16.9 check .` and `uvx ruff@0.16.9 format --check .` exited **0**, **891 Python files** formatted.

## Mandatory local gates

Final command: `bash scripts/ci-check.sh` in a disposable Linux/docker:dind validation environment: **exit 0, all 29 selected gates PASS**, no scanner/gate skips. The snapshot contains HEAD plus these worktree changes, normalised LF, no existing dotenv/private-key/secret files; Git metadata is read-only and points to this same branch/base. No additional Git worktree, `--all` or `--allow-skip`. Source is copied into the nested daemon's Linux filesystem. Required OS packages include bash, git, curl, openssl, coreutils and tzdata; Europe/Lisbon timezone lookup passed a preflight. Pinned gitleaks **8.30.1**, Trivy **0.77.0**, ruff **0.16.9**. Task-only RabbitMQ scheduler bounds/service-user readiness address local resource/cookie races; gate commands/assertions/scanners/thresholds stay unchanged.

[Final gate output](nfr-100-deployment-recovery/local-gates.txt). The [initial wrapper attempt](nfr-100-deployment-recovery/local-gates-initial.txt) stopped while printing a Trivy Unicode table through Windows cp1251, so it was not a pass. A [second complete run](nfr-100-deployment-recovery/local-gates-tzdata.txt) exited 1 solely because the minimal Alpine image lacked timezone data for core unit/integration collection. The final rerun installs tzdata and uses UTF-8 output; all checks pass without source/test weakening. Earlier Windows-bind snapshot scans traversed explicitly excluded virtualenvs slowly; only temporary cache locations changed during that abandoned run, not source coverage.

Final selected results: pipeline **159 passed**; architecture **105 passed**; release **18 passed**; report **10 passed**; metro_common **36 passed**; disruption **3 passed**; payment **50 passed**; core **328 passed** plus **5 real integration passed**; notification **208 passed** plus **5 real integration passed**; ticketing **359 passed, 1 existing fast-suite skip** plus **184 real integration passed, zero skips**; occupancy **81 passed** on PostgreSQL/RabbitMQ. The fast ticketing suite does not start payment-sim; its separate integration gate does. Both migration drift checks pass. Contract/quality/guard tests, Bandit and Trivy pass; zero HIGH/CRITICAL dependency findings. Existing Pika deprecation warnings remain visible.

Focused NFR-100 tests **17 passed**, `uvx mypy scripts/deploy/recover_release.py` reports no issues, and pinned ruff check/format pass. Final expected-failure assertions also validate the exact missing-input build error, `met148_worker` rollback during convergence, and readiness-stage failure against the retained runtime evidence. Default-rule gitleaks 8.30.1 scans relevant history (`origin/main..HEAD`, zero new commits) and all changed/new working files with no leaks; no allowlist was broadened.

## Acceptance and limitations

| Criterion | Readiness |
| --- | --- |
| 1: failure signal, invalid release not accepted | Build dependency guards, coordinator unit checks and real build-failure scenario; all 29 local gates pass; ready for human review |
| 2: failed deployment restores last valid release and checks it | Real two-role Swarm startup/readiness scenarios; exact spec/image/config and persistent-data assertions; full existing application deployment unverified |
| 3: build versus deployment recovery and retained evidence | Separate child exit/result fields, unchanged acceptance after build, whole-fixture recovery after deployment; raw evidence retained |

See [operational/migration limits](../deploy/deployment-recovery.md) and [design](../../.ai/sdd/specs/deployment-recovery/design.md). One fixed manager/runner state directory is required; independent manager filesystems/arbitrary Docker operators are outside this lock. First failure without acceptance cannot restore a nonexistent version. No destructive migration operation was found in the current audit, but no blanket backward-compatibility guarantee is inferred; MET-197 startup migration debt remains. No full application/system, private-registry eviction recovery, production migration rehearsal, runner cancellation or host-failure recovery was verified. Human review remains required.

## Changed files and final hygiene

Tracked changes:

- `.github/workflows/ci.yml`
- `.github/workflows/promote-prod.yml`
- `docs/ai-evidence/log.csv`
- `docs/deploy/smoke-checks-and-rollback.md`
- `scripts/deploy/rollback.sh`
- `tests/pipeline/test_nfr073_smoke_rollback.py`
- `tests/pipeline/test_nfr091_pipeline.py`
- `tests/pipeline/test_nfr094_version_trace.py`
- `tests/pipeline/test_production_promotion.py`

New files:

- `.ai/sdd/specs/deployment-recovery/design.md`
- `.ai/sdd/specs/deployment-recovery/requirements.md`
- `.ai/sdd/specs/deployment-recovery/review.md`
- `.ai/sdd/specs/deployment-recovery/tasks.md`
- `docs/deploy/deployment-recovery.md`
- `docs/testing/nfr-100-deployment-recovery.md`
- `docs/testing/nfr-100-deployment-recovery/local-gates-initial.txt`
- `docs/testing/nfr-100-deployment-recovery/local-gates-tzdata.txt`
- `docs/testing/nfr-100-deployment-recovery/local-gates.txt`
- `docs/testing/nfr-100-deployment-recovery/runtime.json`
- `scripts/deploy/recover_release.py`
- `tests/pipeline/test_nfr100_deployment_recovery.py`
- `tests/system/run_deployment_recovery.py`

Tracked `git diff --stat`: **9 files, +69/-32**. Combined working changes (including the 13 untracked files): **22 files, +3248/-32**. `git diff --check` passes, staging is empty, branch/base unchanged. Default-rule final gitleaks reports no leaks. Verified task containers/networks/volumes and source snapshots are removed; the outer context remains `desktop-linux`, Swarm inactive. Unknown/shared resources and official base-image caches are preserved.
