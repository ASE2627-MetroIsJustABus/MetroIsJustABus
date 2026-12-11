# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5", "psutil>=5.9", "tzdata"]
# ///
"""NFR-040 (MET-108): read latency of lines, stops, schedules and departures under the A-10 nominal read load.

Run with: uv run tests/system/run_read_latency.py --evidence <new.json>

Reuses run_distributed_architecture.demonstrate(): a task-owned Docker Compose project, images built from an isolated
source snapshot, throw-away secrets, and `down --volumes` on success and on failure.

Dataset: the A-10 network (docs/benchmarks/a10-profile.json): 20 lines, 100 exclusive and 100 shared stops (each
shared stop on three lines), one 20-stop pattern per line, a weekday and a weekend variant, 60 weekday and 40 weekend
trips per line, 1-minute stop offsets, valid 4 weeks before to 8 weeks after the run week. Every write goes through
core's staff API. Only the pattern-stop ids that trip creation needs are read inside core's container, because no API
returns them. Trips that cross midnight are not created (D-07: the A-01 overnight representation, OQ-01, is open);
that is the last weekday trip of each line.

Load: the A-10 baseline read rates (lines 4/s, stops 4/s, schedule 6/s, departures 6/s = 20 reads/s) as open
arrivals (scheduled independent of responses) through the phases warm-up (0.5x, 120 s), ramp (0.5x to 1x, 120 s) and
steady (1x, 600 s). The verdict uses the steady phase only. Line and stop ids are drawn uniformly (seed 163).

Timing: client wall time per request on time.perf_counter(), from just before the request is sent until the whole
body is read, anonymous, directly to core-api's published port (no web nginx hop). Percentiles are nearest-rank
values of the raw samples (latency_stats.py).
"""

import argparse
import json
import math
import os
import platform
import random
import subprocess
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any  # Any: heterogeneous HTTP/JSON/evidence values
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import psutil
from latency_stats import summarize
from run_distributed_architecture import demonstrate

ROOT = Path(__file__).resolve().parents[2]
PROFILE = json.loads((ROOT / "docs/benchmarks/a10-profile.json").read_text(encoding="utf-8"))
LISBON = ZoneInfo("Europe/Lisbon")  # NFR-033 operating time zone: service dates are local dates
TARGET_P95_MS = 500.0  # NFR-040 proposed value
SEED = PROFILE["dataset"]["seed"]
WORKERS = 64
REQUEST_TIMEOUT_S = 10
MARKER = "MET83_JSON="


def phases() -> list[dict[str, Any]]:
    return [p for p in PROFILE["profiles"]["baseline"] if p["phase"] != "drain"]  # drain offers no reads


def arrival_times(rate: float, seconds: float, start_mult: float, end_mult: float) -> list[float]:
    """Offsets of the arrivals of one operation in one phase: the k-th arrival is where the accumulated offered
    count reaches k (A-10: schedule fractional rates by accumulated arrivals; linear multipliers in a ramp)."""
    a, b = rate * start_mult, rate * (end_mult - start_mult) / seconds  # instantaneous rate = a + b t
    total = a * seconds + b * seconds**2 / 2
    times = []
    for k in range(1, math.floor(total + 1e-9) + 1):
        times.append(k / a if b == 0 else (-a + math.sqrt(a * a + 2 * b * k)) / b)
    return times


