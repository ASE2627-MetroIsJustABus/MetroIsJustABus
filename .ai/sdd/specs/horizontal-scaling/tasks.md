# Tasks — Horizontal scaling of stateless components (NFR-044, MET-112)

**Status:** Proposed and implemented on branch `claude/sweet-ritchie-djvash` at the requester's instruction to work on
MET-112 (2026-12-09). The scope below is the agent's proposal and needs team approval in the pull request review
before merge. No numeric target is set (principle 11).

| ID | Task | Where | Covers | Done when |
|---|---|---|---|---|
| HS-T1 | **Spec**: requirements, design (role table, migration behaviour), tasks. | `.ai/sdd/specs/horizontal-scaling/` | HS-01, HS-02 | Reviewed by the team. |
| HS-T2 | **Replica count as configuration** for the stateless HTTP roles, default 1. | `deploy/stack/dev.yml` | HS-03 | `docker stack config` renders 1 by default and 2 with `API_REPLICAS=2`. |
| HS-T3 | **Post-deploy readiness on every replica.** | `scripts/deploy/check-dev-environment.sh` | HS-04 | Script syntax check; reports one line per service with `k of n instances` when some fail. |
| HS-T4 | **`--api-replicas` option** for the Swarm (docker:dind) deploy exercise. | `scripts/infra/dind_exercise.py` | HS-03 | Option passes `API_REPLICAS` to the deploy step; existing NFR-097 guard tests pass. |
| HS-T5 | **System demonstration** with two instances per API. | `tests/system/run_horizontal_scaling.py` | HS-05, HS-06 | Run passes; results committed under `docs/testing/nfr-044-horizontal-scaling/`. |
| HS-T6 | **Evidence and limitations.** | `docs/testing/nfr-044-horizontal-scaling.md`, [review.md](review.md), traceability, AI log | NFR-087 | Observed results, deviations of the run environment and open limitations recorded. |

Not in these tasks: worker replicas, a replica or throughput target, production, autoscaling (requirements.md §3).
