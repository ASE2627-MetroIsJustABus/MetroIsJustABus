# MET-141: automated dev deployment and gated production promotion — requirements

Source: NFR-093 (Requirements Specification v0.2, section 3.10, priority M): "The pipeline shall deploy
automatically to the development environment, and to production behind validation gates."
Related: NFR-091 (versioned artefacts, MET-139), NFR-092 (validation before promotion, MET-140), NFR-094
(traceability), NFR-095 (separate environments and runner, MET-143), NFR-098 (deployment strategy, MET-146).

Human decisions for this work (MET-141 session, 2026-12-09):
- D-1: production is a **separate prod VM** with its own single-node Swarm and a self-hosted runner labelled
  `[self-hosted, prod]` (as `.ai/steering/tech-stack.md` states). Provisioning it is MET-143.
- D-2: **every push to `main`** that passes CI and the dev deployment becomes a production candidate; it waits on
  the protected GitHub environment `production` for a reviewer's approval.
- D-3: scope is spec and implementation on a branch for human review.

| ID | Requirement | Verified by |
|---|---|---|
| PP-1 | A push to `main` that passes every CI gate deploys to dev without human action. | `deploy-dev` has no approval in the path; test `test_dev_deploys_automatically_on_main_push` |
| PP-2 | After the dev deployment, an automatic gate confirms dev runs exactly the commit's images and answers through its published ports, and records the image digests. | `verify-dev` job; `promotion-check.sh record`/`smoke`; tests in `tests/pipeline` |
| PP-3 | Production deploys only a commit whose CI run on `main` (event `push`) completed with every required gate successful. The required gates are a versioned list that covers every CI job that runs on push. | `deploy/promotion-gates.yml`; `promotion_gate.py`; parametrised blocked-promotion tests |
| PP-4 | Production deployment also needs a human approval on the protected environment `production`. | `deploy-prod` declares `environment: production`; required reviewers are a GitHub setting (documented) |
| PP-5 | Production deploys the same images as dev (same SHA tag and same registry digest), never rebuilt. | `promotion-check.sh verify`; test that no build step exists in the promotion workflow |
| PP-6 | A failed gate blocks promotion visibly: the gate job fails with the list of failed or missing gates and production is not touched. | gate report and exit code; tests |
| PP-7 | The production deployment runs the same pre-checks, migration step, post-deploy health check and smoke check as dev, and fails when they fail (Swarm rolls back failed service updates). | `deploy-prod` steps |
| PP-8 | Pull-request code never runs in the privileged promotion workflow or on a self-hosted runner. | `if` on event `push` and same repository; test |
| PP-9 | Each promotion reports the commit, the source CI run and the image digests (source → artefact → deployment). | step summary of the gate and deploy jobs |

Out of scope (not decided here): prod VM provisioning, prod hostname/TLS/ingress (MET-143); replica counts and
rollout tuning (MET-146); system tests that run against the deployed dev environment (MET-140, `integration-dev` is
still commented out); release version tags (MET-139).
