# NFR-044 — Review and evidence

Issue: [MET-112](https://linear.app/metroisjustabus-ase/issue/MET-112). Base: `f8cebb5` (2026-12-09).
Status: implemented on branch `claude/sweet-ritchie-djvash`; human review and acceptance pending. No Linear status was
changed by this work. MET-144 (containerisation, "blocked by") was In Review at the base; the images this work uses
exist on `main`.

## Acceptance evidence

| MET-112 criterion | Evidence | Status |
|---|---|---|
| Stateless components can run with multiple instances using the documented deployment configuration | `deploy/stack/dev.yml` `replicas: ${API_REPLICAS:-1}` (rendered 1 and 2 with `docker stack config`); post-deploy check probes every replica; procedure in [docs/testing/nfr-044-horizontal-scaling.md](../../../docs/testing/nfr-044-horizontal-scaling.md) | Configuration done; **no Swarm deployment with 2 replicas run** (limitation 1) |
| Routing across instances without instance-local authoritative state or broken correctness | [results.json](../../../docs/testing/nfr-044-horizontal-scaling/results.json), steps 2–6: every instance served routed requests; tokens and logout valid across instances; one purchase, ticket and charge for one key sent to two instances; one accepted validation out of six concurrent ones; no failed request and no lost state when an instance stopped | Passed on the disposable Compose stack, 2026-12-09 |
| Link implementation, tests or review results, deployment evidence (NFR-087) | This file, [design.md](design.md), `tests/infra/test_horizontal_scaling.py` (`req("NFR-044")`), the runner and its results | Linked; deployment evidence pending (limitation 1) |
| Record observed results and unresolved limitations | Evidence page, sections "Demonstration" and "Limitations" | Recorded |

## Checks run (2026-12-09)

| Check | Result |
|---|---|
| `uv run tests/system/run_horizontal_scaling.py --out docs/testing/nfr-044-horizontal-scaling` | passed |
| `tests/infra/test_horizontal_scaling.py` and `tests/infra/test_dind_exercise.py` | see the pull request description for the run of the committed state |
| `docker stack config -c deploy/stack/dev.yml` with `API_REPLICAS` unset and `=2` | 1 replica everywhere; 2 for the four APIs and web only |
| `bash scripts/ci-check.sh` | see the pull request description |

## Open points for the team

1. Approve or change the scope in [tasks.md](tasks.md) (stateless HTTP roles only, no target).
2. Decide whether core, notification and occupancy migrations move to a deploy job before anyone runs
   `API_REPLICAS>1` (evidence step 7).
3. Run `uv run scripts/infra/dind_exercise.py --api-replicas 2 --out <new file>` on a machine with registry access,
   or deploy dev with `API_REPLICAS=2`, to close limitation 1.
4. Per-replica metrics scraping before several replicas are used where NFR-071 dashboards matter.
