# NFR-026: availability monitoring exercise (MET-102)

> **This is a short monitoring exercise, not a measured monthly availability result.** It lasted 8.5 minutes on a
> disposable local stack. It is never compared with the 99.5 % target, which is itself still **proposed, not
> approved** ([decision record](../decisions/nfr-026-availability-target.md)). No production month has been observed.

What it shows: the proposed method ([decision record](../decisions/nfr-026-availability-target.md), section 3)
detects failures, attributes them to the right SLI only, excludes a declared maintenance window, counts an
undeclared one, and labels the result as an exercise.

## How it was run

```bash
uv run tests/system/run_availability_exercise.py --no-build --out docs/testing/nfr-026-availability/exercise-1
```

- Runner: [tests/system/run_availability_exercise.py](../../tests/system/run_availability_exercise.py). Probe and
  calculation: [tests/system/availability.py](../../tests/system/availability.py).
- Stack: `deploy/compose/compose.yml` (NFR-096) under project `metro-nfr026-9c44a75f`, throw-away secrets, torn down
  with `down -v` at the end. Not dev, not prod.
- The probe ran in its own `python:3.13-slim-bookworm` container (pinned by digest) with host networking, reaching
  core-api (`127.0.0.1:8001`) and ticketing-api (`127.0.0.1:8000`) through their published ports. The validator token
  was mounted into that container as a file; nothing on the host read or printed it.
- Probe validator: a dedicated `Validator` row created for the run (`seed` in the results).
- **Exercise parameters differ from the proposal:** probe interval 5 s (proposal 60 s), maintenance notice 60 s
  (proposal 24 h). Timeout 5 s, as proposed.
- Base revision `b079736` with the MET-102 changes uncommitted (`git_dirty: true`).
- **Images:** this sandbox intercepts TLS, so `pip install` inside `docker build` failed. The images were built from a
  scratch export of `b079736` whose Dockerfiles only add the sandbox's CA certificate and point `SSL_CERT_FILE`,
  `PIP_CERT`, `REQUESTS_CA_BUNDLE` and `NODE_EXTRA_CA_CERTS` at it. That build copy was not committed. Application
  code is unchanged.

Evidence: [results.json](nfr-026-availability/exercise-1/results.json) (method, timeline, per-SLI reports, checks),
[samples.jsonl](nfr-026-availability/exercise-1/samples.jsonl) (204 raw probe results).

## Timeline and results (2026-12-10, UTC)

| Time | +s | Event |
| --- | --- | --- |
| 16:06:08.6 | 0 | probe started; maintenance window declared for **validation**, 16:08:38.6 to 16:09:38.6 |
| 16:08:38.6 | 150 | maintenance: `ticketing-api` stopped |
| 16:09:28.6 / 16:09:34.5 | 200 / 206 | started / ready |
| 16:10:38.6 | 270 | **unplanned:** `core-db` stopped |
| 16:11:38.6 / 16:11:40.0 | 330 / 331 | started / core-api ready |
| 16:12:38.6 | 390 | **unplanned:** `ticketing-api` stopped, no declaration |
| 16:13:08.6 / 16:13:15.8 | 420 / 427 | started / ready |
| 16:14:38.6 | 510 | window end |

| SLI | Slots (5 s) | Good | Bad | Excluded | Unobserved | Availability (exercise) | Coverage | Bad period |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| consultation | 102 | 89 | 13 | 0 | 0 | 87.25 % | 100 % | 16:10:38.6 to 16:11:43.6 (65 s), all `http_500` |
| validation | 102 | 82 | 8 | 12 (60 s) | 0 | 91.11 % | 100 % | 16:12:38.6 to 16:13:18.6 (40 s), all `no_response` |

The percentages reflect deliberately injected outages in an 8.5-minute window. They say nothing about monthly
availability. Both reports carry `kind: exercise`, `verdict: not_assessed`.

Checks (9/9 pass):
1. both SLIs labelled `exercise` / `not_assessed`;
2. coverage at least 95 % for each SLI (100 %);
3. every consultation bad period overlaps the core-db outage;
4. the two ticketing-api stops cost consultation nothing;
5. the declared validation maintenance excluded exactly 12 slots (60 s);
6. the undeclared ticketing-api stop is counted and is validation's only bad period;
7. the core-db outage costs validation nothing (no synchronous dependency on core, principle 4);
8. the first failed consultation probe came 0.33 s after `core-db` was stopped (limit: interval + timeout = 10 s);
9. no probe-side faults (no `probe_invalid_*`).

During the planned window, the validation probes failed with `no_response` (in `samples.jsonl`). They were excluded,
not hidden.

## Findings and limitations

- **Not a monthly result.** No calendar month in any environment has been observed. Production (MET-143, MET-189)
  is not in place, and the probe is not deployed anywhere permanent.
- **Target not confirmed.** The team decisions in section 7 of the decision record are open.
- With `core-db` stopped, `GET /api/core/v1/lines` answered `500`, not `503 DEPENDENCY_UNAVAILABLE` (conventions.md).
  It was counted as BAD either way. This is the same pattern NFR-072 recorded for ticketing; no service code was
  changed here.
- Recovery after the database came back took 5 s beyond the outage (bad until 16:11:43.6, core-api ready at
  16:11:40.0 plus one slot).
- Exercise interval 5 s and notice 60 s instead of the proposed 60 s and 24 h, to fit the exercise in minutes.
- Images built with an added CA (above). Local Docker on one machine, so the probe path is not the production
  ingress.
