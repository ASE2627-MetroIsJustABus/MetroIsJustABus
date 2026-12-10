# NFR-094: source version → artefact → deployed version

NFR-094 (Must): "Traceability shall exist between source version, generated artifact and deployed version."

- **Ticket:** MET-142, 2026-12-10, base `e4be531`.
- **Spec:** [`.ai/sdd/specs/version-traceability/`](../../.ai/sdd/specs/version-traceability/).
- **Evidence:** [`nfr-094-version-trace/`](nfr-094-version-trace/) holds `live-check.json`,
  `deployment-record.json` and `deployment-record.md`.

## The chain

| Link | Where it is recorded | How to read it |
|---|---|---|
| **1. Source commit** | git | `git log -1 <sha>` |
| **2. CI run** | GitHub Actions `CI` on push to `main` | run id = `github.run_id`; URL `https://github.com/<repo>/actions/runs/<id>` |
| **3. Artefact** | `build-images` pushes `ghcr.io/<repo>/<name>:<sha>`. OCI labels: `revision`, `version`, `source`. Build args baked into the image: `GIT_SHA`, `BUILD_RUN_ID`, `BUILD_TIME`, `IMAGE_REF`. The registry digest goes into the artefact manifest (NFR-091). | `docker image inspect …`; the `artefact-manifest` workflow artifact |
| **4. Deployment** | `deploy-dev` runs `docker stack deploy` with `TAG=<sha>`. Its final step, **Record deployment (NFR-094)** (`if: always()`), runs `scripts/deploy/record-deployment.sh`. `deploy-prod` (`promote-prod.yml`) does the same for production. | workflow artifacts `deployment-record-dev` and `deployment-record-prod` (`deployment-record.json`, `.md`) and the job summaries |
| **5. Running version** | each service answers it itself | `GET /health/version` (core-backend, ticketing-service, notification-service, occupancy-service, payment-sim); `GET /version.json` (web); `build_info{…} 1` on `/metrics` (core, ticketing, notification, payment-sim) |
| **Reconcile** | `scripts/deploy/whats-running.sh`; in production also a `deploy-prod` step with `--expect <promoted sha>` | per service: digest → revision label → `/health/version` revision → commit subject → CI run URL; mismatches flagged (exit 2), and in production they fail the job |

### `/health/version`

Public, like `/health/live`. Example from the live check:

```json
{"service": "ticketing-service", "revision": "e4be531219514b7c4c62c5d503279508fb9899f3", "runId": "unknown",
 "builtAt": "2026-12-10T03:00:15Z", "image": "unknown"}
```

- **Field formats:**
  - `revision`: 7–40 hex characters;
  - `runId`: digits;
  - `builtAt`: ISO 8601 UTC;
  - `image`: a Docker image reference.

  Anything else, including a missing value in a local build, is reported as `unknown`. A mistaken build arg therefore
  cannot expose free text: a unit test sets `password=…`, `ghp_…` and `https://user:secret@…` and gets `unknown`.
- **web:** the same shape at `/version.json`, written at build time. Its image-reference check is simpler (a shell
  `grep -E` in the build stage).
- **Inventories:** the NFR-050 endpoint inventories list `health/version` as public, with the reason "build identity
  only".

### The deployment record

For every service in the stack:
- service name and whether it is running;
- configured image reference (the deployed tag);
- local image id and registry digest;
- OCI `revision` and `source` labels;
- the `/health/version` answer (or `null` for roles without HTTP: relays, consumers, databases, broker).

For the deployment as a whole: environment, CI run id and URL, and the UTC timestamp.

Only image metadata and the public version endpoints are read; no secret is read.

### Production (`promote-prod.yml`, MET-142 criterion 3)

`deploy-prod` deploys the image digests dev runs (MET-141). After "Smoke check prod through the published ports" it
runs three NFR-094 steps:

1. **Reconcile running production version with the promoted commit:**
   `whats-running.sh --stack metro --expect "$TAG"` (`TAG` = the promoted commit). Every application service must
   run that commit by its image label and by its own `/health/version`. Any mismatch exits 2 and fails the job. The
   table goes to the job summary.
2. **Record deployment** (`if: always()`): `record-deployment.sh --stack metro --environment prod`, with this
   promotion run's id and URL. The CI run that built each image is the `runId` in its `/health/version` answer.
3. **Keep deployment record** (`if: always()`): workflow artifact `deployment-record-prod`, kept 90 days.

## Live check

`uv run tests/system/run_version_trace.py --out docs/testing/nfr-094-version-trace --stack-evidence <tmp>/met83.json`
ran on a disposable MET-83 Compose stack on 2026-12-10, not the dev VM.

The runner calls `run_distributed_architecture.demonstrate(on_stack=...)`, which is unchanged: it builds the stack,
starts it and runs the NFR-001 journey. Then, on the healthy stack:
1. rebuild the application images with `GIT_SHA=$(git rev-parse HEAD)` and `BUILD_TIME`, and recreate every role;
2. check each version endpoint;
3. reconcile with `whats-running.sh --expect <sha>`;
4. record with `record-deployment.sh`;
5. **drill:** rebuild payment-sim with a different revision and reconcile again.

**Result: 8 of 8 checks passed.**

