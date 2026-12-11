# Deployment failure detection and recovery (MET-148 / NFR-100)

The dev and production jobs call `scripts/deploy/recover_release.py deploy` after the existing build/artefact/validation gates. A failed build never reaches deployment or promotion. A red deployment stays red even when its recovery succeeds; the JSON report and always-uploaded recovery artefact record the two outcomes separately. No message is sent to external recipients.

## Acceptance and state

The coordinator holds an atomic host/stack directory lock through image resolution, ticketing migration, stack update, bounded convergence, readiness, business/version smoke, and acceptance/recovery. Run all deployment/manual commands as the fixed environment runner user on that Swarm manager, using the same `DEPLOY_STATE_DIR` (default `$HOME/.metro-deploy/metro`). It is not a distributed lock for independent managers/state directories or arbitrary operator Docker commands. An abandoned `.release-lock` is a visible refusal; verify no deployment is active before manually clearing it. Never clear a live lock.

Only after all checks pass, `accepted-release.json` is atomically replaced with the Swarm-cluster/stack identity, revision and complete application ServiceSpecs (API, workers, web, payment-sim). Specs contain secret/config references, not their contents. Registry digest pins retain the SHA tag (`image:<sha>@sha256:<digest>`) for existing promotion/version tracing. Local-only content IDs are a fallback for isolated/single-node images and must remain available locally. Accepted images are never rebuilt during recovery.

`attempts/<id>.json` retains each candidate result. `--out` supplies the CI artefact path; Numbered `smoke-<n>.json` and `post-<n>.txt` files beside it preserve candidate and recovery check outcomes separately. Failed/paused/rolled-back updates and timeouts fail the candidate. A Running task alone does not pass: existing `check-dev-environment.sh post` and all GET-only `smoke_check.py` checks must pass. These cover readiness, version, consultation, ticket catalogue, JWKS and authentication rejection, not business writes or worker message delivery.

Older `rollback.sh` metadata is not imported as a verified release. After the first successful coordinated deployment, `rollback.sh record` becomes a guarded verification of the already accepted revision, so a delayed verify-dev job cannot replace newer acceptance. `rollback.sh rollback` delegates to guarded recovery. The legacy path remains available only before any new accepted record exists, with the same host lock.

## Recovery and commands

On failure after stack update starts, restore every accepted application ServiceSpec using Docker's version-checked service-update API through the current CLI context. Wait for any automatic per-service rollback to finish; check restored configuration, every role's image/convergence, readiness and old-revision smoke. Remove only new application roles bearing this attempt's ownership label. A foreign/replaced role or concurrent API version change fails safely rather than overwriting another owner. Explicit application role removal is refused until a compatible release plan is supplied.

Databases, RabbitMQ, persistent volumes and migrations are never rolled back. Existing per-service rolling/rollback settings are reused. The coordinator does not treat Swarm task rollback as whole-release recovery. Recovery failure returns nonzero and keeps the accepted record unchanged for diagnosis/manual retry.

```bash
# Normal dev candidate; REPO/TAG and existing environment prerequisites are supplied by CI.
RELEASE_PREPARE='bash scripts/deploy/run-ticketing-migrations.sh' \
  python3 scripts/deploy/recover_release.py deploy --stack metro --revision "$TAG" \
  --file deploy/stack/dev.yml --out /tmp/metro-recovery/result.json
# Production adds: --file deploy/stack/prod.override.yml, PROD_PUBLIC_HOST, ENV_LABEL=Prod.
# Manual retry on the same manager/runner user (never checks out/rebuilds old source):
python3 scripts/deploy/recover_release.py recover --stack metro --out /tmp/metro-recovery/manual.json
```

A fresh installation still needs the documented infrastructure/secrets/database bootstrap; the existing ticketing migration job requires the stack network/database. No order-flipping first-deploy branch was introduced. If no accepted record exists and the candidate fails, recovery is `no-accepted-release`; there is no invented previous good version. Registry access/image availability and retained Swarm secret/config objects are recovery prerequisites.

## Migration compatibility and operational limits

Every candidate migration must remain compatible with the accepted applications (expand before contract). Application rollback does not reverse data/schema changes. Existing startup migrations in core/notification/occupancy remain the MET-197 violation; payment-sim also migrates at start. The present migration audit found no DeleteModel/RemoveField/AlterField/RunSQL operations; the two RunPython operations install a core append-only trigger and backfill notification subscription history. That is not proof of arbitrary future migration compatibility. A destructive/incompatible candidate is a release blocker requiring an explicit plan; never undo it blindly or delete data.

A process/host crash can leave a lock and an incomplete attempt, requiring operator inspection; this is not host/storage disaster recovery. Preserve/back up manager state and accepted metadata as operational data. CI workflow cancellation is not a successful recovery signal. Dev/prod GitHub runs, registry recovery after cache eviction, and the complete real application stack have not been exercised by the synthetic local fixture. See [actual verification](../testing/nfr-100-deployment-recovery.md).
