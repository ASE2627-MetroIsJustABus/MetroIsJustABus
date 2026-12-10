# NFR-026: availability monitoring exercise (MET-102)

> **This is a short monitoring exercise, not a measured monthly availability result.** Each run lasted 8.5 minutes
> on a disposable local stack. It is never compared with the 99.5 % target, which is itself still **proposed, not
> approved** ([decision record](../decisions/nfr-026-availability-target.md)). No production month has been observed.

What it shows: the proposed method ([decision record](../decisions/nfr-026-availability-target.md), section 3)
detects failures, attributes them to the right SLI only, excludes a declared maintenance window, counts an
undeclared one, and labels the result as an exercise.

## Runs

| Run | Revision | Result | Status |
| --- | --- | --- | --- |
| [exercise-2](nfr-026-availability/exercise-2/results.json) | `ae7febf` (last code change in PR #140; later commits change only docs and evidence) | 9/9 pass | **current**: covers the malformed-response fix (`f49f66d`, `ae7febf`) |
| [exercise-1](nfr-026-availability/exercise-1/results.json) | `b079736` + uncommitted MET-102 changes | 9/9 pass | superseded: predates that fix; kept as history |

The sections below describe **exercise-2**. Exercise-1 differed only in revision, image build (below) and timings;
its outcome was the same (consultation 87.25 %, validation 91.11 %, 9/9 checks).

## How it was run

```bash
uv run tests/system/run_availability_exercise.py --out docs/testing/nfr-026-availability/exercise-2
```

- Runner: [tests/system/run_availability_exercise.py](../../tests/system/run_availability_exercise.py). Probe and
  calculation: [tests/system/availability.py](../../tests/system/availability.py).
- Stack: `deploy/compose/compose.yml` (NFR-096) under project `metro-nfr026-40312083`, throw-away secrets, torn down
  with `down -v` at the end. Not dev, not prod.
- The probe ran in its own `python:3.13-slim-bookworm` container (pinned by digest) with host networking, reaching
  core-api (`127.0.0.1:8001`) and ticketing-api (`127.0.0.1:8000`) through their published ports. The validator token
  was mounted into that container as a file; nothing on the host read or printed it.
- Probe validator: a dedicated `Validator` row created for the run (`seed` in the results).
- **Exercise parameters differ from the proposal:** probe interval 5 s (proposal 60 s), maintenance notice 60 s
  (proposal 24 h). Timeout 5 s, as proposed.
- Revision `ae7febf`, the last commit of PR #140 that changes code (later commits change only docs and
  evidence). `results.json` says `git_dirty: true` because the runner reads `git status` after creating its new
  evidence folder in the repository. The worktree was clean before the run, and after it the only untracked
  path was that new `exercise-2/` folder; no code was uncommitted.
- **Images:** built by the runner (`--build`) from the committed Dockerfiles, without changes. (Exercise-1 used
  `--no-build` with images from a scratch export of `b079736` that only added a TLS-interception CA certificate.)
- **Host workaround (SELinux):** the run host is Fedora with SELinux enforcing. Containers cannot read files labelled
  `user_tmp_t`/`user_home_t`, so `core-db` could not read its secret file and the probe container could not read
  `availability.py` or write to the evidence folder (two failed attempts, no evidence kept). For this run only, the
  secret folder was created under a `TMPDIR` labelled `container_file_t`, and `tests/system/availability.py` and
  this evidence folder were relabelled `container_file_t`, then restored with `restorecon -RF`. Labels only; no
  file content or code changed.

Evidence: [results.json](nfr-026-availability/exercise-2/results.json) (method, timeline, per-SLI reports, checks),
[samples.jsonl](nfr-026-availability/exercise-2/samples.jsonl) (204 raw probe results).

## Timeline and results (exercise-2, 2026-12-10, UTC)

| Time | +s | Event |
| --- | --- | --- |
| 19:53:57.6 | 0 | probe started; maintenance window declared for **validation**, 19:56:27.6 to 19:57:27.6 |
| 19:56:27.6 | 150 | maintenance: `ticketing-api` stopped |
| 19:57:17.6 / 19:57:24.2 | 200 / 207 | started / ready |
| 19:58:27.6 | 270 | **unplanned:** `core-db` stopped |
| 19:59:27.6 / 19:59:29.0 | 330 / 331 | started / core-api ready |
| 20:00:27.6 | 390 | **unplanned:** `ticketing-api` stopped, no declaration |
| 20:00:57.6 / 20:01:04.0 | 420 / 426 | started / ready |
| 20:02:27.6 | 510 | window end |

| SLI | Slots (5 s) | Good | Bad | Excluded | Unobserved | Availability (exercise) | Coverage | Bad period |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| consultation | 102 | 89 | 13 | 0 | 0 | 87.25 % | 100 % | 19:58:27.6 to 19:59:32.6 (65 s), all `http_500` |
| validation | 102 | 83 | 7 | 12 (60 s) | 0 | 92.22 % | 100 % | 20:00:27.6 to 20:01:02.6 (35 s), all `no_response` |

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
8. the first failed consultation probe came 0.38 s after `core-db` was stopped (limit: interval + timeout = 10 s);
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
- Recovery after the database came back took 5 s beyond the outage (bad until 19:59:32.6, core-api ready at
  19:59:29.0 plus one slot).
- Exercise interval 5 s and notice 60 s instead of the proposed 60 s and 24 h, to fit the exercise in minutes.
- Local Docker on one machine (with the SELinux label workaround above), so the probe path is not the production
  ingress.
- The runner's `git_dirty` flag is always true when `--out` is inside the repository (see above). Not changed in
  this PR, so the recorded run matches the committed runner.
