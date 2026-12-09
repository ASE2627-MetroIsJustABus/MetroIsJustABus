# Design — quality gates and versioned artefacts (NFR-091)

## Pipeline order (`.github/workflows/ci.yml`)

```
gates (lint, contracts, deployed-contracts-*, deployed-contracts, containerisation, secret-scan, security, pipeline-guards, test-*)
  -> build-images (matrix, one image per deployable component)
       -> artefact-manifest (combine, validate, summarise, retain)    status: created
            -> deploy-dev (push to main only, protected environment)  status: promoted (dev)
```

- `build-images.needs` lists **every** gate job. The only exception is `commit-trailers`: it runs on pull requests
  only, and a skipped `needs` entry would skip the build on push to `main`. It still blocks merge on the PR.
  `tests/pipeline` fails when a new job is added to `ci.yml` without being wired into `build-images.needs`.
- Matrix: core-backend, notification-service, occupancy-service, ticketing-service, payment-sim, validator-sim,
  disruption-sim, web (target `runner`). `contracts/deployed/Dockerfile` is a test harness, not a deployable component.
- Tag: `ghcr.io/<repo>/<component>:<github.sha>` only (conventions.md: image tag = git SHA). Labels:
  `org.opencontainers.image.revision`, `.version` (both the SHA), `.source`, `.title`.
- Push only on `push` events. On a PR, `github.sha` is the PR merge commit; the PR head is recorded as
  `headRevision`. PR images are not published, so their digest is `null`.

## Artefact records (`scripts/pipeline/artefacts.py`, stdlib only)

| Command | Where | Output |
|---|---|---|
| `record` | each build leg, after build-push | `artefact-<component>.json` (component, image, tag, reference, digest, published, dockerfile) |
| `combine` | `artefact-manifest` job | `artefacts.json` (`status: created`) + job summary. Fails if an expected component is missing, duplicated, or a published image has no valid `sha256:` digest |
| `promote` | `deploy-dev`, after `docker stack deploy` succeeded | `promotion-dev.json` (`status: promoted`, environment, promotion run) + job summary |

Run artefacts (`actions/upload-artifact`) keep the records for 90 days: `artefact-<component>`, `artefact-manifest`,
`promotion-dev`. The job summary is the developer/agent feedback; the registry digest is the durable identifier.

## Local check

`scripts/ci-check.sh` runs `tests/pipeline` (gate "pipeline guards (NFR-091)"); the image build itself runs only in
GitHub CI.
