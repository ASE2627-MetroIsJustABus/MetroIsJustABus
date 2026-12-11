# NFR-092: integration and system validation before promotion (MET-140)

NFR-092 (Must): integration and system validation run before promotion, and a failing required validation prevents
promotion. Tasks: T-08 to T-12 in [production-promotion/tasks.md](../../.ai/sdd/specs/production-promotion/tasks.md).
Recorded 2026-12-11.

## Stages, validations and enforcement

| Stage | Integration/system validations that must succeed first | Enforcement point | Guard test | Evidence |
|---|---|---|---|---|
| Push to `main` → `deploy-dev` (ci.yml) | `deployed-contracts-architecture`, `-data01`, `-duplicates`, `-isolation` (Compose system runners) and their aggregate `deployed-contracts`; `containerisation` (full containerised environment); `test-ticketing`, `test-core`, `test-notification`, `test-occupancy` (integration tests on PostgreSQL and RabbitMQ) | `deploy-dev` `needs: pipeline-gate`, which needs all of them; `scripts/ci/pipeline_gate.py` fails on any failure, cancellation or unexpected skip (NFR-090) | `test_every_integration_and_system_job_precedes_the_dev_deployment`, `test_the_full_system_gate_blocks_on_a_failed_integration_or_system_job` | `blocked.txt` (stage 1), `passed.txt`; PR run 48669218001 |
| same | **`integration-dev`** (dev-VM integration tests and system runners) | **`deploy-dev` `needs: integration-dev`** (added here) with `if: !failure() && !cancelled()`. It is push-only, so it cannot sit in `pipeline-gate` | same, plus `test_control_integration_dev_removed_from_deploy_dev_is_caught` | runs 48537651661 and 48499848313 show the gap this closes |
| CI success → production (promote-prod.yml) | every job of ci.yml, including all of the above plus `deploy-dev`, `verify-dev` and `integration-dev`, as listed in `deploy/promotion-gates.yml` | `gate` job (`scripts/deploy/promotion_gate.py`): the CI run must be a push to `main` of this repository that concluded `success`, for the commit being promoted, with every required check `success`. `deploy-prod` `needs: gate` and waits for approval on the `production` environment | `test_every_integration_and_system_job_is_a_required_promotion_gate`, `test_the_promotion_gate_refuses_anything_but_a_successful_push_to_main`, `test_the_promotion_gate_blocks_on_each_failed_integration_or_system_job` | `blocked.txt` (stage 2), `passed.txt`; promote run 48614588251 |

**How the guard finds these jobs:** integration and system jobs are detected from what they run (a system runner,
`-m integration`, real PostgreSQL or RabbitMQ, or the dev-VM integration script). A new job is therefore covered
automatically. The ten known jobs are pinned so the detection cannot shrink unnoticed.

**Negative controls:** each removes one job from a chain and the guard reports exactly that job:
- `integration-dev` from `deploy-dev`'s `needs`;
- `test-ticketing` from `pipeline-gate` and `build-images`;
- `integration-dev` from the promotion policy.

## Gap fixed

**Before:** `integration-dev` needed only `build-images` and ran beside `deploy-dev`, so a failed `integration-dev`
did not stop the dev deployment.

**In the records:** CI runs
[48537651661](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/actions/runs/48537651661) and
[48499848313](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/actions/runs/48499848313) show
`integration-dev` failing, then `Deploy to dev` starting 2 seconds later and succeeding.

**The fix:** `deploy-dev` now also needs `integration-dev`. Both use the single dev runner, so in the records they
already ran one after the other; the extra dependency adds no time.

**Production was already safe:** the promotion gate always required `integration-dev`.

## Deliberate failure (local, reproducible)

The fixtures in [nfr-092-promotion-gate/fixtures/](nfr-092-promotion-gate/fixtures/) are the recorded job list of
the successful CI run 48651409810 (push to `main`, commit `f4ae5951`). The `deliberate-*` copies change exactly one
required job to `failure`.

| Record | Command | Result |
|---|---|---|
| [blocked.txt](nfr-092-promotion-gate/blocked.txt), stage 1 | `NEEDS="$(cat fixtures/deliberate-pipeline-gate-needs.json)" EVENT_NAME=push python scripts/ci/pipeline_gate.py` | exit 1, `Blocked by deployed-contracts-duplicates: failure` |
| blocked.txt, stage 2 | `python scripts/deploy/promotion_gate.py --run fixtures/deliberate-ci-run.json --jobs fixtures/deliberate-ci-jobs.json --sha <sha> --policy deploy/promotion-gates.yml --workflow .github/workflows/ci.yml` | exit 1, `BLOCKED`: `gate 'Integration and system tests (dev VM)' (integration-dev) concluded failure` |
| [passed.txt](nfr-092-promotion-gate/passed.txt) | the same two commands on the unmodified record | exit 0: `All 28 jobs passed`, `Promotion gate PASSED` |

Stage 1's `integration-dev` dependency is enforced by GitHub's `needs`, not by a script. Its proof is the guard and
its negative control.

## Real records

[nfr-092-promotion-gate/github-runs.json](nfr-092-promotion-gate/github-runs.json), from the public GitHub API:

| Record | What it shows |
|---|---|
| **Blocked by failed system checks:** PR run 48669218001 | two `deployed-contracts` system jobs failed; the NFR-090 gate failed; build, `integration-dev`, deploy and verify were skipped |
| **Blocked on `main`:** run 48583415905 | image builds failed; the NFR-090 gate failed; deploy and verify were skipped; the promote run 48585141410 was cancelled before any job started |
| **Gap before this change:** runs 48537651661, 48499848313 | `integration-dev` failed and `deploy-dev` still succeeded |
| **Successful:** run 48610583628 (`7235c020`) then promote run 48614588251 | every CI job succeeded; promotion gate `success`; `Deploy to production` still queued (see Limitations) |

A first promote run for the same commit, 48615073627, concluded `failure` at the gate. Its reason is only in the job
log, which the public API does not serve without a token; it is recorded as is.

## Limitations

- **The production deploy has never run.** `deploy-prod` needs a self-hosted runner labelled `prod`, and none is
  online. Promote runs therefore wait (48614588251 has been queued since 2026-12-10 18:26 UTC), and later runs are
  cancelled by the workflow's concurrency group before any job starts. This is a known operational gap, not fixed
  here.
- **The dev-stage fix has not run in CI yet.** It takes effect on the next push to `main`.
- **Integration tests also run on pull requests**, in the `test-*` and `deployed-contracts-*` jobs. `integration-dev`
  runs only on pushes to `main`, so a pull request is not validated on the dev VM before merge. That is by design
  (NFR-095: the self-hosted runner never runs pull-request code).
