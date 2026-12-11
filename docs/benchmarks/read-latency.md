# Read Latency Benchmark (NFR-040)

- **Requirement:** NFR-040 ("Read requests for lines, stops, schedules and departures shall respond in under 500 ms for
  the 95th percentile under nominal load (proposed value, to be confirmed after the first performance test).")
- **Priority:** S — Should
- **Linear Issue:** [MET-108](https://linear.app/metroisjustabus-ase/issue/MET-108)
- **Components:** `apps/core-backend` (read routes), `tests/system/run_read_latency.py` (generator)
- **Related decisions:** [A-10](../../.ai/steering/decisions/A-10-network-size-and-performance-load.md) (dataset and
  offered load, [profile](a10-profile.json)); D-07 / OQ-01 (no trip crossing midnight); OQ-06 (thresholds unresolved).
  Tasks PL-R01 to PL-R03 in [performance-load/tasks.md](../../.ai/sdd/specs/performance-load/tasks.md).

---

## 1. Nominal load (A-10 baseline)

| Read operation | Route | Offered rate |
|---|---|---|
| lines | `GET /api/core/v1/lines` (default page, 50) | 4 /s |
| stops | `GET /api/core/v1/stops` (default page, 50) | 4 /s |
| schedule | `GET /api/core/v1/lines/{id}/schedule?serviceDate=<today>` | 6 /s |
| departures | `GET /api/core/v1/stops/{id}/departures?serviceDate=<today>&fromTime=<run start, local>` | 6 /s |
| **Total** | | **20 reads/s** |

**Arrivals:** open-model offered arrivals, independent of responses. Fractional rates are scheduled by accumulated
arrivals, and line and stop ids are drawn uniformly (seed 163).

**Phases** (the A-10 baseline; drain offers no reads):

| Phase | Duration | Rate multiplier | Planned reads |
|---|---|---|---|
| warm-up | 120 s | 0.5× | 1,200 |
| ramp | 120 s | 0.5× → 1× | 1,800 |
| steady | 600 s | 1× | 12,000 |

**Only the steady phase decides the verdict.**

**Dataset** (A-10, built through core's staff API): 20 lines, 200 stops (100 exclusive, 100 shared on 3 lines each),
one 20-stop pattern per line, a weekday and a weekend variant per line, 1,980 trip templates and 39,600 stop times.
- **Trips:** 60 weekday trips every 18 min and 40 weekend trips every 27 min from 06:00, with 1-minute stop offsets.
- **Calendar:** valid 2026-11-09 to 2027-02-07.
- **Excluded:** each line's last weekday trip (23:42, reaching its 20th stop at 00:01) is **not created**: D-07, no
  trip crossing midnight while OQ-01 is open. That is 20 of A-10's 2,000.
- **Read in the container:** pattern-stop ids, because no API returns them.

## 2. Method and timing points

- **Command:** `uv run tests/system/run_read_latency.py --evidence <new.json>`. It builds the images from an isolated
  source snapshot, starts a task-owned Compose project from `tests/system/distributed-architecture.compose.yml`, seeds
  the dataset and runs the load. The project and volumes are removed afterwards (cleanup exit 0).
- **Measured interval:** `time.perf_counter()` from just before `urlopen()` until the whole response body is read.
  Anonymous GET; HTTP 200 only (errors are counted separately).
- **Path:** directly to core-api's published port on `127.0.0.1` (Docker Desktop port forwarding). The web nginx hop
  is **not** included.
- **Generator:** a thread pool of 64 workers. A request's own wall time starts when it is sent; any wait for a free
  worker is recorded separately as start delay.
- **Statistic:** nearest-rank percentiles of the raw samples (`tests/system/latency_stats.py`, unit-tested in
  `tests/system/tests/test_nfr040_latency_stats.py`); no averages.

## 3. Environment

| Item | Value |
|---|---|
| Source revision | `d851f5b5625d` (plus this change's uncommitted runner files) |
| Host | Windows 11 (10.0.26300), Intel 64 Family 6 Model 154, 20 logical CPUs, 23.7 GiB RAM, Python 3.13.14 |
| Docker | Docker Desktop 29.9.3; VM with 20 CPUs and 11.5 GiB |
| core-api | `gunicorn … --workers 2` (image default command); no container CPU or memory limits; image `sha256:98c33d32…` |
| Co-location | generator, core-api, PostgreSQL and the rest of the stack on one host |
| Run | 2026-12-11; load started 12:10:44 local (Lisbon), stack 12:07–12:33 UTC |

Image ids of every container are in the evidence.

## 4. Observed results (2026-12-11)

Evidence: [read-latency/run-2026-12-11.json](read-latency/run-2026-12-11.json) (gitleaks clean). Every request returned
200; there were no errors.

| Endpoint | Phase | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| lines | warm-up (10/s total) | 240 | 136 ms | 412 ms | 477 ms | 520 ms |
| stops | warm-up | 240 | 137 ms | 422 ms | 492 ms | 588 ms |
| schedule | warm-up | 360 | 300 ms | 543 ms | 731 ms | 881 ms |
| departures | warm-up | 360 | 378 ms | 741 ms | 807 ms | 882 ms |
| lines | **steady (20/s offered)** | 2,400 | 5,619 ms | **6,272 ms** | 6,538 ms | 6,900 ms |
| stops | steady | 2,400 | 5,493 ms | **6,135 ms** | 6,400 ms | 6,895 ms |
| schedule | steady | 3,600 | 5,701 ms | **6,357 ms** | 6,635 ms | 7,121 ms |
| departures | steady | 3,600 | 5,806 ms | **6,526 ms** | 6,804 ms | 7,312 ms |

**What happened under nominal load:**
- **Throughput below the offer:** the planned 840 s of load took 1,351 s, about 11 completed reads/s against 20
  offered.
- **Generator saturated:** all 64 workers were busy; start delay p95 was 477 s, maximum 505 s, and 13,263 requests
  started more than 100 ms late.
- **Cause:** the two synchronous gunicorn workers of core-api serve one request each. At about 150–400 ms per request
  already at half load, they cannot sustain 20 reads/s, so requests queue inside the server; that queueing is part of
  the measured wall times.
- **The generator was not the limit:** 18.5 CPU-seconds over the run, and the host about 19 % busy on average.

## 5. Verdict per endpoint

| Endpoint | Steady p95 | vs 500 ms |
|---|---|---|
| lines | 6,272 ms | misses |
| stops | 6,135 ms | misses |
| schedule | 6,357 ms | misses |
| departures | 6,526 ms | misses |

**Neither "target confirmed" nor "revise to X".**

**The finding is a capacity shortfall, not a wrong target.** As configured (2 gunicorn workers, single replica, this
host), core cannot sustain the A-10 nominal read rate, so latency grows with queueing until the generator's in-flight
limit caps it.

**Raising the target to about 6.5 s would only describe that queue.** By A-10, a run that cannot sustain the offered
profile is inconclusive for a latency claim.

**Even at half the nominal rate**, two of the four endpoints (schedule 543 ms, departures 741 ms) are above 500 ms at
p95. The read path itself is slow at this dataset size, independent of queueing.

**Recommendation:** keep 500 ms p95 as the proposed target (OQ-06 stays open). Treat core read capacity as a finding:
- worker count and type;
- the cost of the schedule and departures queries at 1,980 trips;
- the latency added by Docker Desktop port forwarding.

Then repeat this run on the authorised environment (OQ-02) before deciding.

## 6. Limitations

- **One run, one laptop:** Windows Docker Desktop, with the generator co-located with core and PostgreSQL. It shows
  this environment only, not dev-VM or production capacity.
- **Compose, not Swarm:** no web nginx hop, no TLS, single replica, default gunicorn settings.
- **Generator bounded at 64 in-flight requests.** Under saturation that bound, not the offered schedule, set the
  achieved rate.
- **Partial dataset:** reads only (no validations, purchases or changes at the same time). 20 overnight trips omitted
  (D-07). Only the first page of `/lines` and `/stops`.
- **No server-side timings were captured,** so queueing and service time are not separated in the measurement.
- **Not in CI.**
