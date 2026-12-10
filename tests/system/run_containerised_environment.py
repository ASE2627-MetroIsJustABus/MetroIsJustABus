# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""NFR-096: start the whole containerised environment (deploy/compose/compose.yml) and verify it.

Checks, each recorded in the evidence file:
  1. every application role and supporting service runs from its container; migration jobs exit 0 first;
  2. every HTTP role answers /health/ready from inside its container; web proxies to core-api;
  3. network isolation: a database is reachable only from its owning service, the broker only from workers;
  4. the command-line simulators run as containers against the running services;
  5. persistence: marker data in every PostgreSQL database, RabbitMQ, the payment-sim volume and Mailpit survive
     `down` + `up` (volumes kept), then everything is removed with `down -v`.

Throw-away credentials are generated in a temporary folder (deploy/compose/init-local-secrets.sh) and deleted at
the end; no secret value is printed or written to the evidence.

    uv run tests/system/run_containerised_environment.py --evidence docs/testing/nfr-096-containerisation.json
    uv run tests/system/run_containerised_environment.py --no-build   # use images already built or pulled
"""

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "deploy/compose/compose.yml"
INIT = ROOT / "deploy/compose/init-local-secrets.sh"
HTTP_ROLES = ("core-api", "ticketing-api", "notification-api", "occupancy-api", "payment-sim")
WORKER_ROLES = (
    "core-relay",
    "ticketing-relay",
    "ticketing-reconciler",
    "notification-consumer",
    "occupancy-consumer",
    "occupancy-sync",
)
MIGRATION_JOBS = (
    "core-migrate",
    "ticketing-migrate",
    "notification-migrate",
    "occupancy-migrate",
    "payment-sim-migrate",
)
DATABASES = {
    "core-db": "core",
    "ticketing-db": "ticketing",
    "notification-db": "notification",
    "occupancy-db": "occupancy",
}
# (from service, host, expected reachable): owners reach their database, others do not resolve it at all.
ISOLATION = (
    ("core-api", "core-db", True),
    ("ticketing-api", "ticketing-db", True),
    ("notification-api", "notification-db", True),
    ("occupancy-api", "occupancy-db", True),
    ("ticketing-api", "core-db", False),
    ("core-api", "ticketing-db", False),
    ("occupancy-api", "notification-db", False),
    ("notification-api", "occupancy-db", False),
    ("core-relay", "rabbitmq", True),
    ("notification-consumer", "rabbitmq", True),
    ("core-api", "rabbitmq", False),
    ("ticketing-api", "rabbitmq", False),
    ("web", "core-db", False),
    ("web", "rabbitmq", False),
    ("payment-sim", "ticketing-db", False),
)
QUEUE = "nfr096.persistence"


class Run:
    def __init__(self, project: str, secret_dir: Path, registry: str | None, tag: str | None) -> None:
        self.env = {**os.environ, "METRO_LOCAL_SECRET_DIR": secret_dir.as_posix(), "COMPOSE_PROJECT_NAME": project}
        if registry:
            self.env["METRO_REGISTRY"] = registry
        if tag:
            self.env["METRO_TAG"] = tag
        self.secret_dir = secret_dir
        self.checks: list[dict[str, Any]] = []

    def dc(self, *args: str, check: bool = True, timeout: int = 600, stdin: str | None = None) -> str:
        cmd = ("docker", "compose", "-f", COMPOSE.as_posix(), *args)
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=self.env, input=stdin)
        if check and result.returncode != 0:
            raise RuntimeError(f"{' '.join(args[:3])} failed ({result.returncode}): {result.stderr[-2000:]}")
        return result.stdout if result.returncode == 0 else result.stdout + result.stderr

    def code(self, *args: str, timeout: int = 120) -> int:
        cmd = ("docker", "compose", "-f", COMPOSE.as_posix(), *args)
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=self.env).returncode

    def check(self, name: str, ok: bool, observed: Any) -> None:
        self.checks.append({"check": name, "result": "pass" if ok else "fail", "observed": observed})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {observed}", flush=True)

    def pyexec(self, service: str, code: str) -> tuple[int, str]:
        cmd = ("docker", "compose", "-f", COMPOSE.as_posix(), "exec", "-T", service, "python", "-c", code)
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=self.env)
        return result.returncode, (result.stdout + result.stderr).strip()[-300:]

    def ps(self) -> dict[str, dict[str, Any]]:
        rows = [json.loads(line) for line in self.dc("ps", "-a", "--format", "json").splitlines() if line.strip()]
        return {row["Service"]: row for row in rows}

    def rabbit(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        password = (self.secret_dir / "rabbitmq_password").read_text(encoding="utf-8").strip()
        auth = base64.b64encode(f"metro:{password}".encode()).decode()
        data = json.dumps(body).encode() if body is not None else None
        request = Request(f"http://127.0.0.1:15672/api/{path}", data=data, method=method)
        request.add_header("Authorization", f"Basic {auth}")
        request.add_header("Content-Type", "application/json")
        with urlopen(request, timeout=10) as response:  # noqa: S310 - fixed local URL
            raw = response.read()
        return json.loads(raw) if raw else None


def poll(predicate: Callable[[], bool], what: str, timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (OSError, RuntimeError, HTTPError, URLError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError(f"timed out waiting for {what}")


def http_get(url: str) -> tuple[int, str]:
    try:
        with urlopen(url, timeout=10) as response:  # noqa: S310 - fixed local URL
            return response.status, response.read(300).decode(errors="replace")
    except HTTPError as error:
        return error.code, error.read(300).decode(errors="replace")


def verify_running(run: Run, phase: str) -> None:
    ps = run.ps()
    for job in MIGRATION_JOBS:
        row = ps.get(job, {})
        run.check(
            f"{phase}: {job} completed",
            row.get("State") == "exited" and row.get("ExitCode") == 0,
            {"state": row.get("State"), "exit_code": row.get("ExitCode")},
        )
    for service in (*HTTP_ROLES, "web", *DATABASES, "rabbitmq"):
        row = ps.get(service, {})
        run.check(
            f"{phase}: {service} running and healthy",
            row.get("State") == "running" and row.get("Health") == "healthy",
            {"state": row.get("State"), "health": row.get("Health"), "image": row.get("Image")},
        )
    for service in (*WORKER_ROLES, "mailpit"):
        row = ps.get(service, {})
        run.check(
            f"{phase}: {service} running",
            row.get("State") == "running",
            {"state": row.get("State"), "status": row.get("Status"), "image": row.get("Image")},
        )


def verify_workers_stay_up(run: Run, seconds: int = 30) -> None:
    """Relays and consumers exit non-zero when they cannot use the broker or database (NFR-012)."""
    project = run.env["COMPOSE_PROJECT_NAME"]
    deadline = time.monotonic() + seconds
    restarts: dict[str, int] = {}
    while time.monotonic() < deadline:
        for service in WORKER_ROLES:
            out = subprocess.run(
                ("docker", "inspect", "--format", "{{.RestartCount}} {{.State.Status}}", f"{project}-{service}-1"),
                capture_output=True,
                text=True,
                timeout=30,
            ).stdout.split()
            restarts[service] = max(restarts.get(service, 0), int(out[0]) if out else -1)
        time.sleep(2)
    for service, count in restarts.items():
        run.check(f"{service} stays up for {seconds}s without restarts", count == 0, {"restart_count": count})


def verify_health(run: Run) -> None:
    probe = (
        "import urllib.request,urllib.error\n"
        "try:\n r=urllib.request.urlopen('http://localhost:8000/health/ready',timeout=5);print(r.status)\n"
        "except urllib.error.HTTPError as e:\n print(e.code)"
    )
    for service in HTTP_ROLES:
        code, out = run.pyexec(service, probe)
        run.check(f"{service} /health/ready from inside its container", code == 0 and out.endswith("200"), out)
    status, body = http_get("http://127.0.0.1:8080/health/live")
    run.check("web /health/live on 127.0.0.1:8080", status == 200, status)
    status, body = http_get("http://127.0.0.1:8080/api/core/v1/lines")
    run.check(
        "web proxies /api/core/v1/lines to core-api over the services network",
        status == 200,
        {"status": status, "body_start": body[:80]},
    )


def verify_isolation(run: Run) -> None:
    for service, host, expected in ISOLATION:
        port = 5672 if host == "rabbitmq" else 5432
        code = (
            "import socket\n"
            f"try:\n socket.create_connection(({host!r}, {port}), timeout=3).close();"
            "print('reachable')\n"
            "except OSError as e:\n print('unreachable', type(e).__name__)"
        )
        if service == "web":  # nginx image: no python, use busybox nc
            result = subprocess.run(
                (
                    "docker",
                    "compose",
                    "-f",
                    COMPOSE.as_posix(),
                    "exec",
                    "-T",
                    "web",
                    "sh",
                    "-c",
                    f"nc -z -w 3 {host} {port} && echo reachable || echo unreachable",
                ),
                capture_output=True,
                text=True,
                timeout=60,
                env=run.env,
            )
            out = (result.stdout + result.stderr).strip()
        else:
            _, out = run.pyexec(service, code)
        reachable = out.startswith("reachable")
        run.check(f"{service} -> {host} {'reachable' if expected else 'not reachable'}", reachable == expected, out)


def verify_simulators(run: Run) -> None:
    for sim in ("validator-sim", "disruption-sim"):
        code = run.code("--profile", "simulators", "run", "--rm", "-T", sim, "--help", timeout=300)
        run.check(f"{sim} runs as a container (--help)", code == 0, {"exit_code": code})
    # A validation for an unknown ticket: proves the container reaches ticketing-api over the services network
    # and authenticates with the validator token. The outcome is a normal REJECTED or a 4xx, never a connection error.
    out = run.dc(
        "--profile",
        "simulators",
        "run",
        "--rm",
        "-T",
        "validator-sim",
        "validate",
        "--ticket-id",
        str(uuid.uuid4()),
        "--validator-id",
        str(uuid.uuid4()),
        check=False,
        timeout=300,
    )
    last = out.strip().splitlines()[-1] if out.strip() else ""
    # "validator was not found" is decided after the device token is accepted (not a ConnectError or a 401).
    run.check(
        "validator-sim reaches ticketing-api and authenticates", "validator was not found" in last.lower(), last[-200:]
    )


def write_markers(run: Run, marker: str) -> None:
    for service, db in DATABASES.items():
        sql = f"CREATE SCHEMA IF NOT EXISTS nfr096; CREATE TABLE nfr096.marker(v text); INSERT INTO nfr096.marker VALUES ('{marker}');"
        run.dc("exec", "-T", service, "psql", "-v", "ON_ERROR_STOP=1", "-U", db, "-d", db, "-c", sql)
    run.rabbit("PUT", f"queues/%2F/{QUEUE}", {"durable": True, "auto_delete": False})
    run.rabbit(
        "POST",
        "exchanges/%2F/amq.default/publish",
        {"properties": {"delivery_mode": 2}, "routing_key": QUEUE, "payload": marker, "payload_encoding": "string"},
    )
    run.pyexec("payment-sim", f"open('/data/nfr096-marker','w').write({marker!r})")
    smtp = (
        "import smtplib\nfrom email.message import EmailMessage\n"
        f"m=EmailMessage();m['From']='nfr096@metro.local';m['To']='nfr096@metro.local';m['Subject']={marker!r}\n"
        "m.set_content('persistence marker')\nwith smtplib.SMTP('mailpit',1025,timeout=10) as s: s.send_message(m)"
    )
    code, out = run.pyexec("notification-consumer", smtp)
    if code:
        raise RuntimeError(f"could not send the Mailpit marker: {out}")


def verify_markers(run: Run, marker: str) -> None:
    for service, db in DATABASES.items():
        out = run.dc(
            "exec", "-T", service, "psql", "-At", "-U", db, "-d", db, "-c", "SELECT v FROM nfr096.marker", check=False
        ).strip()
        run.check(f"{service} keeps its data across down/up", out == marker, out[-80:])
    queue = run.rabbit("GET", f"queues/%2F/{QUEUE}")
    run.check(
        "rabbitmq keeps a durable queue and its persistent message across down/up",
        queue.get("durable") is True and queue.get("messages") == 1,
        {"durable": queue.get("durable"), "messages": queue.get("messages")},
    )
    code, out = run.pyexec("payment-sim", "print(open('/data/nfr096-marker').read())")
    run.check("payment-sim volume keeps its files across down/up", out == marker, out[-80:])
    with urlopen(f"http://127.0.0.1:8025/api/v1/search?query=subject:{marker}", timeout=10) as r:  # noqa: S310
        total = json.loads(r.read()).get("messages_count")
    run.check("mailpit keeps its messages across down/up", total == 1, {"messages": total})


def tool_versions() -> dict[str, str]:
    def out(*cmd: str) -> str:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip()

    return {
        "docker_server": out("docker", "version", "--format", "{{.Server.Version}}"),
        "docker_compose": out("docker", "compose", "version", "--short"),
        "git_commit": out("git", "-C", ROOT.as_posix(), "rev-parse", "HEAD"),
        "git_dirty": str(bool(out("git", "-C", ROOT.as_posix(), "status", "--porcelain"))).lower(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--evidence", type=Path, help="write the JSON evidence here")
    parser.add_argument("--no-build", action="store_true", help="use images already built or pulled")
    parser.add_argument("--registry", help="METRO_REGISTRY, e.g. ghcr.io/<owner>/<repo> (default: local build)")
    parser.add_argument("--tag", help="METRO_TAG, e.g. a git SHA (default: local)")
    parser.add_argument("--keep", action="store_true", help="leave the environment running (volumes kept)")
    args = parser.parse_args()

    project = f"metro-nfr096-{uuid.uuid4().hex[:8]}"
    secret_dir = Path(tempfile.mkdtemp(prefix="nfr096-"))
    run = Run(project, secret_dir, args.registry, args.tag)
    started = datetime.now(UTC)
    marker = f"nfr096-{uuid.uuid4().hex}"
    error = None
    timings: dict[str, float] = {}
    try:
        subprocess.run(("bash", INIT.as_posix()), check=True, capture_output=True, env=run.env, timeout=120)
        run.dc("config", "-q")
        up = ("up", "-d", "--wait", "--wait-timeout", "300", "--no-build" if args.no_build else "--build")
        t0 = time.monotonic()
        run.dc(*up, timeout=3600)
        timings["first_up_seconds"] = round(time.monotonic() - t0, 1)
        verify_running(run, "first start")
        verify_health(run)
        verify_isolation(run)
        verify_workers_stay_up(run)
        verify_simulators(run)
        poll(lambda: run.rabbit("GET", "overview") is not None, "RabbitMQ management API")
        write_markers(run, marker)
        run.dc("down", timeout=600)  # keeps the named volumes
        remaining = run.dc("ps", "-a", "-q").split()
        run.check("down removes every container but keeps the volumes", not remaining, {"containers": len(remaining)})
        t0 = time.monotonic()
        run.dc("up", "-d", "--wait", "--wait-timeout", "300", "--no-build", timeout=1800)
        timings["restart_up_seconds"] = round(time.monotonic() - t0, 1)
        verify_running(run, "after restart")
        poll(lambda: run.rabbit("GET", f"queues/%2F/{QUEUE}") is not None, "RabbitMQ after restart")
        verify_markers(run, marker)
    except Exception as exc:  # noqa: BLE001 - recorded in the evidence, then the run fails
        error = f"{type(exc).__name__}: {exc}"
        print(f"[ERROR] {error}", file=sys.stderr)
        print(run.dc("ps", "-a", check=False), file=sys.stderr)
        print(run.dc("logs", "--tail", "40", check=False)[-8000:], file=sys.stderr)
    finally:
        if not args.keep:
            run.dc("--profile", "simulators", "down", "-v", "--remove-orphans", check=False, timeout=600)
        shutil.rmtree(secret_dir, ignore_errors=True)

    failed = [c for c in run.checks if c["result"] == "fail"]
    evidence = {
        "requirement": "NFR-096",
        "compose_file": COMPOSE.relative_to(ROOT).as_posix(),
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "finished_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "images": "prebuilt" if args.no_build else "built from the working tree",
        "registry": args.registry or "metro-local",
        "tag": args.tag or "local",
        "tools": tool_versions(),
        "timings": timings,
        "result": "pass" if not failed and not error and run.checks else "fail",
        "error": error,
        "checks_passed": len(run.checks) - len(failed),
        "checks_failed": len(failed),
        "checks": run.checks,
    }
    if args.evidence:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"NFR-096 {evidence['result']}: {evidence['checks_passed']} passed, {evidence['checks_failed']} failed")
    return 0 if evidence["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
