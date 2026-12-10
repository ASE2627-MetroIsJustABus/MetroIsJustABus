# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""NFR-027 / MET-103: persistence across restarts, and backup -> destroy -> restore, on a disposable local stack.

Uses the local container environment of NFR-096 (deploy/compose/compose.yml, the same named volumes, service names,
secret files and RabbitMQ hostname as deploy/stack/dev.yml) under its own compose project, with throw-away
credentials from deploy/compose/init-local-secrets.sh. Never touches the dev VM.

1. Known data through the public APIs (and owning-service fixtures where no API exists): a passenger, a line
   subscription, a purchase with its real payment-sim payment and ticket, a validation, a disruption on the line
   (core outbox -> RabbitMQ -> notification inbox), a vehicle-type capacity in occupancy.
2. (a) restart every stateful container, then recreate them (up --force-recreate): every database fingerprint
   (row count and md5 of every table), the RabbitMQ queues and the API answers are unchanged.
3. (b) scripts/infra/backup-dev.sh; restore-dev.sh refuses the live database; ticketing-db and payment-sim volumes
   are destroyed and started empty; scripts/infra/restore-dev.sh restores them; the fingerprints, the ticket with
   its validation history and the payment are back; outbox/inbox stay consistent (no duplicate notification).
   RPO (backup age when the data was destroyed) and RTO (destroy -> API serves the ticket again) are measured.

    uv run tests/system/run_persistence_recovery.py --evidence docs/testing/nfr-027-persistence-recovery/exercise.json

