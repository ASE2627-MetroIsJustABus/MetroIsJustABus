# Requirements — quality gates and versioned artefacts (MET-139)

Requirement: **NFR-091** (Must, CI/CDE/CD): the pipeline shall run automated quality checks and create versioned
deployable artifacts. Source: Requirements Specification v0.2, section 3.10.

Authorisation: the human request "Work on Linear issue MET-139" (2026-12-09) authorises the tasks in `tasks.md`.
Human review of the PR remains required (principle 10). No open assumption (A-xx) is involved.

## Acceptance criteria (from MET-139, made checkable)

| ID | Criterion | Verified by |
|---|---|---|
| AC-1 | No deployable image is built before every automated quality gate of `ci.yml` has passed | `test_build_waits_for_every_gate` |
| AC-2 | Every deployable component with a Dockerfile is built as an image | `test_every_deployable_dockerfile_is_built` |
| AC-3 | Each image is identified by its source revision: tag = git SHA (never `latest`) and OCI labels `revision`, `version`, `source` | `test_images_are_versioned_by_revision` |
| AC-4 | Images are published to the registry only on push to `main`; PR builds are checked but not published | `test_images_published_only_on_push` |
| AC-5 | The digest and reference of every image are retained in a run artefact (`artefact-manifest`) with a fixed retention, and shown in the job summary | `test_manifest_*`, `test_manifest_job_*` |
| AC-6 | A manifest marks artefacts as `created`; promotion to an environment is a separate, later record (`promoted`) written only after the deployment step succeeded | `test_promotion_*`, `test_deploy_*` |
| AC-7 | A failed gate, a failed image build or an incomplete manifest prevents promotion | `test_deploy_requires_manifest`, `test_combine_rejects_*` |

Out of scope (other issues): production deployment and its approval (MET-141, NFR-093), verifying deployed digests
against the manifest and end-to-end version tracing (MET-142, NFR-094), adding missing services to the dev stack
(MET-147), release versions beyond the git SHA.
