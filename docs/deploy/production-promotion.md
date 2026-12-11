# Automatic dev deployment and gated production promotion (NFR-093)

MET-141. Spec: [.ai/sdd/specs/production-promotion/](../../.ai/sdd/specs/production-promotion/). Dev operation:
[dev-environment.md](dev-environment.md). Like the dev page, this page holds **names only**, never secret values.

## Flow

```text
push to main ─► CI (.github/workflows/ci.yml)
                  quality, contract, test jobs ─► build-images (ghcr.io/<repo>/<name>:<sha>)
                  ─► deploy-dev   automatic, [self-hosted, dev]
                  ─► verify-dev   dev runs <sha>; smoke via published ports; artifact dev-promotion-manifest
CI completed ─► Promote to production (.github/workflows/promote-prod.yml)
                  gate          every required gate of that CI run succeeded (else: red, nothing deployed)
                  deploy-prod   waits for approval (environment production), [self-hosted, prod]
```

- **Dev is automatic.** Every push to `main` that passes the CI jobs is deployed to dev and verified with no human
  step. The GitHub environment `dev` must have no required reviewers.
- **Every verified commit becomes a production candidate.** It goes to production only after the gate passes and a
  reviewer approves it on the protected environment `production`.
- **One promotion at a time** (concurrency group `promote-prod`). A newer candidate replaces an older one that has
  not started yet. Production promotion runs in a separate workflow so that a pending approval never holds up the
  next dev deployment.

## Validation gates

| # | Gate | Where | Blocks when |
|---|---|---|---|
| 1 | Lint, secret scan, security scan, self-test, container guards, pipeline tests | `lint`, `secret-scan`, `security`, `quality-gate-selftest`, `containerisation`, `pipeline-guards` | any finding above the job's threshold or failing guard/self-test |
| 2 | Contracts and disposable full-stack checks | `contracts`, `deployed-contracts-architecture`, `deployed-contracts-data01`, `deployed-contracts-duplicates`, `deployed-contracts-isolation`, `deployed-contracts` | contract drift, incompatible interface, failed DATA-01 / duplicate-effect / isolation checks |
| 3 | Unit and integration tests of every component | `test-*` (9 jobs) | a failing test |
| 4 | Versioned images and artefact manifest | `build-images` (8 checks), `artefact-manifest` | an image fails to build or push, or manifest is incomplete |
| 5 | Dev deployment and dev VM tests | `deploy-dev`, `integration-dev` | missing secret or image, failed migration, a service not healthy and ready within 300 s, a rolled-back update, or failing dev-VM integration/system tests |
| 6 | Dev verification | `verify-dev` | a dev service runs another version than `<sha>`, an image has no registry digest, a published port does not answer 2xx |
| 7 | Promotion gate | `promote-prod.yml` `gate` | the CI run is not a push to `main` of this repository, is for another commit, did not conclude `success`, or any gate 1–6 is missing or did not conclude `success` |
| 8 | Human approval | environment `production` | the reviewer rejects or does not approve |
| 9 | Same artefact | `deploy-prod` | a pulled image's digest differs from the one dev runs (`promotion-check.sh verify`) |
| 10 | Prod deployment checks | `deploy-prod` | the same pre-check, migration, post-deploy health and smoke checks as dev fail |

The list of required CI jobs is versioned in [`deploy/promotion-gates.yml`](../../deploy/promotion-gates.yml). The
`pipeline-guards` tests fail when a `ci.yml` job is neither in that list nor exempted with a reason, so a new CI job
cannot be left out silently. Exempted today: `commit-trailers` (pull requests only).

Every promotion writes the commit, the CI run and the image digests into the job summaries. Together they record
source → artefact → deployment (NFR-094).

## One-time setup (repository admin and prod VM admin)

The repository cannot do these steps itself. Until they are done, `deploy-prod` cannot run (it waits for a runner
labelled `prod`).

