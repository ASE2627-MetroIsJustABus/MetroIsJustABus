# Tasks — Containerised components and supporting services (NFR-096, MET-144)

**Status:** Implemented for MET-144 on branch `MET-144-containerisation` at the issue owner's request of 2026-12-09
("do all changes necessary for this issue to be marked as solved"). The spec still needs team review before merge.

| ID | Task | Where | Covers | Done when |
|---|---|---|---|---|
| CZ-T1 | **Spec**: requirements, design, tasks. | `.ai/sdd/specs/containerisation/` | CZ-01..09 | Reviewed by the team. |
| CZ-T2 | **Guards first**: static tests for Dockerfiles, CI matrix and the environment definition. | `tests/deployment/` | CZ-01..08 | Written before the fixes; failed on the missing images, pass after them. |
| CZ-T3 | **Dockerfiles for validator-sim and disruption-sim** (multi-stage, non-root, pinned base, CLI entrypoint). | `simulators/*/Dockerfile` | CZ-01, CZ-02 | Images build; `--help` and a validation call run as containers. |
| CZ-T4 | **Pin the Python base image by digest** in the existing service Dockerfiles. | `apps/*/Dockerfile`, `simulators/payment-sim/Dockerfile` | CZ-02 | Guard passes. |
| CZ-T5 | **CI builds every image**: add validator-sim, disruption-sim and web (`runner`) to `build-images`. | `.github/workflows/ci.yml` | CZ-03 | Guard passes; images pushed on `main`. |
| CZ-T6 | **Environment definition** with every role, PostgreSQL ×4, RabbitMQ, Mailpit, networks, volumes, migration jobs and file secrets; credential bootstrap script. | `deploy/compose/` | CZ-04..08 | `docker compose config` valid; guards pass. |
| CZ-T7 | **Runtime verification** runner and CI job with uploaded evidence; static guard in `ci-check.sh`. | `tests/system/run_containerised_environment.py`, ci.yml, `scripts/ci-check.sh` | CZ-05..07, CZ-09 | All checks pass locally and in CI. |
| CZ-T8 | **Evidence**: observed results and limitations; AI evidence row. | `docs/testing/nfr-096-containerisation.md`, `docs/ai-evidence/log.csv` | NFR-087, NFR-110 | Recorded. |

Follow-ups outside this spec (see the evidence document, Limitations): run the dev Swarm stack's missing services
(RabbitMQ, occupancy-service, web, worker roles) — deployment work under NFR-097/MET-147.