def acceptance(ctx: dict[str, Any]) -> None:
    dc = ctx["dc"]
    evidence: dict[str, Any] = ctx["evidence"]
    evidence.update(requirement="NFR-040", task="MET-108", scope="A-10 baseline read load against core-api")
    base = ctx["urls"]["core-api"]
    reads = [op for op in PROFILE["operations"] if op["kind"] == "read"]
    token = ""

    def http(method: str, path: str, body: Any = None) -> tuple[int, Any]:
        headers = {"X-Correlation-Id": f"{ctx['project']}-seed", "Authorization": f"Bearer {token}"} if token else {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                          headers=headers, method=method)  # fmt: skip
        try:
            with urlopen(request, timeout=30) as response:  # noqa: S310 - task-owned 127.0.0.1 port
                return response.status, json.loads(response.read() or b"null")
        except HTTPError as error:
            return error.code, json.loads(error.read() or b"null")

    def ok(status: int, body: Any, expected: int, what: str) -> Any:
        if status != expected:
            raise RuntimeError(f"seed step failed: {what}: HTTP {status} {str(body)[:300]}")
        return body

    # Staff account: a native fixture in core (A-10 allows native fixtures for conditioning, not for timed writes).
    email = f"{ctx['project']}-staff@example.invalid"
    ctx["shell"](
        "core-api",
        "import json; from accounts.models import RoleAssignment; from accounts.services import create_user_credentials; "
        f"create_user_credentials(email={email!r}, raw_password={ctx['test_password']!r}, full_name='A-10 staff', "
        "role=RoleAssignment.Role.STAFF); print('" + MARKER + "'+json.dumps({'ok': True}))",
    )
    token = ok(*http("POST", "/api/core/v1/auth/login", {"email": email, "password": ctx["test_password"]}), 200,
               "staff login")["accessToken"]  # fmt: skip

    # ---- A-10 network through the staff API
    ds = PROFILE["dataset"]
    n_lines, groups, excl = ds["lines"], ds["shared_groups"], ds["exclusive_stops_per_line"]
    seeded_at = time.monotonic()
    stop_ids: dict[str, str] = {}
    codes = [f"A10-E{line:02d}-{k}" for line in range(n_lines) for k in range(excl)]
    codes += [f"A10-S{g}-{b:02d}" for g in range(groups) for b in range(ds["shared_bases"])]
    for code in codes:
        stop_ids[code] = ok(*http("POST", "/api/core/v1/staff/stops", {"code": code, "name": f"A-10 stop {code}"}), 201,
                            f"stop {code}")["id"]  # fmt: skip
    line_ids: list[str] = []
    patterns: dict[str, str] = {}
    for line in range(n_lines):
        line_id = ok(*http("POST", "/api/core/v1/staff/lines", {"code": f"A10-L{line:02d}", "name": f"A-10 line {line + 1}"}),
                     201, f"line {line}")["id"]  # fmt: skip
        members = [f"A10-E{line:02d}-{k}" for k in range(excl)]
        members += [f"A10-S{g}-{(line - d) % n_lines:02d}" for g in range(groups) for d in (2, 1, 0)]
        body = ok(*http("PUT", f"/api/core/v1/staff/lines/{line_id}/patterns",
                        {"directionLabel": "A-10 outbound", "stopIds": [stop_ids[c] for c in members]}), 200,
                  f"pattern {line}")  # fmt: skip
        line_ids.append(line_id)
        patterns[line_id] = body["patterns"][0]["id"]
    pattern_stops = ctx["shell"](
        "core-api",
        "import json; from network.models import PatternStop; "
        f"ids={json.dumps(list(patterns.values()))}; "
        "out={p: [str(x) for x in PatternStop.objects.filter(pattern_id=p).order_by('position').values_list('id', flat=True)] for p in ids}; "
        "print('" + MARKER + "'+json.dumps(out))",
    )

    today = datetime.now(LISBON).date()
    monday = today - timedelta(days=today.weekday())
    valid_from = monday - timedelta(weeks=ds["weeks_before_run_week"])
    valid_to = monday + timedelta(weeks=ds["weeks_after_run_week"], days=6)
    first = datetime.strptime(ds["first_departure"], "%H:%M:%S")
    first_min = first.hour * 60 + first.minute
    last_offset = (len(next(iter(pattern_stops.values()))) - 1) * ds["stop_offset_minutes"]
    trip_jobs: list[tuple[str, str, str, dict[str, Any]]] = []
    schedules: list[str] = []
    skipped_overnight = 0
    for line, line_id in enumerate(line_ids):
        schedule = ok(*http("POST", "/api/core/v1/staff/schedules", {
            "lineId": line_id, "name": f"A-10 line {line + 1}", "validFrom": valid_from.isoformat(),
            "validTo": valid_to.isoformat(),
            "variants": [
                {"code": "WEEKDAY", "name": "Weekday", "conditionType": "WEEKLY", "weekdays": [1, 2, 3, 4, 5]},
                {"code": "WEEKEND", "name": "Weekend", "conditionType": "WEEKLY", "weekdays": [6, 7]},
            ]}), 201, f"schedule {line}")  # fmt: skip
        schedules.append(schedule["id"])
        variants = {v["code"]: v["id"] for v in schedule["variants"]}
        stops = pattern_stops[patterns[line_id]]
        for code, count, headway in (("WEEKDAY", ds["weekday_trips_per_line"], ds["weekday_headway_minutes"]),
                                     ("WEEKEND", ds["weekend_trips_per_line"], ds["weekend_headway_minutes"])):  # fmt: skip
            for i in range(count):
                start = first_min + i * headway
                if start + last_offset >= 24 * 60:  # D-07: no trip crossing midnight while OQ-01 is open
                    skipped_overnight += 1
                    continue
                trip_jobs.append((schedule["id"], variants[code], f"A10-L{line:02d}-{code[:2]}-{i:03d}", {
                    "patternId": patterns[line_id], "publicIdentifier": f"A10-L{line:02d}-{code[:2]}-{i:03d}",
                    "startTime": f"{start // 60:02d}:{start % 60:02d}:00",
                    "stopTimes": [{"patternStopId": ps, "arrivalOffsetMinutes": p * ds["stop_offset_minutes"],
                                   "departureOffsetMinutes": p * ds["stop_offset_minutes"]} for p, ps in enumerate(stops)],
                }))  # fmt: skip

    def create_trip(job: tuple[str, str, str, dict[str, Any]]) -> None:
        schedule_id, variant_id, name, body = job
        ok(*http("POST", f"/api/core/v1/staff/schedules/{schedule_id}/variants/{variant_id}/trips", body), 201, name)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(create_trip, trip_jobs))
    for schedule_id in schedules:
        ok(*http("POST", f"/api/core/v1/staff/schedules/{schedule_id}/publish", {}), 200, f"publish {schedule_id}")
    token = ""  # the benchmark itself is anonymous

    status, check = http("GET", f"/api/core/v1/lines/{line_ids[0]}/schedule?serviceDate={today.isoformat()}")
    expected_today = ds["weekday_trips_per_line"] - 1 if today.weekday() < 5 else ds["weekend_trips_per_line"]
    ok(status, check, 200, "public schedule check")
    if len(check["trips"]) != expected_today:
        raise RuntimeError(f"published schedule has {len(check['trips'])} trips today, expected {expected_today}")
    evidence["dataset"] = {
        "source": "docs/benchmarks/a10-profile.json dataset, built through core's staff API",
        "lines": len(line_ids), "stops": len(stop_ids), "patterns": len(patterns),
        "pattern_stops_per_line": len(next(iter(pattern_stops.values()))), "schedules": len(schedules),
        "variants": 2 * len(schedules), "trip_templates": len(trip_jobs),
        "stop_times": len(trip_jobs) * len(next(iter(pattern_stops.values()))),
        "skipped_overnight_trips": skipped_overnight, "skip_reason": "D-07 / OQ-01: no trip crossing midnight",
        "valid_from": valid_from.isoformat(), "valid_to": valid_to.isoformat(), "service_date": today.isoformat(),
        "trips_on_service_date_per_line": len(check["trips"]), "seed_seconds": round(time.monotonic() - seeded_at, 1),
        "pattern_stop_ids_read_in_core_container": True,
    }  # fmt: skip

    # ---- Load
    from_time = datetime.now(LISBON).strftime("%H:%M")
    rng = random.Random(SEED)
    plan: list[tuple[float, str, str, str]] = []  # (offset s, phase, operation, path)
    offset = 0.0
    for phase in phases():
        for op in reads:
            for t in arrival_times(op["normal_rps"], phase["seconds"], phase["from"], phase["to"]):
                if op["id"] == "lines":
                    path = "/api/core/v1/lines"
                elif op["id"] == "stops":
                    path = "/api/core/v1/stops"
                elif op["id"] == "schedule":
                    path = f"/api/core/v1/lines/{rng.choice(line_ids)}/schedule?serviceDate={today.isoformat()}"
                else:
                    stop = rng.choice(list(stop_ids.values()))
                    path = f"/api/core/v1/stops/{stop}/departures?serviceDate={today.isoformat()}&fromTime={from_time}"
                plan.append((offset + t, phase["phase"], op["id"], path))
        offset += phase["seconds"]
    plan.sort()

    lock = threading.Lock()
    results: dict[tuple[str, str], dict[str, Any]] = {}
    queue_delays: list[float] = []
    in_flight = {"now": 0, "max": 0}

    def fire(scheduled: float, phase: str, op: str, path: str) -> None:
        with lock:
            in_flight["now"] += 1
            in_flight["max"] = max(in_flight["max"], in_flight["now"])
        started = time.perf_counter()
        status: int | str
        try:
            with urlopen(Request(base + path), timeout=REQUEST_TIMEOUT_S) as response:  # noqa: S310
                response.read()
                status = response.status
        except HTTPError as error:
            error.read()
            status = error.code
        except (URLError, TimeoutError, OSError) as error:
            status = type(error).__name__
        elapsed_ms = (time.perf_counter() - started) * 1000
        with lock:
            in_flight["now"] -= 1
            bucket = results.setdefault((phase, op), {"samples": [], "errors": 0, "statuses": Counter()})
            bucket["statuses"][str(status)] += 1
            if status == 200:
                bucket["samples"].append(elapsed_ms)
            else:
                bucket["errors"] += 1
            queue_delays.append((started - scheduled) * 1000)

    process = psutil.Process()
    psutil.cpu_percent(interval=None)
    cpu_before = process.cpu_times()
    load_start = time.perf_counter()
    wall_start = datetime.now(LISBON).isoformat()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for at, phase, op, path in plan:
            delay = load_start + at - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            pool.submit(fire, load_start + at, phase, op, path)
    load_seconds = time.perf_counter() - load_start
    cpu_after = process.cpu_times()

    per_phase: dict[str, Any] = {}
    for phase in [p["phase"] for p in phases()]:
        per_phase[phase] = {op["id"]: {**summarize(results.get((phase, op["id"]), {}).get("samples", []),
                                                  results.get((phase, op["id"]), {}).get("errors", 0)),
                                       "statuses": dict(results.get((phase, op["id"]), {}).get("statuses", {}))}
                            for op in reads}  # fmt: skip
    steady = per_phase["steady"]
    steady_all = [s for op in reads for s in results.get(("steady", op["id"]), {}).get("samples", [])]
    ordered_delays = sorted(queue_delays)
    evidence["benchmark"] = {
        "target": f"p95 < {TARGET_P95_MS} ms per read endpoint (NFR-040, proposed)",
        "ingress": "direct to core-api published port on 127.0.0.1 (Docker Desktop port forwarding); no web nginx hop",
        "timing_points": "time.perf_counter() before urlopen() until the full body is read; anonymous GET",
        "statistic": "nearest-rank percentiles of raw samples (tests/system/latency_stats.py); errors excluded",
        "offered_profile": {op["id"]: op["normal_rps"] for op in reads},
        "phases": phases(), "planned_requests": len(plan), "load_seconds": round(load_seconds, 1),
        "load_started": wall_start, "from_time_for_departures": from_time, "selection_seed": SEED,
        "generator": {"threads": WORKERS, "max_in_flight": in_flight["max"],
                      "start_delay_p95_ms": round(ordered_delays[math.ceil(0.95 * len(ordered_delays)) - 1], 3),
                      "start_delay_max_ms": round(ordered_delays[-1], 3),
                      "late_starts_over_100ms": sum(d > 100 for d in queue_delays),
                      "cpu_seconds": round((cpu_after.user + cpu_after.system) - (cpu_before.user + cpu_before.system), 1),
                      "host_cpu_percent_avg": psutil.cpu_percent(interval=None)},
        "per_phase": per_phase,
        "steady_all_reads": summarize(steady_all, sum(v["errors"] for v in steady.values())),
        "verdict": {op: ("meets" if v.get("p95_ms", float("inf")) < TARGET_P95_MS and not v["errors"] else "misses")
                    for op, v in steady.items()},
    }  # fmt: skip
    info = json.loads(subprocess.run(["docker", "info", "--format", "{{json .}}"], capture_output=True, text=True,
                                     check=True).stdout)  # fmt: skip
    core_id = dc("ps", "-q", "core-api")
    inspect = json.loads(
        subprocess.run(["docker", "inspect", core_id], capture_output=True, text=True, check=True).stdout
    )[0]
    listed = dc("images", "--format", "json").strip()
    images = json.loads(listed) if listed.startswith("[") else [json.loads(x) for x in listed.splitlines()]
    evidence["environment_detail"] = {
        "host_os": platform.platform(), "host_cpu": platform.processor(), "host_logical_cpus": os.cpu_count(),
        "host_ram_gib": round(psutil.virtual_memory().total / 2**30, 1), "python": platform.python_version(),
        "docker_server": info.get("ServerVersion"), "docker_os": info.get("OperatingSystem"),
        "docker_vm_cpus": info.get("NCPU"), "docker_vm_ram_gib": round(info.get("MemTotal", 0) / 2**30, 1),
        "core_api_command": inspect["Config"].get("Cmd"), "core_api_entrypoint": inspect["Config"].get("Entrypoint"),
        "core_api_image_id": inspect.get("Image"), "container_cpu_limit": inspect["HostConfig"].get("NanoCpus"),
        "container_memory_limit": inspect["HostConfig"].get("Memory"),
        "images": [{k: i.get(k) for k in ("ContainerName", "Repository", "Tag", "ID")} for i in images],
        "co_located": "load generator, core-api, its PostgreSQL and the other stack containers share this host",
    }  # fmt: skip
    print(json.dumps({"steady": steady, "verdict": evidence["benchmark"]["verdict"]}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence", required=True, type=Path, help="new JSON file for the run's evidence")
    demonstrate(parser.parse_args().evidence.resolve(), fixture_hook=acceptance)