1. **Prod VM (MET-143):**
   - Docker with `docker swarm init`.
   - A self-hosted GitHub Actions runner for this repository with the labels `self-hosted` and `prod`. Do not give
     the prod VM the `dev` label.
   - Published ports 8000–8003, 8080 and 8443, as in dev (an override cannot remove ports). External traffic uses
     the web nginx over TLS on 8443 with the prod VM's own `web_tls_cert` / `web_tls_key` secrets; 8080 answers 308
     (NFR-052, [nfr-052-tls.md](../testing/nfr-052-tls.md)). Block 8000–8003 at the host firewall.
2. **GitHub environment `production`** (Settings → Environments):
   - required reviewers, at least one team member, and "Prevent self-review";
   - deployment branches: `main` only;
   - environment variable `PROD_PUBLIC_HOST`: the host name clients use for prod. It goes into `ALLOWED_HOSTS`.
3. **GitHub environment `dev`:** no required reviewers, so dev stays automatic.
4. **Swarm secrets on the prod VM.** Use the same names as dev, with new values, never copied from dev.
   `scripts/deploy/check-dev-environment.sh pre` lists them from `deploy/stack/dev.yml`. For example:

   ```bash
   printf '%s' "$(openssl rand -base64 32)" | docker secret create core_db_password -
   ```

   Create the JWT key pair (`core_jwt_private_key`, `core_jwt_public_key`) and `validator_token` as described in
   [dev-environment.md](dev-environment.md). Then check the names only:

   ```bash
   REPO=<owner/repo, lowercase> TAG=<sha> ENV_LABEL=Prod bash scripts/deploy/check-dev-environment.sh pre
   ```
5. **First deployment.** As in dev, the migration step needs the stack (`metro_ticketing-db`) to exist. Deploy
   once by hand on the prod VM:

   ```bash
   REPO=<repo> TAG=<sha> PROD_PUBLIC_HOST=<host> docker stack deploy --resolve-image never -c deploy/stack/dev.yml -c deploy/stack/prod.override.yml metro
   ```

   From then on, only the pipeline changes production.

## Production stack

Production is `deploy/stack/dev.yml` plus [`deploy/stack/prod.override.yml`](../../deploy/stack/prod.override.yml).
The override only sets `JWT_ISSUER=metro-prod` and `ALLOWED_HOSTS` with `${PROD_PUBLIC_HOST}` for the core,
ticketing, notification and occupancy services and their workers. Everything else (images, networks, secrets
names, health checks, `failure_action: rollback`) is the dev definition, so the two environments do not drift.
Replica counts and rollout settings are MET-146.

## Rollback

- **A failed service update** rolls back by itself in Swarm. The post-deploy check then fails the job
  (`update rolled back`).
- **By hand:** `docker service rollback metro_<service>`.
- **Whole stack to an earlier commit:** open the `Promote to production` run of that commit and use "Re-run all
  jobs". The gate re-checks that commit's CI run, a reviewer approves, and its images are deployed again. The dev
  manifest artifact is kept for 30 days. Migrations follow expand/contract and are not reversed.
- **Whole stack to the last known good** (the last commit whose smoke check passed in production, NFR-073):
  `bash scripts/deploy/rollback.sh rollback` on the prod host, without a GitHub run. See
  [smoke-checks-and-rollback.md](smoke-checks-and-rollback.md).

## Controlled exercise

### Run here (2026-12-09, no dev or prod VM, no GitHub run)

`tests/pipeline/test_production_promotion.py` checks the gates against the real `ci.yml`, `promote-prod.yml`, the
gate list and the stack files. CI runs it in the `pipeline-guards` job.

- **Successful promotion:** every required check concluded `success` → the gate passes and the CLI exits 0.
- **Blocked promotion:** each of the 18 required jobs fails in turn → each run is blocked and names the failed gate.
  Also blocked:
  - a gate that is `skipped`, `cancelled`, `timed_out`, `action_required` or has no result;
  - a missing `verify-dev`;
  - a failed attempt next to a passed one;
  - a pull-request run, another branch, another commit, a run that failed;
  - a truncated job list.
