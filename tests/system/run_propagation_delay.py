# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42"]
# ///
"""NFR-031 / MET-105: measure cross-component propagation delay with the real service processes.

Bounds (.ai/sdd/specs/eventual-consistency/requirements.md, team-approved 2026-12-10): normal path 30 s from the source
commit (EC-02); recovery path 60 s from consumer start until the retained backlog is visible (EC-03).

The runner starts throw-away postgres:17 and rabbitmq:4 containers and runs the services' own code with uv, as
separate processes like the deployed roles: core-api, core-relay, notification-api, notification-consumer and
ticketing-relay. It needs no image build, so it also runs where container builds cannot reach a package index.
The APIs run on Django's development server (one process each), not gunicorn: this measures propagation, not API
latency. It then measures:
1. F1 relay leg: accepted validations through ticketing's real view and services -> TicketValidated outbox row
   published to RabbitMQ (outbox created_at -> published_at). The occupancy consume leg is measured by
   apps/occupancy-service/occupancy/tests/test_nfr031_propagation.py (design.md G-4).
2. F2 normal path: staff disruption POST (request start, at or before the commit) -> item returned by the subscribed
   passenger's GET /api/notifications/v1/inbox; plus the core relay leg from core's outbox.
3. F2 recovery path: notification consumer stopped; a backlog of disruptions is committed and published; the consumer
   process is started; time from process start (including Django start-up) until every retained item is visible,
   and no duplicate after 5 more seconds.
Results go to --out/results.json. The runner exits non-zero when a sample exceeds its bound (EC-06), after writing it.
Generated passwords, keys and tokens stay in a temp folder that is deleted at the end, and are checked not to appear
in the results. Needs uv and Docker.

    uv run tests/system/run_propagation_delay.py --out docs/testing/nfr-031-propagation-delay
"""

import argparse
import json
import os
import platform
import secrets
import shutil
import socket
import statistics
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous HTTP/JSON evidence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parents[2]
NORMAL_BOUND_S = 30.0
RECOVERY_BOUND_S = 60.0
VALIDATION_SAMPLES = 20
DISRUPTION_SAMPLES = 20
RECOVERY_BACKLOG = 500
MARKER = "NFR031_JSON="
APPS = {
    "core": ("apps/core-backend", "core"),
    "notification": ("apps/notification-service", "notifications"),
    "ticketing": ("apps/ticketing-service", "ticketing"),
}

# Runs in ticketing's `manage.py shell`: one single-journey ticket per sample (the purchase flow is not under test
# here), then one accepted validation each through the real view, services and PostgreSQL, with an idle gap so the
# relay waits on its poll interval as in normal operation. The validator device is authenticated in-process.
VALIDATE_ALL = """
import json, random, time, uuid
from django.utils import timezone
from rest_framework.test import APIClient
from common.auth import AuthenticatedValidatorDevice
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket, Validator
ticket_type = TicketType.objects.get(code="SINGLE")
terms = {{"journeys": 1}}
validator = Validator.objects.create(stop_id=uuid.uuid4(), code="NFR031-" + uuid.uuid4().hex[:6])
client = APIClient(SERVER_NAME="localhost")
client.force_authenticate(user=AuthenticatedValidatorDevice())
since = timezone.now().isoformat()
results = []
for _ in range({samples}):
    now = timezone.now()
    purchase = Purchase.objects.create(
        passenger_id=uuid.uuid4(), idempotency_key=uuid.uuid4(), request_fingerprint=uuid.uuid4().hex,
        ticket_type=ticket_type, terms_snapshot=terms, price_cents=ticket_type.price_cents,
        currency=ticket_type.currency, payment_method_token="nfr031", status=Purchase.Status.COMPLETED,
        payment_id="pay_" + str(uuid.uuid4()), next_attempt_at=now, completed_at=now, response_status=201,
        response_body={{}}, correlation_id="nfr031-setup",
    )
    ticket = Ticket.objects.create(
        purchase=purchase, passenger_id=purchase.passenger_id, ticket_type=ticket_type, terms_snapshot=terms,
        price_cents=ticket_type.price_cents, currency=ticket_type.currency, issued_at=now, remaining_journeys=1,
    )
    time.sleep(random.uniform(0.2, 1.5))
    response = client.post(
        "/api/ticketing/v1/validations",
        {{"ticketId": str(ticket.id), "validatorId": str(validator.id), "usedAt": timezone.now().isoformat()}},
        format="json",
    )
    results.append(response.json().get("result"))
print("{marker}" + json.dumps({{"since": since, "results": results}}))
"""

