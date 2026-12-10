# Version traceability: design (NFR-094)

## The chain

commit SHA → CI run (`github.run_id`) → image `ghcr.io/<repo>/<name>:<sha>` with OCI labels and the same values
baked into the image environment → `deploy-dev` deploys `TAG=<sha>` → deployment record (image digest, label,
`/health/version`) → the running service answers `/health/version` with the same revision. Production repeats the
last two links: `promote-prod.yml` `deploy-prod` deploys the same digests with `TAG=<sha>`, then reconciles with
`whats-running.sh --expect "$TAG"` (a mismatch fails the job) and records the deployment (artifact
`deployment-record-prod`).

## Build values

| Build arg / env | Format accepted at run time | Source in CI |
|---|---|---|
| `GIT_SHA` → `revision` | 7–40 lowercase hex | `github.sha` |
| `BUILD_RUN_ID` → `runId` | 1–20 digits | `github.run_id` |
| `BUILD_TIME` → `builtAt` | `YYYY-MM-DDTHH:MM:SS[.fff]Z` | step output `date -u` |
| `IMAGE_REF` → `image` | lowercase image reference characters, ≤ 255 | `ghcr.io/<repo>/<name>:<sha>` |

Anything else is reported as `unknown`, so a mistaken build arg cannot expose free text. The `ARG`s are declared late
in the runner stage, so changing them does not invalidate the dependency layers.

`metro_common.build_info.build_identity(service, *, git_sha, build_run_id, build_time, image_ref)` implements this for
the four Django services that use `metro-common`; payment-sim has no `metro-common` dependency and keeps an identical
copy in `config/build_info.py`. It never reads the environment: each service reads the four variables through its
pydantic-settings object (`config/env.py`: `git_sha`, `build_run_id`, `build_time`, `image_ref`) and passes them in
(conventions.md, Code). payment-sim copies them into the Django setting `BUILD_IDENTITY`, because its settings object
has required secret paths and `contracts/generate_openapi.py` imports its URLconf without them.
`/health/version` is a plain Django view next to `live`/`ready`; `build_info` is a scrape-time collector in each
service's `SERVICE_REGISTRY` (multiprocess-safe: computed per scrape, not stored per worker). occupancy-service has no
`/metrics`, so only `/health/version`.

## Scripts

`scripts/deploy/lib-runtime.sh` finds containers by label (Swarm stack: `com.docker.swarm.service.name`; Compose
project: `com.docker.compose.project/service`), reads the image reference, local image id, repo digests and the OCI
revision label, and asks the container for its version (`python` → `http://localhost:8000/health/version`;
otherwise `wget` → `http://127.0.0.1:8080/version.json`). No secret is read: only image metadata and the public
version endpoint. `record-deployment.sh` writes JSON and Markdown; `whats-running.sh` prints a table and exits 2 on a
mismatch.
