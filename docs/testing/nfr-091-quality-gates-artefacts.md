# NFR-091 — quality gates and versioned artefacts (MET-139)

Requirement: the pipeline shall run automated quality checks and create versioned deployable artifacts (Must).
Spec: [.ai/sdd/specs/pipeline-artefacts/](../../.ai/sdd/specs/pipeline-artefacts/). Pipeline:
[.github/workflows/ci.yml](../../.github/workflows/ci.yml).

## What the pipeline does

| Stage | Jobs | Result |
|---|---|---|
| Quality gates | `lint`, `contracts`, `deployed-contracts-architecture`, `deployed-contracts-data01`, `deployed-contracts-duplicates`, `deployed-contracts`, `containerisation`, `pipeline-guards`, `secret-scan`, `security`, `test-metro-common`, `test-disruption-sim`, `test-validator-sim`, `test-web`, `test-payment-sim`, `test-ticketing`, `test-core`, `test-notification`, `test-occupancy` (+ `commit-trailers` on PRs) | all must pass |
| Create | `build-images` (core-backend, notification-service, occupancy-service, ticketing-service, payment-sim, validator-sim, disruption-sim, web) | image `ghcr.io/<repo>/<component>:<git SHA>` with OCI `revision`/`version`/`source` labels; pushed on push to `main` only |
| Record | `artefact-manifest` | run artefact `artefact-manifest` (`artefacts.json`, `status: created`, reference and digest per image), job summary table; 90-day retention |
| Promote | `deploy-dev` (push to `main`, protected environment `dev`) | after a successful `docker stack deploy`: run artefact `promotion-dev` (`status: promoted`) and job summary |

Before this change `build-images` did not wait for `security`, `test-validator-sim` or `test-web`, the web image
was not built, images carried no revision label and no digest was kept. `commit-trailers` stays outside
`build-images.needs` because it runs on PRs only (a skipped need would skip the build on push); it still blocks the PR.

## Where developers and agents see it

- Run page, **Summary**: "Artefacts created (NFR-091)" (every run, including PRs: built, not published) and
  "Artefacts promoted to dev (NFR-091)" (deploying runs).
- Run page, **Artifacts**: `artefact-<component>`, `artefact-manifest`, `promotion-dev`.
- Registry: `docker buildx imagetools inspect ghcr.io/<repo>/<component>:<sha>`; the label
  `org.opencontainers.image.revision` names the commit.

## Verification

| Check | Result |
|---|---|
| `tests/pipeline` (20 tests, `req("NFR-091")`) on the old `ci.yml` | 8 of 9 workflow guards failed, as intended (only the PR-only exception guard passed) |
| `tests/pipeline` on the new `ci.yml` | 20 passed |
| `actionlint` on `ci.yml` | only the existing custom runner label `dev` is reported (not introduced here) |
| GitHub CI run of this change | pending: the PR run shows the created manifest; the dev promotion record appears only after merge to `main` |

## Limitations and open points

- Not run locally: image builds, upload/download of run artefacts, the self-hosted `deploy-dev` steps. They need
  GitHub CI; the evidence is the first run after this change.
- `deploy-dev` needs `python3` on the self-hosted dev runner (standard library only, Python >= 3.9).
- PR builds are not pushed, so their manifest has no digest (`null`), and `github.sha` on a PR is the merge
  commit; the PR head is kept as `headRevision`.
- `deploy-dev` pulls the six dev-stack service images (`core-backend`, `notification-service`, `ticketing-service`,
  `payment-sim`, `occupancy-service`, `web`); `validator-sim` and `disruption-sim` are built and recorded as run
  artefacts (`NFR-096`), not deployed to the dev Swarm stack.
- Not covered here: verifying that deployed containers run the manifest digests and end-to-end tracing (MET-142,
  NFR-094); production deployment and its approval gate (MET-141, NFR-093); release versions beyond the git SHA.
- Branch protection with required status checks is still off ([working agreement](../process/working-agreement.md),
  section 5.1), so a red PR can be merged by hand; on `main` the `needs` chain still blocks build and deploy.