- **Same artefact:** `record` passes when dev runs the commit and blocks when one service (`web`) runs another
  version. `verify` passes for equal digests and blocks a different digest, a manifest of another commit and a
  missing manifest.
- **Pipeline structure:**
  - dev deploys on push to `main` with no approval;
  - `verify-dev` follows it;
  - no gate job uses `always()` or `continue-on-error`;
  - the promotion runs only after CI of a push to `main`, checks out that commit and needs the gate, the
    `production` environment and the `prod` runner;
  - production never builds an image;
  - the prod steps run in the right order;
  - the prod override leaves no dev host or dev JWT issuer.

  Two negative controls showed that the tests catch regressions:
  - removing `verify-dev` from the gate list made 3 tests fail;
  - removing the `push` condition from the gate job made 1 test fail.
- `docker compose -f deploy/stack/dev.yml -f deploy/stack/prod.override.yml config` gave every deployed service
  `JWT_ISSUER=metro-prod` and the prod host.
- `promotion-check.sh smoke` was tested against a local HTTP server: it exits 0 when every URL answers and exits 1
  on a 404 or a refused connection.
- `run-ticketing-migrations.sh` was tested with a stubbed `docker`. It passes the same `docker service create`
  arguments as the inline dev step it replaces, including the fallback to `metro_default`.

### Still to run on the real runners (needs the prod VM, MET-143)

Record the run links here when done:

1. Merge to `main`. CI deploys and verifies dev. In `Promote to production`, `gate` passes and `deploy-prod`
   waits for approval. Approve it: prod is deployed and its summary shows the same digests as `verify-dev`.
2. **Blocked by a gate:** take a CI run on `main` that failed (or wait for one). Its `Promote to production` run
   has a red `gate` listing the failed jobs, and `deploy-prod` is skipped. To check a run offline:

   ```bash
   gh api "repos/<owner>/<repo>/actions/runs/<run_id>" > run.json
   ```

   ```bash
   gh api "repos/<owner>/<repo>/actions/runs/<run_id>/jobs?filter=latest&per_page=100" > jobs.json
   ```

   ```bash
   uv run --no-project --with pyyaml==6.0.2 python scripts/deploy/promotion_gate.py --run run.json --jobs jobs.json --sha <head_sha> --policy deploy/promotion-gates.yml --workflow .github/workflows/ci.yml
   ```
3. **Blocked by the approval:** reject a pending `deploy-prod`. Production stays on the previous commit.

## Limitations and open items

- **Not yet run on real runners.** The prod VM, its runner, the `production` environment and the prod secrets do
  not exist yet (MET-143). No production deployment has run. Dev deployment by CI existed before this change.
  `verify-dev` has not run on the dev VM yet.
- **No system tests against the deployed dev stack.** System-level checks run on disposable stacks in
  `deployed-contracts-*` and on throw-away dev-VM dependencies in `integration-dev`.
- **Required reviewers are a GitHub setting.** If the `production` environment has no reviewers, `deploy-prod`
  runs right after the gate. The pipeline cannot check this setting with its read-only token.
- **The workflow must be on `main` to start.** `workflow_run` workflows only start from the default branch, so
  `promote-prod.yml` does nothing until it is merged.
- **Out of scope:**
  - replica counts and rollout tuning in prod (MET-146);
  - release version tags in addition to the SHA (MET-139);
  - ingress and TLS (MET-143).
- **Workers keep `ALLOWED_HOSTS`.** The prod override sets it for workers too, although they serve no HTTP, only
  so that no dev host name stays in the prod configuration.

NFR-092 (integration and system validation before each promotion stage, with blocked and successful records):
[docs/testing/nfr-092-promotion-gate.md](../testing/nfr-092-promotion-gate.md).