| Check | Result |
|---|---|
| core-api, ticketing-api, notification-api, payment-sim `/health/version` = `e4be531…` | pass (4/4) |
| web `/version.json` = `e4be531…` | pass |
| `whats-running.sh --expect e4be531…`: 12 services; label and `/health/version` agree on all 5 HTTP roles; relays and consumers checked by label; databases and broker listed without a revision | pass: "OK: 1 revision(s)" |
| `record-deployment.sh`: 12 services, `/health/version` recorded for all 5 HTTP roles | pass |
| Drill: payment-sim on revision `000…0` | pass: exit 2, "payment-sim: running 000…, expected e4be531…" and "services run 2 different revisions" |

**Attempts:**
1. The first run failed in my web Dockerfile: the `version.json` step ran as the nginx image's uid 101, which cannot
   write to the web root. I moved it to the Node build stage.
2. The second run found a defect in my scripts: the JSON pattern did not allow the space Django writes after `:`. So
   only web's answer was read, and the reconcile passed without comparing the Python services' reported revisions.
   Fixed (whitespace allowed), and the evidence comes from the third run.

The snapshot built from the working tree has uncommitted MET-142 changes on top of `e4be531` (`git_dirty: true` in
`live-check.json`). In CI the revision is the exact pushed commit.

## Showing it in the demo video

On the dev VM, in a checkout of the deployed commit, after a `main` push has deployed. Read-only.

1. **What runs, and does it agree:**

   ```bash
   bash scripts/deploy/whats-running.sh --stack metro --expect "$(git rev-parse HEAD)"
   ```

2. **One service tells its own build:**

   ```bash
   curl -s http://localhost:8000/health/version
   ```

   Use the published port of a service on the VM. Inside the stack:

   ```bash
   docker exec "$(docker ps -q -f label=com.docker.swarm.service.name=metro_ticketing-service | head -1)" python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health/version').read().decode())"
   ```

3. **The web app's build:**

   ```bash
   curl -s http://<vm>/version.json
   ```

4. **The image behind it:**

   ```bash
   docker image inspect ghcr.io/<repo>/ticketing-service:<sha> --format '{{index .Config.Labels "org.opencontainers.image.revision"}} {{.RepoDigests}}'
   ```

5. **The commit:**

   ```bash
   git log -1 --format='%H %s' <sha>
   ```

6. **The CI run:** open `https://github.com/<repo>/actions/runs/<runId>` (the `runId` comes from step 2). In that
   run, show the `artefact-manifest` and `deployment-record-dev` artifacts and the "Deployment record" table in the
   `Deploy to dev` job summary.
7. **Production:** in the `Promote to production` run of the same commit, show the "What is running in production"
   and "Deployment record" tables in the `Deploy to production` job summary and the `deployment-record-prod`
   artifact. On the prod VM, step 1 with `--expect <sha>` gives the same answer.

## Tests

`@pytest.mark.req("NFR-094")`:

| Component | File | Tests |
|---|---|---|
| metro_common | `packages/metro_common/tests/test_build_info.py` | 12: unknown by default; accepted formats (GHCR, local, digest references); 8 rejected malformed or secret-like values |
| core-backend | `apps/core-backend/common/tests/test_nfr094_version.py` | 5: fields and `unknown` outside CI; build values reported; secret-like values not echoed; existing `/health/live` unchanged; `build_info` gauge |
| ticketing-service | `apps/ticketing-service/common/tests/test_nfr094_version.py` | 5 (as core) |
| notification-service | `apps/notification-service/common/tests/test_nfr094_version.py` | 5 (as core) |
| payment-sim | `simulators/payment-sim/payments/tests/test_nfr094_version.py` | 5 (as core) |
| occupancy-service | `apps/occupancy-service/common/tests/test_nfr094_version.py` | 4 (no `/metrics` in occupancy) |

The NFR-050 inventories in all five services now list `health/version`.

`tests/pipeline/test_nfr094_version_trace.py` (12, no VM needed) checks the workflows: build args and revision label
in `build-images`; record and artifact in `deploy-dev`; in `deploy-prod` the reconcile step after the smoke check with
`--expect "$TAG"` and its exit status kept, plus the record and artifact with `if: always()`. It also runs
`whats-running.sh` and `record-deployment.sh` against a stand-in `docker` on PATH that answers like a Swarm stack:
agreement (exit 0); another commit than expected, two revisions across services, label ≠ `/health/version`, and a
revision `unknown` (exit 2 each); a missing target (exit 1); the record's JSON, Markdown summary and a service with no
running container.

## Limitations

- **No production deployment record exists yet.** The production steps above run on the next promotion after
  merge; until then they are checked only by `tests/pipeline/test_nfr094_version_trace.py`, which uses a stand-in
  `docker`, not the prod VM.
- **Registry digests exist only for images CI pushes on `main`.** PR builds are not pushed. Local builds have a
  digest only in the local image store; under Docker Desktop's containerd store they do, as in the live check. Their
  `runId` and `image` are `unknown`.
- **Not exercised on the dev VM:**
  - the Swarm lookup (`--stack`) and the `deploy-dev` record step run there only after this change is merged;
  - the live check used Compose (`--project`);
  - the MET-103 dind smoke check exercised the same label-based Swarm lookup in another script.
- **occupancy-service was not in the live check,** because the MET-83 stack has no occupancy. Its `/health/version`
  is covered by unit tests, and the image gets the same build args in CI.
- **Worker roles** (relays, consumers) have no HTTP server, so they are traced by their image label only; they share
  the API image of their service.
- **`builtAt` is the time of the build step,** not of the commit. Two images of one commit built in different runs
  have different `runId` and `builtAt` but the same revision.
- **The commit subject needs a checkout:** `whats-running.sh` shows it only when run inside a git checkout that has
  the commit.
