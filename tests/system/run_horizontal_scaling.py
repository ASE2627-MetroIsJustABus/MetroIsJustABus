# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-044 / MET-112: run the stateless HTTP APIs with two instances each and show that routing across instances
keeps results correct.

Reuses run_distributed_architecture.demonstrate() (its fixture hook: images of the Python services only) to build,
start and tear down the disposable MET-83 stack, and adds a `router` container: apps/web/nginx.conf, the passenger
app's /api proxy, in the web runner's pinned nginx base image. On the running stack (one instance each), it:
1. scale-out: `docker compose up -d --no-deps --no-recreate --scale <api>=2` for core-api, ticketing-api and
   notification-api. The first instance keeps its container id; every instance answers /health/ready.
2. routing: 60 requests per API through the router, never restarted (nginx re-resolves the service name, so Docker DNS
   gives it every instance). Each request carries a unique marker in its query string. Every marker must appear in
   exactly one instance's gunicorn access log, and every instance must have served some of them.
3. no instance-local session: a passenger logs in on core instance 1; the token works on every core, ticketing and
   notification instance. Logout on core instance 1 makes core instance 2 reject the same token (session state is in
   core's database, not in a process).
4. purchase idempotency across instances: one Idempotency-Key sent concurrently to both ticketing instances, then
   replayed through web. One purchase id, one ticket, one payment charge.
5. validation across instances: both ticketing instances validate the same one-journey ticket concurrently (three
   attempts each, started at the same instant). Exactly one attempt is accepted; the ticket has 0 journeys left.
6. instance loss: one ticketing instance is stopped while requests flow through web; failed requests and the time to
   the first success are recorded, and the purchase from step 4 is read back from the surviving instance.
7. concurrent start-up migrations: two `migrate` runs started at once against a new, empty core database (the dev
   stack runs `migrate` in the API command). Exit codes are recorded; a third run must leave every migration applied.

The validator device token lives in a secrets file that agents may not read (AGENTS.md), so step 5 authenticates the
device in-process inside each instance (as run_sync_async.py does); the request still goes through each instance's own
view, service and transaction code against the shared database. Results go to --out/results.json.

    uv run tests/system/run_horizontal_scaling.py --out docs/testing/nfr-044-horizontal-scaling
"""

import argparse
import json
import secrets
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from run_distributed_architecture import demonstrate, poll, require

SCALED = ("core-api", "ticketing-api", "notification-api")
ROUTER = "router"
# The base image of the web `runner` stage (apps/web/Dockerfile), with the same nginx settings.
ROUTER_IMAGE = (
    "nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e"
)
REPLICAS = 2
ROUTED_REQUESTS = 60
MARKER = "NFR044_JSON="
READY_PROBE = """
import json, urllib.request, urllib.error
try:
    with urllib.request.urlopen("http://localhost:8000/health/ready", timeout=10) as r:
        status = r.status
except urllib.error.HTTPError as e:
    status = e.code
except Exception as e:
    status = type(e).__name__
print("NFR044_JSON=" + json.dumps(status))
"""
# Runs inside one ticketing instance: waits for a shared start instant, then submits validations through the real
# view with the validator device authenticated in-process (the device token file is not read; see the docstring).
VALIDATE = """
import json, time, uuid
from rest_framework.test import APIClient
from common.auth import AuthenticatedValidatorDevice
client = APIClient(SERVER_NAME="localhost")
client.force_authenticate(user=AuthenticatedValidatorDevice())
time.sleep(max(0.0, {start_at} - time.time()))
answers = []
for _ in range({attempts}):
    r = client.post(
        "/api/ticketing/v1/validations",
        {{"ticketId": "{ticket}", "validatorId": "{validator}", "usedAt": "{used_at}"}},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    body = r.json()
    answers.append({{"status": r.status_code, "result": body.get("result"), "reason": body.get("reason")}})
print("NFR044_JSON=" + json.dumps(answers))
"""


def now() -> str:
    return datetime.now(UTC).isoformat()


def docker(*args: str, timeout: int = 300) -> str:
    result = subprocess.run(("docker", *args), capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"docker {args[0]} failed ({result.returncode}): {result.stderr[-2000:]}")
    return result.stdout.strip()


def marked(output: str) -> Any:
    return json.loads(next(line.removeprefix(MARKER) for line in output.splitlines() if line.startswith(MARKER)))


class Stack:
    def __init__(self, project: str, dc: Callable[..., str]) -> None:
        self.project = project
        self.dc = dc

    def instances(self, service: str) -> list[str]:
        """Running container ids of a service, ordered by Compose container number."""
        ids = docker(
            "ps", "-q",
            "--filter", f"label=com.docker.compose.project={self.project}",
            "--filter", f"label=com.docker.compose.service={service}",
        )  # fmt: skip
        require(bool(ids), f"No running container for {service}")
        numbered = [
            (
                int(
                    docker("inspect", "--format", '{{index .Config.Labels "com.docker.compose.container-number"}}', cid)
                ),
                cid,
            )
            for cid in ids.split()
        ]
        return [cid for _, cid in sorted(numbered)]

    def identity(self, cid: str) -> dict[str, Any]:
        name, image_id, started, ip = docker(
            "inspect",
            "--format",
            "{{.Name}}|{{.Image}}|{{.State.StartedAt}}|{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
            cid,
        ).split("|")
        return {
            "container_id": cid[:12],
            "name": name.lstrip("/"),
            "image_id": image_id,
            "started_at": started,
            "ip": ip,
        }

    def ready(self, cid: str) -> int | str:
        return marked(docker("exec", cid, "python", "-c", READY_PROBE, timeout=60))

    def base(self, cid: str) -> str:
        return "http://" + docker("port", cid, "8000").splitlines()[0]

    def web(self) -> str:
        return "http://" + docker("port", self.instances(ROUTER)[0], "8080").splitlines()[0]

    def shell(self, cid: str, code: str) -> Any:
        return marked(docker("exec", cid, "python", "manage.py", "shell", "-c", code, timeout=120))

    def logs(self, cid: str) -> str:
        result = subprocess.run(("docker", "logs", cid), capture_output=True, text=True, timeout=60)
        return result.stdout + result.stderr


def http(base: str, method: str, path: str, body: dict | None = None, **headers: str) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    request = Request(base + path, data=data, method=method, headers={"Content-Type": "application/json", **headers})
    try:
        with urlopen(request, timeout=15) as response:  # noqa: S310  # local disposable stack
            raw = response.read().decode()
            try:
                return response.status, json.loads(raw) if raw else None
            except ValueError:  # plain-text answers such as nginx's /health/live
                return response.status, raw
    except HTTPError as error:
        return error.code, error.read().decode()[:300]
    except (URLError, TimeoutError, OSError) as error:
        return 0, type(error).__name__


def scale_out(stack: Stack) -> dict[str, Any]:
    before = {service: [stack.identity(c) for c in stack.instances(service)] for service in SCALED}
    require(all(len(v) == 1 for v in before.values()), f"Expected one instance each before scaling: {before}")
    scale = [arg for service in SCALED for arg in ("--scale", f"{service}={REPLICAS}")]
    started = time.monotonic()
    stack.dc("up", "-d", "--no-deps", "--no-recreate", *scale, *SCALED, timeout=300)
    for service in SCALED:
        poll(lambda s=service: len(stack.instances(s)) == REPLICAS, f"{service} did not reach {REPLICAS} instances")
        for cid in stack.instances(service):
            poll(lambda c=cid: stack.ready(c) == 200, f"{service} instance {cid[:12]} not ready", timeout=120)
    after = {service: [stack.identity(c) for c in stack.instances(service)] for service in SCALED}
    for service in SCALED:
        ids = {i["container_id"] for i in after[service]}
        require(len(ids) == REPLICAS, f"{service}: instances are not distinct containers")
        require(before[service][0] in after[service], f"{service}: scale-out replaced the first instance")
        require(len({i["image_id"] for i in after[service]}) == 1, f"{service}: instances run different images")
    return {
        "command": "docker compose up -d --no-deps --no-recreate "
        + " ".join(f"--scale {s}={REPLICAS}" for s in SCALED)
        + " "
        + " ".join(SCALED),
        "ready_after_s": round(time.monotonic() - started, 1),
        "before": before,
        "after": after,
        "first_instance_unchanged": True,
        "readiness": {s: [stack.ready(c) for c in stack.instances(s)] for s in SCALED},
    }


def routing(stack: Stack, run: str, token: str) -> dict[str, Any]:
    web = stack.web()
    paths = {
        "core-api": ("/api/core/v1/lines", {}),
        "ticketing-api": ("/api/ticketing/v1/ticket-types", {}),
        "notification-api": ("/api/notifications/v1/inbox", {"Authorization": f"Bearer {token}"}),
    }
    # nginx caches the resolved addresses for 10 s (apps/web/nginx.conf); wait until it has seen the new instances.
    time.sleep(11)
    result: dict[str, Any] = {
        "through": "router: apps/web/nginx.conf in the web runner base image, never restarted",
        "requests_per_api": ROUTED_REQUESTS,
    }
    for service, (path, headers) in paths.items():
        markers = [f"nfr044-{run}-{service}-{i}" for i in range(ROUTED_REQUESTS)]
        statuses = [http(web, "GET", f"{path}?nfr044={m}", **headers)[0] for m in markers]
        require(all(s == 200 for s in statuses), f"{service}: not every routed request succeeded: {statuses}")
        instances = stack.instances(service)
        logs = {cid: stack.logs(cid) for cid in instances}
        served = {cid[:12]: sum(f"nfr044={m} " in text for m in markers) for cid, text in logs.items()}
        per_marker = [sum(f"nfr044={m} " in text for text in logs.values()) for m in markers]
        require(all(n == 1 for n in per_marker), f"{service}: a request was not served by exactly one instance")
        require(all(n > 0 for n in served.values()), f"{service}: an instance received no routed request: {served}")
        result[service] = {"path": path, "statuses": sorted(set(statuses)), "served_per_instance": served}
    return result


def sessions(stack: Stack, run: str, password: str, email: str) -> tuple[dict[str, Any], str]:
    core = [stack.base(c) for c in stack.instances("core-api")]
    status, login = http(core[0], "POST", "/api/core/v1/auth/login", {"email": email, "password": password})
    require(status == 200, f"login on core instance 1 failed: {status}")
    token = login["accessToken"]
    auth = {"Authorization": f"Bearer {token}"}
    checks: dict[str, list[int]] = {}
    for service, path in (
        ("core-api", "/api/core/v1/auth/session"),
        ("ticketing-api", "/api/ticketing/v1/tickets"),
        ("notification-api", "/api/notifications/v1/inbox"),
    ):
        checks[service] = [http(stack.base(c), "GET", path, **auth)[0] for c in stack.instances(service)]
        require(all(s == 200 for s in checks[service]), f"{service}: token not accepted on every instance: {checks}")
    # A second passenger session, ended on instance 1 and checked on instance 2.
    status, second = http(core[0], "POST", "/api/core/v1/auth/login", {"email": email, "password": password})
    require(status == 200, "second login failed")
    second_auth = {"Authorization": f"Bearer {second['accessToken']}"}
    before = http(core[1], "GET", "/api/core/v1/auth/session", **second_auth)[0]
    logout = http(core[0], "POST", "/api/core/v1/auth/logout", **second_auth)[0]
    after = http(core[1], "GET", "/api/core/v1/auth/session", **second_auth)[0]
    require(
        (before, logout, after) == (200, 204, 401), f"logout not seen by the other instance: {before, logout, after}"
    )
    return {
        "login_on": "core-api instance 1",
        "token_accepted_per_instance": checks,
        "logout_on_instance_1_seen_by_instance_2": {
            "session_before_logout_on_instance_2": before,
            "logout_on_instance_1": logout,
            "session_after_logout_on_instance_2": after,
        },
    }, token


def purchase_across_instances(stack: Stack, token: str) -> dict[str, Any]:
    ticketing = [stack.base(c) for c in stack.instances("ticketing-api")]
    _, catalogue = http(ticketing[0], "GET", "/api/ticketing/v1/ticket-types")
    ticket_type = next(t for t in catalogue["results"] if t["code"] == "NFR044")
    key = str(uuid.uuid4())
    body = {
        "ticketTypeId": ticket_type["id"],
        "expectedPriceCents": ticket_type["priceCents"],
        "paymentMethodToken": "sim_approve",
    }
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": key}
    barrier = threading.Barrier(len(ticketing))

    def send(base: str) -> tuple[int, Any]:
        barrier.wait()
        return http(base, "POST", "/api/ticketing/v1/purchases", body, **headers)

    with ThreadPoolExecutor(len(ticketing)) as pool:
        concurrent = list(pool.map(send, ticketing))
    replay = http(stack.web(), "POST", "/api/ticketing/v1/purchases", body, **headers)
    answers = [*concurrent, replay]
    require(all(s in (200, 201, 202) for s, _ in answers), f"unexpected purchase answers: {answers}")
    ids = {b["id"] for _, b in answers}
    require(len(ids) == 1, f"one key produced several purchases: {ids}")
    purchase_id = ids.pop()
    poll(
        lambda: (
            http(
                stack.web(), "GET", f"/api/ticketing/v1/purchases/{purchase_id}", **{"Authorization": f"Bearer {token}"}
            )[1]["status"]
            == "COMPLETED"
        ),
        "purchase did not complete",
    )
    counts = stack.shell(
        stack.instances("ticketing-api")[1],
        "import json; from purchases.models import Purchase; from tickets.models import Ticket\n"
        f"p = Purchase.objects.filter(idempotency_key='{key}')\n"
        f"print('{MARKER}' + json.dumps({{'purchases': p.count(), 'tickets': Ticket.objects.filter(purchase_id='{purchase_id}').count(),"
        f"'ticket_id': str(Ticket.objects.get(purchase_id='{purchase_id}').id)}}))",
    )
    payment = stack.shell(
        stack.instances("payment-sim")[0],
        "import json; from payments.models import Payment\n"
        f"p = Payment.objects.get(idempotency_key='{purchase_id}')\n"
        f"print('{MARKER}' + json.dumps({{'status': p.status, 'charge_count': p.charge_count, 'request_count': p.request_count}}))",
    )
    require(counts["purchases"] == 1 and counts["tickets"] == 1, f"duplicate purchase effects: {counts}")
    require(
        payment["charge_count"] == 1 and payment["status"] == "APPROVED", f"payment charged more than once: {payment}"
    )
    return {
        "idempotency_key": key,
        "concurrent_answers_per_instance": [
            {"status": s, "purchase_id": b["id"], "state": b["status"]} for s, b in concurrent
        ],
        "replay_through_web": {"status": replay[0], "purchase_id": replay[1]["id"]},
        "purchase_id": purchase_id,
        "database": {k: v for k, v in counts.items() if k != "ticket_id"},
        "payment": payment,
        "ticket_id": counts["ticket_id"],
    }


def validation_across_instances(stack: Stack, ticket_id: str) -> dict[str, Any]:
    instances = stack.instances("ticketing-api")
    setup = stack.shell(
        instances[0],
        "import json, uuid; from tickets.models import Ticket, Validator\n"
        "v = Validator.objects.create(stop_id=uuid.uuid4(), code='NFR044-' + uuid.uuid4().hex[:6])\n"
        f"t = Ticket.objects.get(id='{ticket_id}')\n"
        f"print('{MARKER}' + json.dumps({{'validator': str(v.id), 'remaining_before': t.remaining_journeys, 'status_before': t.status}}))",
    )
    require(setup["remaining_before"] == 1, f"expected a one-journey ticket: {setup}")
    used_at = (datetime.now(UTC) + timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    start_at = time.time() + 8  # after both `docker exec` processes have started Django
    code = VALIDATE.format(
        ticket=ticket_id, validator=setup["validator"], used_at=used_at, start_at=start_at, attempts=3
    )
    with ThreadPoolExecutor(len(instances)) as pool:
        per_instance = list(pool.map(lambda cid: stack.shell(cid, code), instances))
    answers = [a for answers in per_instance for a in answers]
    accepted = [a for a in answers if a["result"] == "ACCEPTED"]
    require(all(a["status"] == 200 for a in answers), f"validation request failed: {answers}")
    require(len(accepted) == 1, f"expected exactly one accepted validation across instances: {answers}")
    final = stack.shell(
        instances[1],
        "import json; from tickets.models import Ticket, ValidationAttempt\n"
        f"t = Ticket.objects.get(id='{ticket_id}')\n"
        f"a = ValidationAttempt.objects.filter(ticket_id='{ticket_id}')\n"
        f"print('{MARKER}' + json.dumps({{'remaining_after': t.remaining_journeys, 'status_after': t.status,"
        "'attempts': a.count(), 'accepted': a.filter(result='ACCEPTED').count()}))",
    )
    require(final["remaining_after"] == 0 and final["accepted"] == 1, f"ticket state inconsistent: {final}")
    require(final["attempts"] == len(answers), f"attempt history does not match the answers: {final}")
    return {
        "ticket_id": ticket_id,
        "attempts_per_instance": 3,
        "answers_per_instance": {cid[:12]: a for cid, a in zip(instances, per_instance)},
        "accepted_total": len(accepted),
        "before": {k: v for k, v in setup.items() if k != "validator"},
        "after": final,
    }


def instance_loss(stack: Stack, token: str, purchase_id: str) -> dict[str, Any]:
    instances = stack.instances("ticketing-api")
    victim = instances[1]
    web = stack.web()
    outcomes: list[tuple[float, int]] = []
    stop_at: list[float] = []
    stopper = threading.Timer(2.0, lambda: (stop_at.append(time.monotonic()), docker("stop", victim)))
    started = time.monotonic()
    stopper.start()
    while time.monotonic() - started < 25:
        status, _ = http(web, "GET", "/api/ticketing/v1/ticket-types")
        outcomes.append((time.monotonic() - started, status))
        time.sleep(0.1)
    stopper.join()
    stopped = stop_at[0] - started
    after_stop = [(t, s) for t, s in outcomes if t >= stopped]
    failures = [s for _, s in after_stop if s != 200]
    last_failure = max((t for t, s in after_stop if s != 200), default=None)
    auth = {"Authorization": f"Bearer {token}"}
    read_back = http(web, "GET", f"/api/ticketing/v1/purchases/{purchase_id}", **auth)
    require(
        read_back[0] == 200 and read_back[1]["status"] == "COMPLETED", f"purchase lost with the instance: {read_back}"
    )
    require(after_stop[-1][1] == 200, "requests through web did not recover after the instance stopped")
    docker("start", victim)
    poll(lambda: stack.ready(victim) == 200, "restarted ticketing instance not ready", timeout=120)
    return {
        "stopped_instance": victim[:12],
        "stopped_at_s": round(stopped, 2),
        "requests_before_stop": sum(1 for t, _ in outcomes if t < stopped),
        "requests_after_stop": len(after_stop),
        "failed_after_stop": len(failures),
        "failure_statuses": sorted(set(failures)),
        "last_failure_after_stop_s": None if last_failure is None else round(last_failure - stopped, 2),
        "purchase_read_back_from_survivor": {"status": read_back[0], "state": read_back[1]["status"]},
        "restarted_instance_ready": True,
    }


def concurrent_migrations(stack: Stack, run: str) -> dict[str, Any]:
    database = f"nfr044_{run}"
    db = stack.instances("core-db")[0]
    instances = stack.instances("core-api")
    docker("exec", db, "createdb", "-U", "core", database)
    start_at = time.time() + 3

    def migrate(cid: str) -> dict[str, Any]:
        time.sleep(max(0.0, start_at - time.time()))
        started = time.monotonic()
        result = subprocess.run(
            ("docker", "exec", "-e", f"POSTGRES_DB={database}", cid, "python", "manage.py", "migrate", "--noinput"),
            capture_output=True, text=True, timeout=300,
        )  # fmt: skip
        last = (result.stderr or result.stdout).strip().splitlines()[-1:] if result.returncode else []
        return {
            "instance": cid[:12],
            "exit_code": result.returncode,
            "seconds": round(time.monotonic() - started, 1),
            "last_error_line": last,
        }

    try:
        with ThreadPoolExecutor(len(instances)) as pool:
            concurrent = list(pool.map(migrate, instances))
        start_at = time.time()
        rerun = migrate(instances[0])
        plan = docker(
            "exec", "-e", f"POSTGRES_DB={database}", instances[0], "python", "manage.py", "showmigrations", "--plan"
        )  # fmt: skip
    finally:
        docker("exec", db, "dropdb", "-U", "core", database)
    pending = [line for line in plan.splitlines() if line.strip().startswith("[ ]")]
    applied = [line for line in plan.splitlines() if line.strip().startswith("[X]")]
    require(rerun["exit_code"] == 0 and not pending, f"migrations not complete after a re-run: {pending}")
    return {
        "database": "new empty core database, dropped afterwards",
        "command": "docker exec -e POSTGRES_DB=<new db> <core-api instance> python manage.py migrate --noinput",
        "concurrent_runs": concurrent,
        "both_concurrent_runs_succeeded": all(r["exit_code"] == 0 for r in concurrent),
        "rerun": rerun,
        "applied_after_rerun": len(applied),
        "pending_after_rerun": len(pending),
    }


def start_router(ctx: dict[str, Any]) -> dict[str, Any]:
    """Run apps/web/nginx.conf (the passenger app's /api proxy) in the web runner's base image on the stack network.

    The web image itself is not built: its npm and Playwright stages need registry access that the run environment
    may not have. Only the static assets differ; the /api/* proxy configuration is the committed file.
    """
    project = ctx["project"]
    conf = ctx["context"] / "apps/web/nginx.conf"
    cid = docker(
        "run", "-d", "--name", f"{project}-{ROUTER}", "--network", f"{project}_default",
        "--label", f"com.docker.compose.project={project}",
        "--label", f"com.docker.compose.service={ROUTER}",
        "--label", "com.docker.compose.container-number=1",
        "-e", "NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1", "-e", "NGINX_ENVSUBST_FILTER=^NGINX_LOCAL_RESOLVERS$",
        "-v", f"{conf}:/etc/nginx/templates/default.conf.template:ro",
        "-p", "127.0.0.1::8080", ROUTER_IMAGE,
    )  # fmt: skip
    base = "http://" + docker("port", cid, "8080").splitlines()[0]
    poll(lambda: http(base, "GET", "/health/live")[0] == 200, "router did not start")
    return {"container_id": cid[:12], "image": ROUTER_IMAGE, "config": "apps/web/nginx.conf"}


def scenarios(out_dir: Path, ctx: dict[str, Any]) -> None:
    project = ctx["project"]
    stack = Stack(project, ctx["dc"])
    run = uuid.uuid4().hex[:8]
    results: dict[str, Any] = {
        "requirement": "NFR-044",
        "linear": "MET-112",
        "environment": "disposable local Docker Compose (MET-83 stack); NOT shared dev",
        "project": project,
        "replicas_per_api": REPLICAS,
        "replica_count_is_a_target": False,
        "started_at": now(),
    }
    try:
        results["router"] = start_router(ctx)
        results["ticket_type"] = ctx["shell"](
            "ticketing-api",
            "import json; from ticket_types.models import TicketType; "
            "t=TicketType.objects.create(code='NFR044',name='NFR-044 single',description='One journey',"
            "price_cents=150,currency='EUR',terms={'journeys':1}); "
            "print('MET83_JSON='+json.dumps({'id':str(t.id),'journeys':t.terms['journeys']}))",
        )
        password = "nfr044-" + secrets.token_hex(12)  # in memory only
        email = f"nfr044-{run}@example.invalid"
        web = stack.web()
        status, _ = http(
            web, "POST", "/api/core/v1/auth/register", {"email": email, "password": password, "fullName": "NFR044"}
        )
        require(status == 201, f"register failed: {status}")
        results["1_scale_out"] = scale_out(stack)
        results["3_sessions"], token = sessions(stack, run, password, email)
        results["2_routing"] = routing(stack, run, token)
        results["4_purchase_idempotency"] = purchase_across_instances(stack, token)
        results["5_validation"] = validation_across_instances(stack, results["4_purchase_idempotency"]["ticket_id"])
        results["6_instance_loss"] = instance_loss(stack, token, results["4_purchase_idempotency"]["purchase_id"])
        results["7_concurrent_migrations"] = concurrent_migrations(stack, run)
        results["result"] = "passed"
    except Exception as exc:  # noqa: BLE001  # keep partial evidence, then fail the run
        results["result"] = "failed"
        results["error"] = str(exc)[-2000:]
        raise
    finally:
        subprocess.run(("docker", "rm", "-f", f"{project}-{ROUTER}"), capture_output=True, timeout=60)
        results["finished_at"] = now()
        (out_dir / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        print(f"Evidence: {out_dir / 'results.json'} ({results.get('result')})", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "results.json").exists(), "Choose a new --out directory; evidence is never overwritten")
    # The runner's own evidence holds a SHA-256 source manifest that gitleaks reports as generic API keys,
    # so it is written outside the committed evidence folder.
    stack_evidence = Path(tempfile.mkdtemp(prefix="nfr044-")) / "stack-evidence.json"
    print(f"MET-83 stack evidence: {stack_evidence}", flush=True)
    demonstrate(stack_evidence, fixture_hook=lambda ctx: scenarios(out, ctx))