OUTBOX_DELAYS = """
import json
from datetime import datetime
from outbox.models import OutboxEvent
rows = OutboxEvent.objects.filter(created_at__gte=datetime.fromisoformat({since!r}), event_type={event_type!r})
print("{marker}" + json.dumps([
    {{"status": r.status, "relay_s": (r.published_at - r.created_at).total_seconds() if r.published_at else None}}
    for r in rows
]))
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def wait_for(check: Callable[[], Any], what: str, timeout: float) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.2)
    raise RuntimeError(f"Timed out waiting for {what}")


def summary(values: list[float], bound: float) -> dict[str, Any]:
    return {
        "samples": len(values),
        "p50_s": round(statistics.median(values), 3),
        "max_s": round(max(values), 3),
        "bound_s": bound,
        "within_bound": max(values) <= bound,
    }


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def docker(*args: str) -> str:
    result = subprocess.run(("docker", *args), capture_output=True, text=True, timeout=300)  # noqa: S603
    require(result.returncode == 0, f"docker {args[0]} failed: {result.stderr[-2000:]}")
    return result.stdout.strip()


class Harness:
    def __init__(self, work: Path) -> None:
        self.work = work
        self.run = uuid.uuid4().hex[:8]
        self.containers: list[str] = []
        self.processes: dict[str, subprocess.Popen[bytes]] = {}
        self.secret_values: list[str] = []
        self.new_locks: set[Path] = set()
        self.ports = {"core": free_port(), "notification": free_port()}

    # -- infrastructure ------------------------------------------------------------------------------------------
    def start_infrastructure(self) -> None:
        db_password, broker_password = secrets.token_hex(16), secrets.token_hex(16)
        self.secret_values += [db_password, broker_password]
        secret_dir = self.work / "secrets"
        secret_dir.mkdir()
        (secret_dir / "db_password").write_text(db_password)
        (secret_dir / "rabbitmq_password").write_text(broker_password)
        (secret_dir / "secret_key").write_text(secrets.token_hex(32))
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (secret_dir / "jwt_private.pem").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
        (secret_dir / "jwt_public.pem").write_bytes(
            key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        )
        self.pg_port, self.rmq_port = free_port(), free_port()
        pg = f"nfr031-pg-{self.run}"
        docker("run", "-d", "--name", pg, "-e", f"POSTGRES_PASSWORD={db_password}",
               "-p", f"127.0.0.1:{self.pg_port}:5432", "postgres:17")  # fmt: skip
        self.containers.append(pg)
        rmq = f"nfr031-rmq-{self.run}"
        # Services refuse the guest account (NFR-053), so the broker gets a generated non-guest user.
        docker("run", "-d", "--name", rmq, "-e", "RABBITMQ_DEFAULT_USER=nfr031",
               "-e", f"RABBITMQ_DEFAULT_PASS={broker_password}", "-p", f"127.0.0.1:{self.rmq_port}:5672", "rabbitmq:4")  # fmt: skip
        self.containers.append(rmq)
        wait_for(lambda: self._ok("exec", pg, "pg_isready", "-U", "postgres"), "PostgreSQL", 90)
        # Not `docker exec rabbitmq-diagnostics`: run before the broker has started, the CLI creates the Erlang
        # cookie as root and the broker then fails to read it.
        wait_for(lambda: "Server startup complete" in docker("logs", rmq), "RabbitMQ", 120)
        for _, db in APPS.values():
            wait_for(lambda db=db: self._ok("exec", pg, "createdb", "-U", "postgres", db), f"database {db}", 30)

    @staticmethod
    def _ok(*args: str) -> bool:
        return subprocess.run(("docker", *args), capture_output=True, timeout=60).returncode == 0  # noqa: S603

    def env(self, app: str) -> dict[str, str]:
        secret_dir = self.work / "secrets"
        keep = ("PATH", "HOME", "USER", "UV_CACHE_DIR", "SSL_CERT_FILE", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")
        return {
            **{k: os.environ[k] for k in keep if k in os.environ},
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DEBUG": "false",
            "SECRET_KEY_FILE": str(secret_dir / "secret_key"),
            "ALLOWED_HOSTS": '["localhost","127.0.0.1","testserver"]',
            "POSTGRES_HOST": "127.0.0.1",
            "POSTGRES_PORT": str(self.pg_port),
            "POSTGRES_DB": APPS[app][1],
            "POSTGRES_USER": "postgres",
            "POSTGRES_PASSWORD_FILE": str(secret_dir / "db_password"),
            "JWT_PRIVATE_KEY_FILE": str(secret_dir / "jwt_private.pem"),
            "JWT_PUBLIC_KEY_FILE": str(secret_dir / "jwt_public.pem"),
            "RABBITMQ_HOST": "127.0.0.1",
            "RABBITMQ_PORT": str(self.rmq_port),
            "RABBITMQ_USER": "nfr031",
            "RABBITMQ_PASSWORD_FILE": str(secret_dir / "rabbitmq_password"),
        }

    def uv(self, app: str) -> tuple[str, ...]:
        """`uv run --locked` where a lockfile is committed; otherwise `uv run`, and its new lockfile is removed later."""
        lock = ROOT / APPS[app][0] / "uv.lock"
        if lock.exists() and lock not in self.new_locks:
            return ("uv", "run", "-q", "--locked")
        self.new_locks.add(lock)
        return ("uv", "run", "-q")

    def manage(self, app: str, *args: str) -> str:
        result = subprocess.run(  # noqa: S603
            (*self.uv(app), "python", "manage.py", *args),
            cwd=ROOT / APPS[app][0], env=self.env(app), capture_output=True, text=True, timeout=600,
        )  # fmt: skip
        require(result.returncode == 0, f"{app} manage.py {args[0]} failed: {result.stderr[-3000:]}")
        return result.stdout

    def shell(self, app: str, code: str) -> Any:
        out = self.manage(app, "shell", "-c", code)
        return json.loads(next(line.removeprefix(MARKER) for line in out.splitlines() if line.startswith(MARKER)))

    def start(self, name: str, app: str, *args: str) -> float:
        log = (self.work / f"{name}.log").open("ab")
        self.processes[name] = subprocess.Popen(  # noqa: S603
            (*self.uv(app), "python", "manage.py", *args),
            cwd=ROOT / APPS[app][0], env=self.env(app), stdout=log, stderr=subprocess.STDOUT,
        )  # fmt: skip
        return time.monotonic()

    def stop(self, name: str) -> None:
        process = self.processes.pop(name)
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def start_services(self) -> None:
        for app in APPS:
            self.manage(app, "migrate", "--noinput")
        self.manage("ticketing", "seed_ticket_types")
        self.start("core-api", "core", "runserver", f"127.0.0.1:{self.ports['core']}", "--noreload")
        self.start("notification-api", "notification", "runserver", f"127.0.0.1:{self.ports['notification']}",
                   "--noreload")  # fmt: skip
        self.start("core-relay", "core", "publish_outbox")
        self.start("ticketing-relay", "ticketing", "publish_outbox")
        self.start("notification-consumer", "notification", "consume_events")
        for app in ("core", "notification"):
            wait_for(lambda app=app: self.http(app, "GET", "/health/ready")["status"] == 200, f"{app} ready", 120)

    def teardown(self) -> None:
        for name in list(self.processes):
            self.stop(name)
        for container in self.containers:
            subprocess.run(("docker", "rm", "-f", container), capture_output=True, timeout=120)  # noqa: S603
        for lock in self.new_locks:
            lock.unlink(missing_ok=True)

    # -- HTTP ----------------------------------------------------------------------------------------------------
    def http(self, app: str, method: str, path: str, body: Any = None, token: str = "") -> dict[str, Any]:
        headers = {"Content-Type": "application/json", "X-Correlation-Id": f"nfr031-{uuid.uuid4().hex[:8]}"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body).encode()
        request = Request(f"http://127.0.0.1:{self.ports[app]}{path}", data=data, method=method, headers=headers)
        try:
            with urlopen(request, timeout=30) as response:  # noqa: S310  # local throw-away processes only
                status, raw = response.status, response.read()
        except HTTPError as error:
            status, raw = error.code, error.read()
        except URLError:
            return {"status": 0, "body": {}}
        try:
            parsed = json.loads(raw or b"{}")
        except ValueError:
            parsed = {}
        return {"status": status, "body": parsed}

    def outbox_delays(self, app: str, since: str, event_type: str, expected: int) -> list[float]:
        code = OUTBOX_DELAYS.format(since=since, event_type=event_type, marker=MARKER)

        def published() -> list[dict[str, Any]]:
            rows = self.shell(app, code)
            return rows if len(rows) >= expected and all(r["status"] == "PUBLISHED" for r in rows) else []

        return [r["relay_s"] for r in wait_for(published, f"{event_type} outbox rows published", 120)]


def scenarios(h: Harness) -> dict[str, Any]:
    results: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(),
        "bounds": {"normal_s": NORMAL_BOUND_S, "recovery_s": RECOVERY_BOUND_S},
        "environment": {
            "machine": platform.machine(),
            "cpus": os.cpu_count(),
            "processes": "core-api and notification-api on Django runserver; relays and consumer as manage.py roles",
            "infrastructure": "postgres:17 and rabbitmq:4 containers on the same host",
        },
    }

    # Accounts: staff (provisioned server-side, A-07) and one passenger subscribed to one line.
    staff_email, staff_password = f"staff-{h.run}@example.invalid", secrets.token_hex(16)
    passenger_email, passenger_password = f"passenger-{h.run}@example.invalid", secrets.token_hex(16)
    h.secret_values += [staff_password, passenger_password]
    h.shell(
        "core",
        "from accounts.services import create_user_credentials; "
        f"create_user_credentials(email='{staff_email}', raw_password='{staff_password}', "
        f"full_name='NFR-031 staff', role='staff'); print('{MARKER}true')",
    )
    staff = h.http("core", "POST", "/api/core/v1/auth/login", {"email": staff_email, "password": staff_password})
    require(staff["status"] == 200, f"staff login failed: {staff['status']}")
    staff_token = staff["body"]["accessToken"]
    registered = h.http(
        "core",
        "POST",
        "/api/core/v1/auth/register",
        {"email": passenger_email, "password": passenger_password, "fullName": "NFR-031 passenger", "phone": ""},
    )
    require(registered["status"] == 201, f"register failed: {registered['status']}")
    passenger_token = h.http(
        "core", "POST", "/api/core/v1/auth/login", {"email": passenger_email, "password": passenger_password}
    )["body"]["accessToken"]
    h.secret_values += [staff_token, passenger_token]

    line = h.http("core", "POST", "/api/core/v1/staff/lines", {"code": "NFR31", "name": "NFR-031 line"}, staff_token)
    require(line["status"] == 201, f"line create failed: {line['status']} {line['body']}")
    line_id = line["body"]["id"]
    subscription = h.http(
        "notification",
        "POST",
        "/api/notifications/v1/subscriptions",
        {"entityType": "LINE", "entityId": line_id},
        passenger_token,
    )
    require(subscription["status"] == 201, f"subscription failed: {subscription['status']} {subscription['body']}")

    def inbox_count(tag: str) -> int:
        items = h.http("notification", "GET", "/api/notifications/v1/inbox", token=passenger_token)["body"]
        return sum(tag in n.get("title", "") + n.get("body", "") for n in items.get("items", []))

    def disruption(title: str) -> None:
        response = h.http(
            "core",
            "POST",
            "/api/core/v1/staff/disruptions",
            {"type": "DELAY", "title": title, "delayMinutes": 5, "scope": {"lineIds": [line_id]}},
            staff_token,
        )
        require(response["status"] == 201, f"disruption create failed: {response['status']} {response['body']}")

    # 1. F1 relay leg.
    validated = h.shell("ticketing", VALIDATE_ALL.format(samples=VALIDATION_SAMPLES, marker=MARKER))
    require(validated["results"] == ["ACCEPTED"] * VALIDATION_SAMPLES, f"not all accepted: {validated['results']}")
    relay = h.outbox_delays("ticketing", validated["since"], "TicketValidated", VALIDATION_SAMPLES)
    results["f1_ticketing_relay_leg"] = {
        "what": "TicketValidated outbox created_at -> published_at (broker confirmed)",
        **summary(relay, NORMAL_BOUND_S),
    }

    # 2. F2 normal path, one disruption at a time with the consumer running.
    since = datetime.now(UTC).isoformat()
    end_to_end = []
    for i in range(DISRUPTION_SAMPLES):
        tag = f"NFR031-normal-{i:02d}-{uuid.uuid4().hex[:6]}"
        started = time.monotonic()
        disruption(tag)
        wait_for(lambda tag=tag: inbox_count(tag), f"inbox item {tag}", NORMAL_BOUND_S * 2)
        end_to_end.append(time.monotonic() - started)
        time.sleep(0.5)
    core_relay = h.outbox_delays("core", since, "DisruptionCreated", DISRUPTION_SAMPLES)
    results["f2_notification_normal"] = {
        "what": "staff disruption POST start -> item returned by GET /api/notifications/v1/inbox (0.2 s polling)",
        **summary(end_to_end, NORMAL_BOUND_S),
        "core_relay_leg": {"event_type": "DisruptionCreated", **summary(core_relay, NORMAL_BOUND_S)},
    }

    # 3. F2 recovery path: the backlog is committed and published while the consumer is stopped.
    h.stop("notification-consumer")
    tag = f"NFR031-backlog-{uuid.uuid4().hex[:6]}"
    since = datetime.now(UTC).isoformat()
    outage_started = time.monotonic()
    for i in range(RECOVERY_BACKLOG):
        disruption(f"{tag}-{i:03d}")
    h.outbox_delays("core", since, "DisruptionCreated", RECOVERY_BACKLOG)  # the relay keeps publishing
    visible_while_down = inbox_count(tag)
    outage_s = time.monotonic() - outage_started
    started = h.start("notification-consumer", "notification", "consume_events")
    wait_for(lambda: inbox_count(tag) >= RECOVERY_BACKLOG, "backlog drained", RECOVERY_BOUND_S * 3)
    drain_s = time.monotonic() - started
    time.sleep(5)  # a redelivery would show up as an extra inbox item
    final = inbox_count(tag)
    results["f2_notification_recovery"] = {
        "what": "notification consumer process start (incl. Django start-up) -> all retained items in the inbox API",
        "backlog": RECOVERY_BACKLOG,
        "subscribers": 1,
        "outage_s": round(outage_s, 3),
        "visible_while_consumer_down": visible_while_down,
        "drained_after_start_s": round(drain_s, 3),
        "bound_s": RECOVERY_BOUND_S,
        "within_bound": drain_s <= RECOVERY_BOUND_S,
        "items_after_5_more_seconds": final,
    }
    results["finished_at"] = datetime.now(UTC).isoformat()
    require(visible_while_down == 0, "Notifications appeared while the consumer was stopped")
    require(final == RECOVERY_BACKLOG, f"Expected {RECOVERY_BACKLOG} backlog items exactly once, found {final}")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "results.json").exists(), "Choose a new --out directory; evidence is never overwritten")
    require(shutil.which("docker") is not None and shutil.which("uv") is not None, "Needs docker and uv on PATH")
    work = Path(tempfile.mkdtemp(prefix="nfr031-"))
    harness = Harness(work)
    try:
        harness.start_infrastructure()
        harness.start_services()
        results = scenarios(harness)
    except Exception:
        for log in sorted(work.glob("*.log")):
            print(f"--- {log.name} (tail)\n{log.read_text(errors='replace')[-3000:]}", flush=True)
        raise
    finally:
        harness.teardown()
        logs = {p.name: p.read_text(errors="replace")[-4000:] for p in work.glob("*.log")}
        shutil.rmtree(work, ignore_errors=True)
    text = json.dumps(results, indent=2)
    leaked = [v for v in harness.secret_values if v in text or any(v in log for log in logs.values())]
    require(not leaked, "Evidence must not contain generated credentials")
    (out / "results.json").write_text(text + "\n", encoding="utf-8")
    print(text, flush=True)
    parts = {
        "f1_ticketing_relay_leg": results["f1_ticketing_relay_leg"],
        "f2_notification_normal": results["f2_notification_normal"],
        "f2_core_relay_leg": results["f2_notification_normal"]["core_relay_leg"],
        "f2_notification_recovery": results["f2_notification_recovery"],
    }
    failed = [name for name, part in parts.items() if not part["within_bound"]]
    require(not failed, f"Over the NFR-031 bound: {failed}")


if __name__ == "__main__":
    main()
