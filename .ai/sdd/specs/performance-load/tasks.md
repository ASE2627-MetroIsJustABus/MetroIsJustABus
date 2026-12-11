# MET-163 / A-10 approved follow-through tasks

Authorisation: the human requester approved the proposed dataset and offered-load profile in this chat on 2026-12-08. Personal name/handle is unknown. Approval excludes latency/error thresholds, real-world demand and performance compliance.

1. Record this limited approval and retain unresolved targets and machine prerequisites.
2. Add one authoritative dataset/load manifest and focused consistency checks; no load generator or performance assertions.
3. Link assumption, requirements, design, test planning, DATA-01 and delivery evidence to the decision/profile.
4. Run focused checks and `bash scripts/ci-check.sh`; record actual results and blockers.

These tasks do not authorise changing functional rules, deployment, existing tests or acceptance thresholds, or running sustained load.

---

# MET-111 / NFR-043 proposed tasks (not approved)

**Status:** proposed, 2026-12-09. Written with an AI assistant from [requirements.md](requirements.md) and [design.md](design.md). **Do not start until a human records approval here** (AGENTS.md: no code without approved tasks). MET-111 itself delivered only this specification. No code, no generator and no load run.

Every commit carries `Req: NFR-043` (plus the requirement IDs it touches). Tests carry `@pytest.mark.req("NFR-043")`.

## Prerequisites

| ID | Prerequisite | Owner | State on 2026-12-09 |
|---|---|---|---|
| PL-P01 | A-01 decision on the 00:01 overnight arrival (OQ-01) | Core backend | Open |
| PL-P02 | Benchmark environment chosen, sized and authorised (OQ-02) | Team | Open |
| PL-P03 | Settle-period bound (OQ-03) and inconclusive tolerance (OQ-04) confirmed | Team | Open |
| PL-P04 | MET-179 (E2E-02) and MET-180 (E2E-03), or an explicit waiver (OQ-05) | Ticketing | Partial / Planned |
| PL-P05 | Owner-native seed commands that accept the A-10 dataset in each service | Each service owner | Not started |

## Implementation tasks

| ID | Task | Req | Depends on | Done when |
|---|---|---|---|---|
| PL-T01 | Reconciler with read-only checks INV-01 to INV-12 and the benchmark-environment guard | PL-REQ-04, 08 | — | Self-test PL-V01 and guard test PL-V02 pass with no load |
| PL-T02 | Ticket draw allocator and profile arrival expansion | PL-REQ-01, 03 | — | PL-V03 passes |
| PL-T03 | Dataset seeder (non-timetable parts first; timetable after PL-P01) | PL-REQ-08 | PL-P01, PL-P05 | Seeds an isolated stack; manifest and digest are reproducible from seed 163 |
| PL-T04 | k6 scenario with ledger output, same-key retries and phase/outcome tags | PL-REQ-01, 02, 05 | PL-T02 | Smoke run at 0.1× on a local stack writes a complete ledger |
| PL-T05 | Backlog sampler | PL-REQ-06 | — | Produces a series on a local stack |
| PL-T06 | Report writer with the verdict rules (correctness, conclusive/inconclusive, "no threshold approved") | PL-REQ-07, 09 | PL-T01, PL-T04, PL-T05 | Generates a report from a smoke run |

## Validation tasks

| ID | Task | Covers | Done when |
|---|---|---|---|
| PL-V01 | Reconciler self-test: synthetic stores with one injected violation per invariant | AC-06 | Each injected violation is reported, and only that one; `unit` marker, runs in CI |
| PL-V02 | Guard test: reconciler and seeder refuse unmarked targets | AC-05 | Pass in CI |
| PL-V03 | Allocator test: no draw reused; mix and arrivals per phase match `a10-profile.json` | PL-REQ-01, 03 | Pass in CI |
| PL-V04 | Baseline run on the authorised environment, then reconciliation | AC-01, AC-04 | Report committed under `docs/benchmarks/runs/` |
| PL-V05 | Peak run on the authorised environment, then reconciliation | AC-01 to AC-04 | Report committed. MET-111 can close only with every INV difference = 0 and a conclusive run, or with the failures filed as bugs |

## Blocked or deferred

| Item | Blocked by |
|---|---|
| Any latency, error-budget or recovery pass claim | A-10 unresolved acceptance (OQ-06) |
| Timetable dataset | OQ-01 |
| Any run (PL-V04, PL-V05) | OQ-02, PL-P05 |
| Contention variant (several validators on one ticket at peak rate) | Not in A-10. Follow-up after PL-V05 if the team wants it |

## First read-latency benchmark (NFR-040, MET-108)

The team asked for one local, throw-away read-only benchmark to confirm or revise the proposed 500 ms p95
(MET-108, 2026-12-11). That request authorises this local run for OQ-02. It does not close PL-V04: no validations,
purchases or changes, and no dev-VM environment.

| ID | Task | Requires | Done when |
|---|---|---|---|
| PL-R01 | `tests/system/latency_stats.py`: nearest-rank percentiles from the samples (no averages for the verdict); unit test `tests/system/tests/test_nfr040_latency_stats.py` | NFR-040 | Pass |
| PL-R02 | `tests/system/run_read_latency.py`: task-owned Compose stack via `demonstrate()`; A-10 network built through core's staff API (stops, lines, patterns, schedules and variants, trips, publish), with pattern-stop ids read in core's container because no API returns them; **no trip crossing midnight (D-07, OQ-01 open)**; A-10 baseline read rates and phases (warm-up, ramp, steady), open arrivals; client wall time per request on a monotonic clock | NFR-040, A-10 | One run; evidence JSON under `docs/benchmarks/read-latency/` |
| PL-R03 | `docs/benchmarks/read-latency.md`: nominal load, method, timing points, environment, per-endpoint results, verdict per endpoint, limitations; evidence row | NFR-040 | Written |
