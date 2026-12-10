# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""NFR-026 / MET-102: a short availability monitoring exercise on a disposable local stack.

This is a **monitoring exercise**, not a measured monthly availability result: it checks that the proposed method
(docs/decisions/nfr-026-availability-target.md) detects failures, attributes them to the right SLI, and excludes only
declared maintenance. It never compares its numbers with the proposed 99.5 % target.

Uses the local container environment of NFR-096 (deploy/compose/compose.yml) under its own compose project, with
throw-away credentials from deploy/compose/init-local-secrets.sh. Never touches the dev VM.

1. Start the stack; register a dedicated probe validator (ticketing) and one line (core).
2. Start the probe (tests/system/availability.py) in its own python container with host networking, so it reaches
   core-api and ticketing-api through their published ports, like an external probe. The validator token is
   mounted into that container as a file; nothing on the host reads or prints it.
3. Timeline (seconds after the probe starts, every 5 s, one probe per SLI):
   - 0-120     baseline;
   - 150-210   declared maintenance for validation (declared at 0): ticketing-api stopped, then started;
   - 270-330   unplanned: core-db stopped, then started (consultation must fail, validation must not);
   - 390-420   unplanned: ticketing-api stopped, then started, no declaration (validation must count it);
   - until 510 recovery.
4. Compute both SLIs with a 60 s notice rule (exercise value; the proposal is 24 h) and check the attribution.

    uv run tests/system/run_availability_exercise.py --out docs/testing/nfr-026-availability/exercise-1
