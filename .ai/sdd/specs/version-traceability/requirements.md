# Version traceability: requirements (NFR-094)

NFR-094 (Must): "Traceability shall exist between source version, generated artifact and deployed version."
Linear: [MET-142](https://linear.app/metroisjustabus-ase/issue/MET-142).

| ID | Requirement | Acceptance |
|---|---|---|
| VT-01 | Every service image carries its source revision, CI run id, build time and image reference, given at build time (default `unknown` for local builds) | Dockerfile `ARG`/`ENV` `GIT_SHA`, `BUILD_RUN_ID`, `BUILD_TIME`, `IMAGE_REF`; `LABEL org.opencontainers.image.revision` from `GIT_SHA`; CI passes the build args |
| VT-02 | A running service tells which build it is | `GET /health/version` on core-backend, ticketing-service, notification-service, occupancy-service and payment-sim returns `{"service","revision","runId","builtAt","image"}`; public like `/health/live`; values that do not match the expected format are reported as `unknown` (no secret or free text can leak) |
| VT-03 | Metrics carry the build | Where `/metrics` exists, a constant gauge `build_info{service,revision,run_id,built_at,image} 1` |
| VT-04 | The web app tells which build it is | nginx serves `/version.json` with the same shape (`service` = `web`), generated at build |
| VT-05 | Every deployment leaves a record | `scripts/deploy/record-deployment.sh`: per service the name, image reference, image digest, OCI revision label, run id and URL, environment, timestamp and the `/health/version` answer; JSON plus Markdown; called by `deploy-dev` (`if: always()`), uploaded as an artifact and written to the job summary |
| VT-06 | The running state can be reconciled | `scripts/deploy/whats-running.sh` lists service → image digest → revision label → commit subject → CI run URL and flags mismatches (different revisions across services; label revision ≠ `/health/version` revision) |
| VT-07 | The running production version is reconciled with the promoted commit | `promote-prod.yml` `deploy-prod`, after the smoke check: `whats-running.sh --stack metro --expect "$TAG"` fails the job on any mismatch and is written to the job summary; `record-deployment.sh --environment prod` runs with `if: always()` and is uploaded as artifact `deployment-record-prod` |

Existing health endpoints are unchanged.
