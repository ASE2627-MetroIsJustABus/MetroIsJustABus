# MET-141: design

## Flow

```text
push to main
  └─ CI (.github/workflows/ci.yml)
       lint, contracts, deployed-contracts, secret-scan, security, test-*, pipeline-gates
       └─ build-images (ghcr.io/<repo>/<name>:<sha>)
            └─ deploy-dev          [self-hosted, dev], environment dev (no reviewers: automatic)
                 └─ verify-dev     [self-hosted, dev]: dev runs <sha>, smoke via published ports,
                                   uploads artifact dev-promotion-manifest (image digests)
CI run completed
  └─ Promote to production (.github/workflows/promote-prod.yml, on workflow_run of CI)
       ├─ gate          ubuntu-latest: promotion_gate.py checks the CI run and every required job
       └─ deploy-prod   [self-hosted, prod], environment production (required reviewers)
                        pull <sha> images, verify digests = dev manifest, pre-check, migrations,
                        stack deploy (dev.yml + prod.override.yml), post-check, smoke
```

## Why a separate workflow for production

`ci.yml` has a workflow-level concurrency group for pushes to `main` (no cancellation). A production job inside
`ci.yml` would keep the run in progress while it waits for approval, so the next push to `main` would wait too and
dev would no longer deploy automatically (PP-1). `promote-prod.yml` runs on `workflow_run` of `CI`, so the CI run
ends after `verify-dev`, and production promotions queue in their own group `promote-prod` (a newer candidate
replaces an older one that is still waiting to start).

`workflow_run` runs with the default branch's workflow and secrets. To keep pull-request code out of it (PP-8):
the gate job runs only when the triggering run's event is `push` and its head repository is this repository, it
checks out `head_sha` of that push to `main`, and `deploy-prod` needs the gate.

## Gates (PP-3)

`deploy/promotion-gates.yml` lists the `ci.yml` job ids that must succeed. `promotion_gate.py` expands them into
the check names GitHub reports (job `name`, matrix `include` entries expanded) and blocks when:
- the run is not a `push` to `main`, its `head_sha` is not the commit to deploy, or its conclusion is not `success`;
- a required check is missing, or any check with that name did not conclude `success` (`skipped` counts as
  not passed).

A test keeps the list complete: every `ci.yml` job is required unless it is listed with a reason under
`not_required` (today only `commit-trailers`, which runs on pull requests only).

## Same artefact (PP-5)

`verify-dev` writes `promotion-manifest.txt` (`repo`, `tag`, and `image <name> <repo digest>` per application
image) from the images dev runs, after checking every stack service runs `ghcr.io/<repo>/<name>:<sha>`.
`deploy-prod` downloads it from the triggering run, pulls the same tags and fails if any digest differs.

## Production stack

`docker stack deploy -c deploy/stack/dev.yml -c deploy/stack/prod.override.yml metro`. The override changes only
what differs per environment: `JWT_ISSUER=metro-prod` and `ALLOWED_HOSTS` with `${PROD_PUBLIC_HOST}` (environment
variable of the `production` environment). Same secret names, created on the prod VM with their own values.
Replica counts and rollout settings stay as in dev until MET-146 decides them.

## Rejected options

- Production job inside `ci.yml`: blocks dev deployments while waiting for approval (see above).
- A separate full `prod.yml`: two 400-line files drift; the override keeps one definition.
- Trusting `needs:` alone: it does not cover `security`, `test-web` and `test-validator-sim`, which `build-images`
  does not need today, and a gate list that is not checked silently loses new jobs.