"""

import argparse
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence
from urllib.error import URLError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import availability as av  # noqa: E402 - sibling module, path set above

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "deploy/compose/compose.yml"
INIT = ROOT / "deploy/compose/init-local-secrets.sh"
# Same base image, pinned by digest, as the service Dockerfiles.
PROBE_IMAGE = "python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3"
CORE = "http://127.0.0.1:8001"
TICKETING = "http://127.0.0.1:8000"
INTERVAL = 5
DURATION = 510
MIN_NOTICE = timedelta(seconds=60)
MARKER = "NFR026_JSON="


class Run:
    def __init__(self, project: str, secret_dir: Path) -> None:
        self.project = project
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "METRO_"))},
            "METRO_LOCAL_SECRET_DIR": secret_dir.as_posix(),
            "COMPOSE_PROJECT_NAME": project,
        }
        self.checks: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []

    def sh(self, *cmd: str, check: bool = True, timeout: int = 600) -> str:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=self.env)
        if check and result.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd[:8])} failed ({result.returncode}): {result.stderr[-2500:]}")
        return result.stdout

    def dc(self, *args: str, **kwargs: Any) -> str:
        return self.sh("docker", "compose", "-f", COMPOSE.as_posix(), *args, **kwargs)

    def manage(self, service: str, code: str) -> Any:
        out = self.dc("exec", "-T", service, "python", "manage.py", "shell", "-c", code)
        return json.loads(next(line.removeprefix(MARKER) for line in out.splitlines() if line.startswith(MARKER)))

    def event(self, name: str) -> datetime:
        at = datetime.now(UTC)
        self.events.append({"at": av.iso(at), "event": name})
        print(f"{av.iso(at)} {name}", flush=True)
        return at

    def check(self, name: str, ok: bool, observed: Any) -> None:
        self.checks.append({"check": name, "result": "pass" if ok else "fail", "observed": observed})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {json.dumps(observed)[:300]}", flush=True)


def ready(url: str) -> bool:
    try:
        with urlopen(url + "/health/ready", timeout=3) as response:  # noqa: S310 - fixed local URL
            return response.status == 200
    except (URLError, OSError, http.client.HTTPException):  # half-started service: not ready yet
        return False


def poll(predicate: Callable[[], bool], what: str, timeout: float = 180.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(1)
    raise RuntimeError(f"timed out waiting for {what}")


def sleep_until(t0: float, offset: float) -> None:
    time.sleep(max(0.0, t0 + offset - time.monotonic()))


def overlaps(period: dict[str, str], start: datetime, end: datetime) -> bool:
    return av.parse_time(period["start"]) < end and av.parse_time(period["end"]) > start


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="new evidence folder")
    parser.add_argument("--no-build", action="store_true", help="use metro-local images already built")
    args = parser.parse_args()
    out: Path = args.out.resolve()
    if out.exists():
        raise SystemExit("Choose a new evidence folder; existing evidence is never overwritten")
    out.mkdir(parents=True)

    project = f"metro-nfr026-{uuid.uuid4().hex[:8]}"
    secret_dir = Path(tempfile.mkdtemp(prefix="nfr026-secrets-"))
    probe_name = f"{project}-probe"
    run = Run(project, secret_dir)
    started = datetime.now(UTC)
    error = None
    reports: dict[str, Any] = {}
    seed: dict[str, Any] = {}
    maintenance: list[av.Maintenance] = []
    try:
        subprocess.run(("bash", INIT.as_posix()), check=True, capture_output=True, env=run.env, timeout=120)
        run.dc(
            "up", "-d", "--wait", "--wait-timeout", "300", "--no-build" if args.no_build else "--build", timeout=3600
        )
        poll(lambda: ready(CORE) and ready(TICKETING), "core-api and ticketing-api ready")
        tag = project[-8:].upper()
        seed = run.manage(
            "ticketing-api",
            "import json,uuid; from tickets.models import Validator; "
            f"v=Validator.objects.create(stop_id=uuid.uuid4(),code='NFR026-PROBE-{tag}'); "
            f"print({MARKER!r}+json.dumps({{'validator':str(v.id)}}))",
        )
        seed |= run.manage(
            "core-api",
            "import json; from network.models import Line; "
            f"l=Line.objects.create(code='NFR026-{tag}',name='NFR-026 probe line'); "
            f"print({MARKER!r}+json.dumps({{'line':str(l.id)}}))",
        )

        run.sh("docker", "pull", "-q", PROBE_IMAGE, timeout=600)
        run.sh(
            "docker", "run", "-d", "--name", probe_name, "--network", "host",
            "-v", f"{Path(__file__).resolve().parent / 'availability.py'}:/probe/availability.py:ro",
            "-v", f"{secret_dir / 'validator_device_token'}:/run/secrets/validator_device_token:ro",
            "-v", f"{out}:/out",
            PROBE_IMAGE, "python", "-I", "/probe/availability.py", "probe",
            "--consultation-url", CORE, "--validation-url", TICKETING,
            "--validator-id", seed["validator"],
            "--validator-token-file", "/run/secrets/validator_device_token",
            "--interval", str(INTERVAL), "--duration", str(DURATION), "--out", "/out/samples.jsonl",
        )  # fmt: skip
        t0 = time.monotonic()
        start = run.event("probe started")

        declared = start
        planned = av.Maintenance(
            start + timedelta(seconds=150),
            start + timedelta(seconds=210),
            declared,
            ("validation",),
            "exercise: ticketing-api restart",
        )
        maintenance.append(planned)

        sleep_until(t0, 150)
        run.event("maintenance: stop ticketing-api")
        run.dc("stop", "ticketing-api")
        sleep_until(t0, 200)
        run.event("maintenance: start ticketing-api")
        run.dc("start", "ticketing-api")
        poll(lambda: ready(TICKETING), "ticketing-api ready after maintenance")
        run.event("ticketing-api ready")

        sleep_until(t0, 270)
        core_down = run.event("unplanned: stop core-db")
        run.dc("stop", "core-db")
        sleep_until(t0, 330)
        run.event("unplanned: start core-db")
        run.dc("start", "core-db")
        poll(lambda: ready(CORE), "core-api ready after core-db restart")
        core_up = run.event("core-api ready")

        sleep_until(t0, 390)
        tick_down = run.event("unplanned: stop ticketing-api")
        run.dc("stop", "ticketing-api")
        sleep_until(t0, 420)
        run.event("unplanned: start ticketing-api")
        run.dc("start", "ticketing-api")
        poll(lambda: ready(TICKETING), "ticketing-api ready after unplanned stop")
        tick_up = run.event("ticketing-api ready")

        run.sh("docker", "wait", probe_name, timeout=DURATION + 120)
        run.event("probe finished")

        samples = av.load_samples(out / "samples.jsonl")
        window_end = start + timedelta(seconds=DURATION)
        for sli in av.SLIS:
            reports[sli] = av.compute(
                samples,
                sli=sli,
                start=start,
                end=window_end,
                interval_s=INTERVAL,
                maintenance=maintenance,
                min_notice=MIN_NOTICE,
            )
        cons, val = reports["consultation"], reports["validation"]
        slack = timedelta(seconds=INTERVAL + av.PROPOSED_TIMEOUT_SECONDS)

        run.check(
            "both SLIs are labelled as an exercise, never compared with the proposed target",
            all(r["kind"] == "exercise" and r["verdict"] == "not_assessed" for r in reports.values()),
            {s: [r["kind"], r["verdict"]] for s, r in reports.items()},
        )
        run.check(
            "probe coverage of each SLI is at least the proposed 95 %",
            all(r["coverage"] is not None and r["coverage"] >= av.PROPOSED_MIN_COVERAGE for r in reports.values()),
            {s: r["coverage"] for s, r in reports.items()},
        )
        run.check(
            "consultation: every bad period overlaps the core-db outage",
            bool(cons["bad_periods"]) and all(overlaps(p, core_down, core_up + slack) for p in cons["bad_periods"]),
            cons["bad_periods"],
        )
        run.check(
            "consultation: the ticketing-api stops (planned and unplanned) cost it nothing",
            not any(
                overlaps(p, planned.start, planned.end) or overlaps(p, tick_down, tick_up) for p in cons["bad_periods"]
            ),
            cons["bad_periods"],
        )
        run.check(
            "validation: the declared maintenance window is excluded",
            val["slots"]["excluded_maintenance"] == 60 // INTERVAL,
            val["slots"],
        )
        run.check(
            "validation: the unplanned ticketing-api stop is counted and is its only bad period",
            bool(val["bad_periods"]) and all(overlaps(p, tick_down, tick_up + slack) for p in val["bad_periods"]),
            val["bad_periods"],
        )
        run.check(
            "validation: the core-db outage costs it nothing (no synchronous dependency on core)",
            not any(overlaps(p, core_down, core_up) for p in val["bad_periods"]),
            val["bad_periods"],
        )
        first_fail = min(
            (s.at for s in samples if s.sli == "consultation" and s.counted and not s.ok and s.at >= core_down),
            default=None,
        )
        detection = (first_fail - core_down).total_seconds() if first_fail else None
        run.check(
            "failure detection: first failed consultation probe within one interval plus the probe timeout",
            detection is not None and detection <= slack.total_seconds(),
            {"seconds_after_core_db_stop": detection},
        )
        probe_faults = sorted({s.reason for s in samples if not s.counted})
        run.check("no probe-side faults (rejected credential or request)", not probe_faults, probe_faults)
    except Exception as exc:  # noqa: BLE001 - recorded as evidence, then teardown
        error = f"{type(exc).__name__}: {exc}"
        print(error, file=sys.stderr)
    finally:
        subprocess.run(("docker", "rm", "-f", probe_name), capture_output=True, timeout=120)
        run.dc("--profile", "simulators", "down", "-v", "--remove-orphans", check=False, timeout=600)
        shutil.rmtree(secret_dir, ignore_errors=True)

    def git(*cmd: str) -> str:
        return subprocess.run(("git", *cmd), capture_output=True, text=True, cwd=ROOT, timeout=30).stdout.strip()

    failed = [c for c in run.checks if c["result"] == "fail"]
    record = {
        "requirement": "NFR-026",
        "ticket": "MET-102",
        "label": "short monitoring exercise; NOT a measured monthly availability result",
        "environment": "disposable local Docker Compose (deploy/compose/compose.yml), own project; NOT dev or prod",
        "project": project,
        "base_revision": git("rev-parse", "--short", "HEAD"),
        "git_dirty": bool(git("status", "--porcelain")),
        "started_at": av.iso(started),
        "finished_at": av.iso(datetime.now(UTC)),
        "method": {
            "decision_record": "docs/decisions/nfr-026-availability-target.md",
            "probe_interval_seconds": INTERVAL,
            "probe_timeout_seconds": av.PROPOSED_TIMEOUT_SECONDS,
            "maintenance_min_notice_seconds": MIN_NOTICE.total_seconds(),
            "exercise_parameters_differ_from_proposal": "interval 5 s (proposal 60 s), notice 60 s (proposal 24 h)",
            "consultation_probe": f"GET {CORE}{av.CONSULTATION_PATH}",
            "validation_probe": f"POST {TICKETING}{av.VALIDATION_PATH} for never-issued ticket {av.PROBE_TICKET_ID}",
        },
        "seed": seed,
        "maintenance": [
            {
                "start": av.iso(m.start),
                "end": av.iso(m.end),
                "declared_at": av.iso(m.declared_at),
                "slis": m.slis,
                "reason": m.reason,
            }
            for m in maintenance
        ],
        "timeline": run.events,
        "reports": reports,
        "checks": run.checks,
        "error": error,
        "result": "pass" if not error and run.checks and not failed else "fail",
    }
    (out / "results.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"result: {record['result']} ({len(run.checks) - len(failed)}/{len(run.checks)} checks)")
    return 0 if record["result"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