No secret value is printed or written: database passwords are read inside the database containers, the validator
token inside the ticketing container; the passenger password is generated here and never stored.
"""

import argparse
import json
import os
import secrets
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
BACKUP = ROOT / "scripts/infra/backup-dev.sh"
RESTORE = ROOT / "scripts/infra/restore-dev.sh"
PG = {"core-db": "core", "ticketing-db": "ticketing", "notification-db": "notification", "occupancy-db": "occupancy"}
STATEFUL = (*PG, "rabbitmq", "payment-sim")
API = {
    "core": "http://127.0.0.1:8001",
    "ticketing": "http://127.0.0.1:8000",
    "notification": "http://127.0.0.1:8002",
}
# Rows that change when the passenger logs in again (a new session; last_login). Counted, but not hashed.
VOLATILE = {"core-db": {"auth_sessions", "users"}}
MARKER = "NFR027_JSON="
FINGERPRINT_SQL = """
SELECT t.table_name,
  (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', t.table_schema, t.table_name),
     false, true, '')))[1]::text,
  (xpath('/row/h/text()', query_to_xml(format(
     'SELECT md5(coalesce(string_agg(x::text, ''|'' ORDER BY x::text), '''')) AS h FROM %I.%I x',
     t.table_schema, t.table_name), false, true, '')))[1]::text
FROM information_schema.tables t
WHERE t.table_type = 'BASE TABLE' AND t.table_schema = 'public'
ORDER BY 1;
"""
SQLITE_FINGERPRINT = (
    "import hashlib,json,os,sqlite3\n"
    "db=sqlite3.connect(os.environ['SIM_DB_PATH'])\n"
    "out={}\n"
    "for (n,) in db.execute(\"SELECT name FROM sqlite_master WHERE type='table' ORDER BY name\"):\n"
    "    rows=sorted(repr(r) for r in db.execute(f'SELECT * FROM \"{n}\"'))\n"
    "    out[n]=[len(rows),hashlib.md5('|'.join(rows).encode()).hexdigest()]\n"
    f"print({MARKER!r}+json.dumps(out))"
)


class Run:
    def __init__(self, project: str, secret_dir: Path) -> None:
        self.project = project
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "METRO_"))},
            "METRO_LOCAL_SECRET_DIR": secret_dir.as_posix(),
            "COMPOSE_PROJECT_NAME": project,
        }
        self.checks: list[dict[str, Any]] = []
        self.commands: list[dict[str, Any]] = []

    def sh(self, *cmd: str, check: bool = True, timeout: int = 600, stdin: str | None = None) -> str:
        t0 = time.monotonic()
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=self.env, input=stdin)
        self.commands.append(
            {"argv": list(cmd[:12]), "exit_code": result.returncode, "seconds": round(time.monotonic() - t0, 1)}
        )
        if check and result.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd[:8])} failed ({result.returncode}): {result.stderr[-2500:]}")
        return result.stdout

    def dc(self, *args: str, **kwargs: Any) -> str:
        return self.sh("docker", "compose", "-f", COMPOSE.as_posix(), *args, **kwargs)

    def manage(self, service: str, code: str) -> Any:
        out = self.dc("exec", "-T", service, "python", "manage.py", "shell", "-c", code)
        return json.loads(next(line.removeprefix(MARKER) for line in out.splitlines() if line.startswith(MARKER)))

    def check(self, name: str, ok: bool, observed: Any) -> bool:
        self.checks.append({"check": name, "result": "pass" if ok else "fail", "observed": observed})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {json.dumps(observed)[:300]}", flush=True)
        return ok


def poll(predicate: Callable[[], bool], what: str, timeout: float = 180.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (OSError, RuntimeError, HTTPError, URLError, ValueError, StopIteration):
            pass
        time.sleep(2)
    raise RuntimeError(f"timed out waiting for {what}")


class Passenger:
    def __init__(self, email: str) -> None:
        self.email = email
        self.password = secrets.token_urlsafe(18)
        self.token = ""
        self.logins = 0

    def login(self) -> None:
        _, body = http("POST", "core", "/api/core/v1/auth/login", {"email": self.email, "password": self.password})
        self.token = body["accessToken"]
        self.logins += 1

    def call(self, method: str, api: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        status, data = http(method, api, path, body, self.token)
        if status == 401:
            self.login()
            status, data = http(method, api, path, body, self.token)
        return status, data


def http(method: str, api: str, path: str, body: dict[str, Any] | None = None, token: str = "") -> tuple[int, Any]:
    headers = {"X-Correlation-Id": "nfr027-exercise"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers.update({"Content-Type": "application/json", "Idempotency-Key": str(uuid.uuid4())})
    request = Request(API[api] + path, data=json.dumps(body).encode() if body is not None else None, method=method)
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urlopen(request, timeout=15) as response:  # noqa: S310 - fixed local URL
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, raw[:200].decode(errors="replace")


def pg_fingerprint(run: Run, service: str) -> dict[str, list[Any]]:
    out = run.dc(
        "exec",
        "-T",
        service,
        "sh",
        "-c",
        'PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")" psql -X -At -F "|" -v ON_ERROR_STOP=1 '
        '-U "$POSTGRES_USER" -d "$POSTGRES_DB" -f -',
        stdin=FINGERPRINT_SQL,
    )
    rows = [line.split("|") for line in out.splitlines() if line.strip()]
    return {name: [int(count), digest] for name, count, digest in rows}


def fingerprints(run: Run) -> dict[str, dict[str, list[Any]]]:
    result = {service: pg_fingerprint(run, service) for service in PG}
    out = run.dc("exec", "-T", "payment-sim", "python", "-c", SQLITE_FINGERPRINT)
    result["payment-sim"] = json.loads(next(x.removeprefix(MARKER) for x in out.splitlines() if x.startswith(MARKER)))
    return result


def rabbit_state(run: Run) -> dict[str, Any]:
    def listing(*args: str) -> list[dict[str, Any]]:
        out = run.dc("exec", "-T", "-u", "rabbitmq", "rabbitmq", "rabbitmqctl", "-q", *args, "--formatter", "json")
        return json.loads(out or "[]")

    queues = listing("list_queues", "name", "durable", "messages")
    return {
        "queues": sorted((q["name"], q["durable"], q["messages"]) for q in queues),
        "exchanges": len(listing("list_exchanges", "name")),
        "bindings": len(listing("list_bindings")),
        "users": sorted(u["user"] for u in listing("list_users")),
    }


def api_view(passenger: Passenger, data: dict[str, Any]) -> dict[str, Any]:
    _, ticket = passenger.call("GET", "ticketing", f"/api/ticketing/v1/tickets/{data['ticket_id']}")
    _, purchase = passenger.call("GET", "ticketing", f"/api/ticketing/v1/purchases/{data['purchase_id']}")
    _, inbox = passenger.call("GET", "notification", "/api/notifications/v1/inbox")
    _, disruptions = http("GET", "core", f"/api/core/v1/disruptions?lineId={data['line_id']}")
    _, lines = http("GET", "core", "/api/core/v1/lines?limit=200")
    line = [row for row in lines.get("results", lines.get("items", [])) if row.get("id") == data["line_id"]]
    return {"ticket": ticket, "purchase": purchase, "inbox": inbox, "disruptions": disruptions, "line": line}


def compare(run: Run, phase: str, before: dict[str, Any], after: dict[str, Any], services: tuple[str, ...]) -> None:
    for service in services:
        volatile = VOLATILE.get(service, set())
        b, a = before[service], after[service]
        changed = sorted(
            t
            for t in set(b) | set(a)
            if b.get(t, [None])[0] != a.get(t, [None])[0]
            or (t not in volatile and b.get(t, [None, None])[1] != a.get(t, [None, None])[1])
        )
        rows = sum(v[0] for k, v in a.items() if not k.startswith(("django_", "auth_permission")))
        run.check(
            f"{phase}: {service} has the same tables, row counts and row checksums",
            not changed,
            {"tables": len(a), "user_rows": rows, "changed_tables": changed},
        )


def stateful_ids(run: Run) -> dict[str, str]:
    return {s: run.dc("ps", "-q", s).strip()[:12] for s in STATEFUL}


def create_known_data(run: Run, passenger: Passenger) -> dict[str, Any]:
    tag = run.project[-8:].upper()
    seed = run.manage(
        "ticketing-api",
        "import json,uuid; from ticket_types.models import TicketType; from tickets.models import Validator; "
        f"t=TicketType.objects.create(code='NFR027{tag}',name='NFR-027 single',description='One journey',"
        "price_cents=180,currency='EUR',terms={'journeys':1}); "
        f"v=Validator.objects.create(stop_id=uuid.uuid4(),code='NFR027-{tag}'); "
        f"print({MARKER!r}+json.dumps({{'type':str(t.id),'validator':str(v.id),'price':t.price_cents}}))",
    )
    line = run.manage(
        "core-api",
        "import json; from network.models import Line; "
        f"l=Line.objects.create(code='NFR027-{tag}',name='NFR-027 recovery line'); "
        f"print({MARKER!r}+json.dumps({{'id':str(l.id)}}))",
    )
    status, _ = http(
        "POST",
        "core",
        "/api/core/v1/auth/register",
        {"email": passenger.email, "password": passenger.password, "fullName": "Recovery Exercise"},
    )
    run.check("passenger registered through core-api", status == 201, status)
    passenger.login()
    status, sub = passenger.call(
        "POST", "notification", "/api/notifications/v1/subscriptions", {"entityType": "LINE", "entityId": line["id"]}
    )
    run.check("passenger subscribed to the line", status == 201, status)
    status, purchase = passenger.call(
        "POST",
        "ticketing",
        "/api/ticketing/v1/purchases",
        {"ticketTypeId": seed["type"], "expectedPriceCents": seed["price"], "paymentMethodToken": "sim_approve"},
    )
    run.check(
        "purchase completed with a real payment-sim payment",
        status == 201 and purchase.get("status") == "COMPLETED",
        {"status": status, "purchase": purchase.get("status") if isinstance(purchase, dict) else purchase},
    ) or _fail(f"purchase was not completed: {purchase}")
    validate = (
        "import json,urllib.request\n"
        "token=open('/run/secrets/validator_device_token').read().strip()\n"
        f"body=json.dumps({{'ticketId':{purchase['ticketId']!r},'validatorId':{seed['validator']!r},"
        "'usedAt':__import__('datetime').datetime.now(__import__('datetime').UTC).isoformat()}).encode()\n"
        "r=urllib.request.Request('http://localhost:8000/api/ticketing/v1/validations',data=body,method='POST',"
        "headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Idempotency-Key':"
        f"{str(uuid.uuid4())!r}}})\n"
        f"print({MARKER!r}+urllib.request.urlopen(r,timeout=10).read().decode())"
    )
    out = run.dc("exec", "-T", "ticketing-api", "python", "-c", validate)
    validation = json.loads(next(x.removeprefix(MARKER) for x in out.splitlines() if x.startswith(MARKER)))
    run.check(
        "validation accepted (device token read inside the container)",
        validation.get("result") == "ACCEPTED",
        validation.get("result"),
    )
    disruption = run.manage(
        "core-api",
        "import json,uuid; from disruptions import services; "
        f"d=services.register_disruption(author_id=uuid.uuid4(),disruption_type='OTHER',title='NFR-027 recovery drill',"
        f"description='Exercise disruption',line_ids=[uuid.UUID({line['id']!r})],correlation_id='nfr027-exercise'); "
        f"print({MARKER!r}+json.dumps({{'id':str(d.id),'status':d.status}}))",
    )
    capacity = run.manage(
        "occupancy-api",
        "import json; from occupancy.models import VehicleTypeCapacity; "
        f"c=VehicleTypeCapacity.objects.create(vehicle_type_code='NFR027-{tag}',capacity=80); "
        f"print({MARKER!r}+json.dumps({{'id':str(c.id)}}))",
    )

    def inbox_has_both() -> bool:
        items = passenger.call("GET", "notification", "/api/notifications/v1/inbox")[1]["items"]
        return len(items) >= 2

    poll(inbox_has_both, "purchase confirmation and disruption notification in the passenger inbox")
    poll(
        lambda: (
            run.manage(
                "ticketing-api",
                "import json; from outbox.models import OutboxEvent; "
                f"print({MARKER!r}+json.dumps(OutboxEvent.objects.exclude(status='PUBLISHED').count()))",
            )
            == 0
        ),
        "ticketing outbox fully published",
    )
    _, inbox = passenger.call("GET", "notification", "/api/notifications/v1/inbox")
    run.check(
        "passenger inbox holds the purchase confirmation and the disruption notification",
        len(inbox["items"]) == 2,
        [i.get("title") for i in inbox["items"]],
    )
    payment = run.manage(
        "payment-sim",
        "import json; from payments.models import Payment; "
        f"p=Payment.objects.get(idempotency_key={purchase['id']!r}); "
        f"print({MARKER!r}+json.dumps({{'status':p.status,'charge_count':p.charge_count}}))",
    )
    run.check("payment approved once", payment == {"status": "APPROVED", "charge_count": 1}, payment)
    return {
        "ticket_type_id": seed["type"],
        "validator_id": seed["validator"],
        "line_id": line["id"],
        "subscription_id": sub.get("id"),
        "purchase_id": purchase["id"],
        "ticket_id": purchase["ticketId"],
        "validation": validation.get("result"),
        "disruption": disruption,
        "vehicle_type_capacity_id": capacity["id"],
        "payment": payment,
    }


def _fail(message: str) -> None:
    raise RuntimeError(message)


def wait_ready(run: Run) -> None:
    run.dc("up", "-d", "--wait", "--wait-timeout", "300", "--no-build", timeout=900)
    for api in API:
        poll(lambda a=api: http("GET", a, "/health/ready")[0] == 200, f"{api} ready")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--no-build", action="store_true", help="use metro-local images already built")
    args = parser.parse_args()

    project = f"metro-nfr027-{uuid.uuid4().hex[:8]}"
    secret_dir = Path(tempfile.mkdtemp(prefix="nfr027-secrets-"))
    backup_root = Path(tempfile.mkdtemp(prefix="nfr027-backups-"))
    run = Run(project, secret_dir)
    passenger = Passenger(f"{project}@example.invalid")
    started = datetime.now(UTC)
    error = None
    timings: dict[str, float] = {}
    evidence: dict[str, Any] = {}
    try:
        subprocess.run(("bash", INIT.as_posix()), check=True, capture_output=True, env=run.env, timeout=120)
        t0 = time.monotonic()
        run.dc(
            "up", "-d", "--wait", "--wait-timeout", "300", "--no-build" if args.no_build else "--build", timeout=3600
        )
        timings["first_up_seconds"] = round(time.monotonic() - t0, 1)
        wait_ready(run)
        data = create_known_data(run, passenger)
        evidence["known_data"] = data
        base_fp, base_rmq, base_api = fingerprints(run), rabbit_state(run), api_view(passenger, data)
        evidence["baseline"] = {
            "user_rows": {
                s: sum(v[0] for k, v in fp.items() if not k.startswith("django_")) for s, fp in base_fp.items()
            },
            "rabbitmq": base_rmq,
            "ticket_status": base_api["ticket"].get("status"),
            "inbox_items": len(base_api["inbox"]["items"]),
        }

        # (a) restart, then recreate, every stateful container.
        for phase, command in (
            ("restart", ("restart", *STATEFUL)),
            ("recreate", ("up", "-d", "--force-recreate", "--no-deps", "--wait", "--no-build", *STATEFUL)),
        ):
            ids_before = stateful_ids(run)
            t0 = time.monotonic()
            run.dc(*command, timeout=900)
            wait_ready(run)
            timings[f"{phase}_seconds"] = round(time.monotonic() - t0, 1)
            ids_after = stateful_ids(run)
            if phase == "recreate":
                run.check(
                    "recreate: every stateful container is new",
                    all(ids_before[s] != ids_after[s] for s in STATEFUL),
                    {s: [ids_before[s], ids_after[s]] for s in STATEFUL},
                )
            compare(run, phase, base_fp, fingerprints(run), (*PG, "payment-sim"))
            rmq = rabbit_state(run)
            run.check(
                f"{phase}: RabbitMQ keeps its users, exchanges, bindings and durable queues", rmq == base_rmq, rmq
            )
            view = api_view(passenger, data)
            run.check(
                f"{phase}: the API serves the same ticket, purchase, inbox, line and disruption",
                view == base_api,
                {"ticket": view["ticket"].get("status"), "inbox_items": len(view["inbox"]["items"])},
            )

        # (b) backup, refuse, destroy, restore.
        t0 = time.monotonic()
        folder = Path(run.sh("bash", BACKUP.as_posix(), "--project", project, "--out", backup_root.as_posix()).strip())
        timings["backup_seconds"] = round(time.monotonic() - t0, 1)
        backup_done = time.monotonic()
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        evidence["backup_manifest"] = {**manifest, "folder": "<scratch>/" + folder.name}
        run.check(
            "backup: every stateful service written with a checksum",
            sorted(e["service"] for e in manifest["entries"] if e["status"] == "ok") == sorted(STATEFUL),
            [(e["service"], e["status"], e.get("bytes")) for e in manifest["entries"]],
        )
        backup_fp = fingerprints(run)
        refused = subprocess.run(
            ("bash", RESTORE.as_posix(), "--project", project, "--from", folder.as_posix(), "--only", "ticketing-db"),
            capture_output=True,
            text=True,
            env=run.env,
            timeout=300,
        )
        run.check(
            "restore refuses to overwrite a non-empty database without --force",
            refused.returncode == 3 and "REFUSED" in refused.stderr,
            {"exit_code": refused.returncode, "stderr_tail": refused.stderr.strip().splitlines()[-2:]},
        )
        dry = subprocess.run(
            ("bash", RESTORE.as_posix(), "--project", project, "--from", folder.as_posix(), "--force", "--dry-run"),
            capture_output=True,
            text=True,
            env=run.env,
            timeout=300,
        )
        run.check(
            "restore --dry-run --force passes pre-flight and changes nothing", dry.returncode == 0, dry.returncode
        )
        evidence["restore_dry_run"] = dry.stderr.strip().splitlines()

        destroyed_at = time.monotonic()
        rpo_seconds = round(destroyed_at - backup_done, 1)
        run.dc("stop", "ticketing-api", "ticketing-relay", "ticketing-reconciler", "payment-sim")
        run.dc("rm", "-f", "-s", "ticketing-db", "ticketing-migrate", "payment-sim", "payment-sim-migrate")
        for volume in ("ticketing-db-data", "payment-sim-data"):
            run.sh("docker", "volume", "rm", f"{project}_{volume}")
        remaining = run.sh("docker", "volume", "ls", "-q", "--filter", f"name={project}_").split()
        run.check(
            "destroy: ticketing-db and payment-sim volumes are gone",
            not any(v.endswith(("ticketing-db-data", "payment-sim-data")) for v in remaining),
            sorted(v.removeprefix(project + "_") for v in remaining),
        )
        run.dc("up", "-d", "--wait", "--no-deps", "--no-build", "ticketing-db", timeout=600)
        run.dc("up", "-d", "--no-deps", "--no-build", "payment-sim-migrate", timeout=600)
        poll(
            lambda: "exited" in run.dc("ps", "-a", "--format", "{{.State}}", "payment-sim-migrate"),
            "payment-sim migrate",
        )
        run.dc("up", "-d", "--no-deps", "--no-build", "payment-sim", timeout=600)
        empty_ticketing = pg_fingerprint(run, "ticketing-db")
        empty_payment = fingerprints(run)["payment-sim"]
        run.check(
            "start empty: ticketing-db has no tables, payment-sim has no payments",
            not empty_ticketing and empty_payment.get("payments", [0])[0] == 0,
            {"ticketing_tables": len(empty_ticketing), "payment_rows": empty_payment.get("payments", [0])[0]},
        )
        t0 = time.monotonic()
        restore = subprocess.run(
            (
                "bash",
                RESTORE.as_posix(),
                "--project",
                project,
                "--from",
                folder.as_posix(),
                "--only",
                "ticketing-db,payment-sim",
            ),
            capture_output=True,
            text=True,
            env=run.env,
            timeout=900,
        )
        timings["restore_script_seconds"] = round(time.monotonic() - t0, 1)
        evidence["restore_output"] = restore.stderr.strip().splitlines()
        run.check("restore-dev.sh restores ticketing-db and payment-sim", restore.returncode == 0, restore.returncode)
        wait_ready(run)
        poll(
            lambda: (
                http("GET", "ticketing", f"/api/ticketing/v1/tickets/{data['ticket_id']}", None, passenger.token)[0]
                in (200, 401)
            ),
            "ticketing-api serving again",
        )
        rto_seconds = round(time.monotonic() - destroyed_at, 1)
        time.sleep(15)  # give the relay and the consumer time to (not) re-send anything
        compare(run, "after restore", backup_fp, fingerprints(run), (*PG, "payment-sim"))
        view = api_view(passenger, data)
        run.check(
            "after restore: the API serves the same ticket with its validation history, purchase, inbox, line and disruption",
            view == base_api,
            {
                "ticket": view["ticket"].get("status"),
                "validation_history": len(view["ticket"].get("validationHistory") or []),
                "state_changes": len(view["ticket"].get("stateChanges") or []),
                "inbox_items": len(view["inbox"]["items"]),
            },
        )
        outbox = run.manage(
            "ticketing-api",
            "import json; from outbox.models import OutboxEvent; from django.db.models import Count; "
            f"print({MARKER!r}+json.dumps(dict(OutboxEvent.objects.values_list('status').annotate(n=Count('id')))))",
        )
        notifications = run.manage(
            "notification-api",
            "import json; from inbox.models import InboxEvent, InboxNotification; "
            "from notifications.models import NotificationRecord; "
            f"print({MARKER!r}+json.dumps({{'inbox_events':InboxEvent.objects.count(),"
            "'inbox_notifications':InboxNotification.objects.count(),"
            "'notification_records':NotificationRecord.objects.count()}))",
        )
        run.check(
            "after restore: outbox fully published and no duplicate notification",
            set(outbox) == {"PUBLISHED"} and len(view["inbox"]["items"]) == len(base_api["inbox"]["items"]),
            {"outbox": outbox, "notification_counts": notifications},
        )
        rmq = rabbit_state(run)
        run.check(
            "after restore: no message left waiting in any queue", all(q[2] == 0 for q in rmq["queues"]), rmq["queues"]
        )
        t0 = time.monotonic()
        rabbit_restore = subprocess.run(
            ("bash", RESTORE.as_posix(), "--project", project, "--from", folder.as_posix(), "--only", "rabbitmq"),
            capture_output=True,
            text=True,
            env=run.env,
            timeout=300,
        )
        timings["rabbitmq_definitions_import_seconds"] = round(time.monotonic() - t0, 1)
        rmq_after = rabbit_state(run)
        run.check(
            "rabbitmq definitions import is idempotent on the live broker",
            rabbit_restore.returncode == 0
            and rmq_after["exchanges"] == base_rmq["exchanges"]
            and rmq_after["users"] == base_rmq["users"],
            {"exit_code": rabbit_restore.returncode, "exchanges": rmq_after["exchanges"], "users": rmq_after["users"]},
        )
        evidence["recovery_objectives"] = {
            "rpo_seconds": rpo_seconds,
            "rpo_meaning": "age of the backup when the volumes were destroyed; nothing was written in between",
            "rto_seconds": rto_seconds,
            "rto_meaning": "volumes destroyed -> empty database started -> restore-dev.sh -> ticketing API serving",
            "restore_script_seconds": timings["restore_script_seconds"],
        }
        evidence["passenger_logins"] = passenger.logins
    except Exception as exc:  # noqa: BLE001 - recorded in the evidence, then the run fails
        error = f"{type(exc).__name__}: {exc}"
        print(f"[ERROR] {error}", file=sys.stderr)
        print(run.dc("ps", "-a", check=False), file=sys.stderr)
        print(run.dc("logs", "--tail", "30", check=False)[-6000:], file=sys.stderr)
    finally:
        run.dc("--profile", "simulators", "down", "-v", "--remove-orphans", check=False, timeout=600)
        shutil.rmtree(secret_dir, ignore_errors=True)
        shutil.rmtree(backup_root, ignore_errors=True)

    def out(*cmd: str) -> str:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip()

    failed = [c for c in run.checks if c["result"] == "fail"]
    record = {
        "requirement": "NFR-027",
        "ticket": "MET-103",
        "environment": "disposable local Docker Compose (deploy/compose/compose.yml), own project; NOT the dev VM",
        "project": project,
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "finished_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "tools": {
            "docker_server": out("docker", "version", "--format", "{{.Server.Version}}"),
            "docker_compose": out("docker", "compose", "version", "--short"),
            "git_commit": out("git", "-C", ROOT.as_posix(), "rev-parse", "HEAD"),
            "git_dirty": bool(out("git", "-C", ROOT.as_posix(), "status", "--porcelain")),
        },
        "result": "pass" if not failed and not error and run.checks else "fail",
        "error": error,
        "timings_seconds": timings,
        **evidence,
        "checks_passed": len(run.checks) - len(failed),
        "checks_failed": len(failed),
        "checks": run.checks,
        "commands": run.commands,
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"NFR-027 {record['result']}: {record['checks_passed']} passed, {record['checks_failed']} failed")
    return 0 if record["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
