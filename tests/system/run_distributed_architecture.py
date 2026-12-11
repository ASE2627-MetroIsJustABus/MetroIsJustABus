# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-001/002: real HTTP -> payment -> outbox -> AMQP -> passenger inbox.

Run with uv run tests/system/run_distributed_architecture.py --evidence <new.json>.
Only task-owned Compose resources are removed, including on failure. No shared deployment is changed.
"""

import argparse
import hashlib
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
from typing import Any  # Any: heterogeneous Docker/HTTP/evidence JSON
from urllib.error import URLError
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "tests/system/distributed-architecture.compose.yml"
MARKER = "MET83_JSON="


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def poll(check: Callable[[], bool], description: str, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except (URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(0.25)
    raise TimeoutError(description)


def demonstrate(
    evidence_path: Path,
    after: Callable[[str], None] | None = None,
    *,
    verify_contracts: bool = False,
    contract_candidate: str | None = None,
    verify_service_auth: bool = False,
    fixture_hook: Callable[[dict[str, Any]], None] | None = None,
    verify_independence: bool = False,
    on_stack: Callable[[str, Callable[..., str]], None] | None = None,
) -> None:
    """Run the demonstration. `after(compose_project)` runs on the healthy stack before teardown (MET-118 ZAP).

    `on_stack(compose_project, dc)` also runs there and gets this runner's `docker compose` command, so a caller can
    rebuild or recreate one service with the generated inputs (MET-85).
    """
    require(not evidence_path.exists(), "Choose a new evidence path; existing evidence is never overwritten")
    screenshot_path = evidence_path.with_suffix(".png")
    require(not screenshot_path.exists(), "Choose a new evidence/screenshot path")
    if fixture_hook:
        prefix, requirement = "data01", "NFR-081"
    elif verify_service_auth:
        prefix, requirement = "met116", "NFR-053"
    elif verify_contracts:
        prefix, requirement = "met132", "NFR-083"
    elif verify_independence:
        prefix, requirement = "met84", "NFR-002"
    else:
        prefix, requirement = "met83", "NFR-001"
    run_id = f"{prefix}-{uuid.uuid4().hex[:12]}"
    evidence: dict[str, Any] = {
        "requirement": requirement,
        "environment": "disposable local Docker Compose; NOT shared dev",
        "started_at": datetime.now(UTC).isoformat(),
        "project": run_id,
        "commands": [],
        "result": "incomplete",
    }
    sensitive: list[str] = []

    def redact(value: str) -> str:
        for secret in sensitive:
            value = value.replace(secret, "<redacted>")
        return value

    with tempfile.TemporaryDirectory(prefix=f"{run_id}-") as scratch:
        scratch_path = Path(scratch).resolve()
        require(scratch_path.parent == Path(tempfile.gettempdir()).resolve(), "Unexpected temporary directory")
        env = dict(os.environ)
        # Ignore inherited Compose settings; this runner owns its file, project, and generated inputs.
        for name in list(env):
            if name.startswith(("COMPOSE_", "DEMO_")):
                del env[name]
        # Compose must not load a live checkout's dotenv file either.
        empty_env = scratch_path / "compose-empty"
        empty_env.write_bytes(b"")

        def command(*args: str, check: bool = True, timeout: int = 120, input_text: str | None = None) -> str:
            result = subprocess.run(
                args, cwd=scratch, env=env, input=input_text, capture_output=True, text=True, timeout=timeout
            )
            evidence["commands"].append({"argv": list(args), "exit_code": result.returncode})
            if check and result.returncode:
                raise RuntimeError(
                    redact(f"Command failed ({result.returncode}): {list(args)}\n{result.stderr[-5000:]}")
                )
            return result.stdout.strip()

        compose = ("docker", "compose", "--env-file", str(empty_env), "--project-name", run_id, "--file", str(COMPOSE))

        def dc(*args: str, **kwargs: Any) -> str:
            return command(*compose, *args, **kwargs)

        def healthy_command(*args: str) -> bool:
            dc(*args, check=False)
            return evidence["commands"][-1]["exit_code"] == 0

        def shell(service: str, code: str) -> dict[str, Any]:
            output = dc("exec", "-T", service, "python", "manage.py", "shell", "-c", code)
            return json.loads(
                next(line.removeprefix(MARKER) for line in output.splitlines() if line.startswith(MARKER))
            )

        def purchase_totals() -> dict[str, int]:
            ticketing_counts = shell(
                "ticketing-api",
                "import json; from purchases.models import Purchase; "
                "from tickets.models import Ticket; from outbox.models import OutboxEvent; "
                "print('MET83_JSON='+json.dumps({"
                "'purchases':Purchase.objects.count(),"
                "'tickets':Ticket.objects.count(),"
                "'outbox_events':OutboxEvent.objects.count()}))",
            )
            notification_counts = shell(
                "notification-api",
                "import json; from inbox.models import InboxEvent, InboxNotification; "
                "from notifications.models import NotificationRecord; "
                "print('MET83_JSON='+json.dumps({"
                "'inbox_events':InboxEvent.objects.count(),"
                "'inbox_notifications':InboxNotification.objects.count(),"
                "'notifications':NotificationRecord.objects.count()}))",
            )
            return {
                "payments": shell(
                    "payment-sim",
                    "import json; from payments.models import Payment; "
                    "print('MET83_JSON='+json.dumps({'count':Payment.objects.count()}))",
                )["count"],
                **ticketing_counts,
                **notification_counts,
            }

        def container_identity(service: str) -> dict[str, Any]:
            raw = command(
                "docker",
                "inspect",
                "--format",
                "{{json .Id}}|{{json .Image}}|{{json .Config.Image}}|{{json .State.Pid}}|{{json .State.Running}}",
                dc("ps", "-q", service),
            )
            identity = json.loads("[" + raw.replace("|", ",") + "]")
            require(identity[4], f"{service} is not running")
            return dict(zip(("id", "image_id", "image", "pid", "running"), identity))

        try:
            evidence["revision"] = command("git", "-C", str(ROOT), "rev-parse", "HEAD")
            evidence["branch"] = command("git", "-C", str(ROOT), "branch", "--show-current")
            evidence["working_tree"] = command("git", "-C", str(ROOT), "status", "--porcelain=v1", "-uall")
            evidence["docker_server"] = command("docker", "version", "--format", "{{.Server.Version}}")
            # Build from allowlisted component source, never the whole live workspace.
            # This excludes existing dotenv files, keys, secrets, virtualenvs and unrelated local data.
            context = scratch_path / "context"
            files = command(
                "git",
                "-C",
                str(ROOT),
                "ls-files",
                "--cached",
                "--others",
                "--exclude-standard",
                "-z",
                "--",
                "apps/ticketing-service",
                "apps/notification-service",
                "apps/core-backend",
                "apps/web",
                "simulators/payment-sim",
                "simulators/validator-sim",
                "packages/metro_common",
                "contracts",
                ".dockerignore",
            ).split("\0")
            manifest = {}
            for name in filter(None, files):
                path = Path(name)
                if any(p.lower() in {"secrets", ".venv", "__pycache__", ".git"} for p in path.parts):
                    continue
                if path.name.startswith(".env") or path.name.endswith(".env") or path.suffix in {".pem", ".key"}:
                    continue
                source = ROOT / path
                require(not source.is_symlink(), f"Symlinks are not allowed in the build snapshot: {path}")
                data = source.read_bytes()
                manifest[name] = hashlib.sha256(data).hexdigest()
                destination = context / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
            evidence["source_sha256"] = manifest
            if contract_candidate:
                sys.path.insert(0, str(ROOT))
                from contracts.deployed.gate import apply_candidate

                evidence["initial_candidate_overlay"] = apply_candidate(context, contract_candidate)
            evidence["demonstration_sha256"] = {
                str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (Path(__file__), COMPOSE)
            }
            secret_dir = scratch_path / "generated"
            secret_dir.mkdir()
            generated: dict[str, str] = {}
            for name in (
                "app_key",
                "core_password",
                "ticketing_password",
                "notification_password",
                "payment_token",
                "validator_token",
                "rabbit_password",
                "browser_password",
            ):
                value = secrets.token_hex(32)
                generated[name] = value
                sensitive.append(value)
                (secret_dir / name).write_text(value, encoding="utf-8")
                if name == "rabbit_password":
                    env["DEMO_RABBIT_PASSWORD"] = value
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            (secret_dir / "jwt_private").write_bytes(
                key.private_bytes(
                    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
                )
            )
            (secret_dir / "jwt_public").write_bytes(
                key.public_key().public_bytes(
                    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
                )
            )
            browser_dir = scratch_path / "browser"
            browser_dir.mkdir()
            browser_dir.chmod(0o777)
            env.update(
                DEMO_TAG=f"{evidence['revision'][:12]}-{run_id}",
                DEMO_BUILD_CONTEXT=context.as_posix(),
                DEMO_SECRET_DIR=secret_dir.as_posix(),
                DEMO_BROWSER_DIR=browser_dir.as_posix(),
                DEMO_EMAIL=f"{run_id}@example.invalid",
                DEMO_DATA01_TARGET=run_id if fixture_hook else "",
            )
            dc("config", "--quiet")
            print("Building existing application Dockerfiles from the isolated source snapshot...", flush=True)
            build_services = ["core-api", "ticketing-api", "notification-api", "payment-sim"]
            if not fixture_hook:
                build_services += ["web", "browser"]
            dc("build", *build_services, timeout=1200)
            dc("up", "-d", "core-db", "ticketing-db", "notification-db", "rabbitmq")
            for service, user in (
                ("core-db", "core"),
                ("ticketing-db", "ticketing"),
                ("notification-db", "notification"),
            ):
                poll(
                    lambda s=service, u=user: (
                        "accepting connections" in dc("exec", "-T", s, "pg_isready", "-U", u, check=False)
                    ),
                    f"{service} did not become ready",
                )
            poll(
                lambda: healthy_command(
                    "exec", "-T", "rabbitmq", "rabbitmq-diagnostics", "-q", "check_port_connectivity"
                ),
                "RabbitMQ did not become ready",
            )
            for service in ("core-api", "payment-sim", "ticketing-api", "notification-api"):
                dc("run", "--rm", "-T", service, "python", "manage.py", "migrate", "--noinput")
            seed = (
                ""
                if fixture_hook
                else dc(
                    "run",
                    "--rm",
                    "-T",
                    "ticketing-api",
                    "python",
                    "manage.py",
                    "shell",
                    "-c",
                    "from ticket_types.models import TicketType; "
                    "t=TicketType.objects.create(code='DEMO',name='Demo single',description='One journey',"
                    "price_cents=150,currency='EUR',terms={'journeys':1}); print('MET83_TYPE='+str(t.id))",
                )
            )
            type_id = (
                ""
                if fixture_hook
                else next(
                    line.removeprefix("MET83_TYPE=") for line in seed.splitlines() if line.startswith("MET83_TYPE=")
                )
            )
            dc(
                "up",
                "-d",
                "core-api",
                "payment-sim",
                "ticketing-api",
                "notification-api",
                "notification-consumer",
                *([] if fixture_hook else ["web"]),
            )
            poll(
                lambda: healthy_command(
                    "exec",
                    "-T",
                    "payment-sim",
                    "python",
                    "-c",
                    "from urllib.request import urlopen; urlopen('http://localhost:8000/health/ready',timeout=3)",
                ),
                "Payment API did not become ready",
            )
            urls = {s: "http://" + dc("port", s, "8000") for s in ("core-api", "ticketing-api", "notification-api")}
            token = ""

            def http(service: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
                headers = {"X-Correlation-Id": run_id}
                if token:
                    headers["Authorization"] = f"Bearer {token}"
                if body is not None:
                    headers.update({"Content-Type": "application/json", "Idempotency-Key": str(uuid.uuid4())})
                request = Request(
                    urls[service] + path, data=json.dumps(body).encode() if body else None, headers=headers
                )
                with urlopen(request, timeout=5) as response:
                    return response.status, json.load(response)

            for service in urls:
                poll(lambda s=service: http(s, "/health/ready")[0] == 200, f"{service} HTTP readiness failed")
            if not fixture_hook:
                poll(
                    lambda: healthy_command(
                        "exec", "-T", "web", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/health/ready"
                    ),
                    "Passenger web assets did not become ready",
                )
            if verify_independence:
                # Owning-service fixture setup, not an inter-service database call.
                line = shell(
                    "core-api",
                    "import json; from network.models import Line; "
                    "line=Line.objects.create(code='MET84',name='Component boundary demonstration'); "
                    "print('MET83_JSON='+json.dumps({'id':str(line.id),'code':line.code}))",
                )
                status, network = http("core-api", "/api/core/v1/lines")
                require(
                    status == 200 and any(row["id"] == line["id"] for row in network["results"]),
                    "Core network API did not serve its persisted line",
                )
                evidence["core_domain_http"] = {"status": status, "body": network, "fixture": line}

                observed = ("web", "core-api", "core-db", "ticketing-api", "ticketing-db")
                before = {service: container_identity(service) for service in observed}
                print(
                    "NFR-002: independently building/recreating ticketing; recording web/core identities...", flush=True
                )
                dc("build", "ticketing-api", timeout=900)

                def network_ip(service: str) -> str:
                    return command(
                        "docker",
                        "inspect",
                        "--format",
                        "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                        dc("ps", "-q", service),
                    )

                urls["web"] = "http://" + dc("port", "web", "8080")
                require(
                    http("web", "/api/ticketing/v1/ticket-types?limit=1")[0] == 200, "Initial web proxy call failed"
                )
                old_ip = network_ip("ticketing-api")
                dc("rm", "--stop", "--force", "ticketing-api")
                # Explicitly reserve the released address; do not rely on IPAM allocation order.
                # The labels make this owned placeholder an orphan that `down` also removes.
                placeholder = command(
                    "docker", "run", "-d", "--network", f"{run_id}_default", "--ip", old_ip,
                    "--label", f"com.docker.compose.project={run_id}",
                    "--label", "com.docker.compose.service=ip-placeholder",
                    "alpine:3", "sleep", "900",
                )  # fmt: skip
                try:
                    placeholder_ip = command(
                        "docker", "inspect", "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                        placeholder,
                    )  # fmt: skip
                    require(placeholder_ip == old_ip, "Placeholder did not reserve the old ticketing IP")
                    dc("up", "-d", "--no-deps", "ticketing-api")
                    new_ip = network_ip("ticketing-api")
                    require(new_ip != old_ip, f"Ticketing API kept its address {old_ip}; the IP-change test is void")
                    # A recreated container receives a fresh ephemeral loopback port.
                    urls["ticketing-api"] = "http://" + dc("port", "ticketing-api", "8000")
                    urls["web"] = "http://" + dc("port", "web", "8080")
                    poll(
                        lambda: http("ticketing-api", "/health/ready")[0] == 200, "Recreated ticketing API is not ready"
                    )
                    # Through the unchanged web container (no nginx reload): nginx must resolve the new address.
                    web_attempts: list[str] = []

                    def through_web() -> bool:
                        try:
                            status, body = http("web", "/api/ticketing/v1/ticket-types?limit=1")
                            ok = status == 200 and any(row["id"] == type_id for row in body["results"])
                        except (URLError, TimeoutError, OSError) as exc:
                            web_attempts.append(type(exc).__name__ + ": " + str(exc)[:120])
                            return False
                        return ok

                    started = time.monotonic()
                    reached = False
                    try:
                        poll(through_web, "Web proxy did not reach the recreated ticketing API", timeout=30)
                        reached = True
                    finally:
                        evidence["upstream_address_change"] = {
                            "old_ip": old_ip,
                            "placeholder_ip": placeholder_ip,
                            "new_ip": new_ip,
                            "web_call_succeeded": reached,
                            "web_wait_s": round(time.monotonic() - started, 1),
                            "failed_attempts_through_web": len(web_attempts),
                            "last_failure": web_attempts[-1] if web_attempts else None,
                        }
                finally:
                    command("docker", "rm", "-f", placeholder)
                poll(lambda: http("ticketing-api", "/health/ready")[0] == 200, "Recreated ticketing API is not ready")
                status, catalogue = http("ticketing-api", "/api/ticketing/v1/ticket-types")
                require(
                    status == 200 and any(row["id"] == type_id for row in catalogue["results"]),
                    "Recreated ticketing API did not serve its existing catalogue",
                )
                after = {service: container_identity(service) for service in observed}
                require(
                    before["ticketing-api"]["id"] != after["ticketing-api"]["id"],
                    "Ticketing API container was not recreated",
                )
                for service in ("web", "core-api", "core-db", "ticketing-db"):
                    require(before[service] == after[service], f"Independent ticketing operation changed {service}")
                require(
                    http("core-api", "/api/core/v1/lines")[1] == network,
                    "Core network API result changed during ticketing deployment",
                )
                evidence["independent_supporting_deployment"] = {
                    "application": "ticketing",
                    "before": before,
                    "after": after,
                    "catalogue_http": {"status": status, "body": catalogue},
                    "web_core_unchanged": True,
                    "passenger_flow_follows_operation": True,
                }
            # The continuous production consumer declares its topology before the relay starts.
            poll(
                lambda: (
                    "notification-service.events\t"
                    in dc("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages", check=False)
                ),
                "Consumer did not declare its queue",
            )
            if fixture_hook:
                evidence["task"] = "MET-172 / DATA-01"
                evidence["scope"] = (
                    "Environment bootstrap and owned cleanup; fixture/business assertions are in the coordinator evidence"
                )
                fixture_hook(
                    {
                        "dc": dc,
                        "shell": shell,
                        "command": command,
                        "project": run_id,
                        "env": env,
                        "context": context,
                        "urls": urls,
                        "evidence": evidence,
                        "poll": poll,
                        "test_password": generated["browser_password"],
                        "validator_token": generated["validator_token"],  # NFR-082 acceptance: memory only
                    }
                )
                evidence["result"] = "passed"
                return
            if verify_contracts:
                sys.path.insert(0, str(ROOT))
                from contracts.deployed.gate import run_contract_gate

                run_contract_gate(
                    root=ROOT,
                    context=context,
                    scratch=scratch_path,
                    env=env,
                    compose=compose,
                    dc=dc,
                    command=command,
                    poll=poll,
                    shell=shell,
                    evidence=evidence,
                    verify_service_auth=verify_service_auth,
                )
                dc("restart", "web")
                # The candidate cycle recreates this service and its ephemeral host port.
                urls["ticketing-api"] = "http://" + dc("port", "ticketing-api", "8000")
            evidence["before_browser_purchase_totals"] = purchase_totals()
            print("Running Chromium: passenger registration/login, purchase, and persisted inbox...", flush=True)
            dc("up", "-d", "browser")

            def browser_purchase_ready() -> bool:
                errors_file = browser_dir / "browser-errors.json"
                require(
                    not errors_file.exists(),
                    "Browser JavaScript errors: " + (errors_file.read_text() if errors_file.exists() else ""),
                )
                if (browser_dir / "purchase.json").exists():
                    return True
                identity = dc("ps", "-a", "-q", "browser")
                state = command("docker", "inspect", "--format", "{{.State.Status}}", identity)
                require(state != "exited", "Browser exited before purchase: " + dc("logs", "--no-color", "browser"))
                return False

            poll(browser_purchase_ready, "Browser did not complete a purchase", timeout=120)
            evidence["purchase_http"] = json.loads((browser_dir / "purchase.json").read_text())
            purchase = evidence["purchase_http"]["body"]
            require(
                evidence["purchase_http"]["status"] == 201 and purchase["status"] == "COMPLETED",
                "Browser purchase failed",
            )
            require(purchase["ticketTypeId"] == type_id, "Browser purchased a different ticket type")
            status, login = http(
                "core-api",
                "/api/core/v1/auth/login",
                {"email": env["DEMO_EMAIL"], "password": generated["browser_password"]},
            )
            token = login["accessToken"]
            sensitive.append(token)
            require(
                status == 200 and login["user"]["id"] == evidence["purchase_http"]["passenger_id"],
                "Core identity mismatch",
            )
            evidence["core_authentication"] = {"status": status, "passenger_id": login["user"]["id"]}
            ticketing_state = (
                "import json; from django.db import connection; from purchases.models import Purchase; "
                "from tickets.models import Ticket; from outbox.models import OutboxEvent; "
                f"e=OutboxEvent.objects.get(body__payload__purchaseId={purchase['id']!r}); "
                "print('MET83_JSON='+json.dumps({'db':connection.settings_dict['NAME'],"
                "'host':connection.settings_dict['HOST'],'tables':connection.introspection.table_names(),"
                "'purchases':Purchase.objects.count(),'tickets':Ticket.objects.count(),'outbox_status':e.status,'event':e.body}))"
            )
            evidence["before_relay"] = shell("ticketing-api", ticketing_state)
            require(evidence["before_relay"]["outbox_status"] == "PENDING", "Outbox was not pending before relay start")
            require(
                http("notification-api", "/api/notifications/v1/inbox")[1]["items"] == [],
                "Inbox was not initially empty",
            )
            event = evidence["before_relay"]["event"]
            Draft202012Validator(
                json.loads((ROOT / "contracts/events/ticket-purchased.v1.schema.json").read_text()),
                format_checker=FormatChecker(),
            ).validate(event)
            dc("up", "-d", "relay", "core-relay")
            poll(
                lambda: len(http("notification-api", "/api/notifications/v1/inbox")[1]["items"]) == 1,
                "Purchase confirmation did not become visible",
            )
            inbox = http("notification-api", "/api/notifications/v1/inbox")[1]
            require(inbox["items"][0]["eventId"] == event["eventId"], "Inbox event identity does not match")
            require(purchase["ticketId"] in inbox["items"][0]["body"], "Inbox does not confirm the issued ticket")
            evidence["inbox_http"] = {"status": 200, "body": inbox}
            evidence["after_relay"] = shell("ticketing-api", ticketing_state)
            require(evidence["after_relay"]["outbox_status"] == "PUBLISHED", "Relay did not mark the outbox published")
            notification_state = (
                "import json; from django.db import connection; from inbox.models import InboxEvent,InboxNotification; "
                "from notifications.models import NotificationRecord; print('MET83_JSON='+json.dumps({"
                "'db':connection.settings_dict['NAME'],'host':connection.settings_dict['HOST'],"
                "'tables':connection.introspection.table_names(),"
                f"'events':InboxEvent.objects.filter(event_id={event['eventId']!r}).count(),"
                f"'notifications':InboxNotification.objects.filter(event_id={event['eventId']!r}).count(),"
                f"'records':NotificationRecord.objects.filter(event_id={event['eventId']!r}).count(),"
                f"'correlation_id':InboxEvent.objects.get(event_id={event['eventId']!r}).correlation_id}}))"
            )
            evidence["notification_state"] = shell("notification-api", notification_state)
            require(
                evidence["notification_state"]["correlation_id"] == evidence["purchase_http"]["correlation_id"],
                "Correlation ID was not preserved",
            )
            require(
                "purchases" not in evidence["notification_state"]["tables"],
                "Notification database contains ticketing tables",
            )
            require(
                "inbox_event" not in evidence["after_relay"]["tables"],
                "Ticketing database contains notification tables",
            )
            # Explicit redelivery injection uses the producer's own stored event and real AMQP.
            dc(
                "exec",
                "-T",
                "relay",
                "python",
                "manage.py",
                "shell",
                "-c",
                "import json,pika; from outbox.models import OutboxEvent; from outbox.publisher import OutboxPublisher; "
                f"e=OutboxEvent.objects.get(event_id={event['eventId']!r}); p=OutboxPublisher(); p.setup_topology(); "
                "p.channel.basic_publish(exchange=p.exchange,routing_key=e.routing_key,body=json.dumps(e.body).encode(),"
                "properties=pika.BasicProperties(delivery_mode=2,message_id=str(e.event_id)),mandatory=True); p.close()",
            )
            poll(
                lambda: (
                    "notification-service.events\t0\t0"
                    in dc(
                        "exec",
                        "-T",
                        "rabbitmq",
                        "rabbitmqctl",
                        "-q",
                        "list_queues",
                        "name",
                        "messages",
                        "messages_unacknowledged",
                    )
                ),
                "Consumer did not acknowledge the duplicate",
            )
            evidence["after_redelivery"] = shell("notification-api", notification_state)
            require(
                all(evidence["after_redelivery"][k] == 1 for k in ("events", "notifications", "records")),
                "Redelivery created duplicate business records",
            )
            rerun = dc("run", "--rm", "-T", "relay", "python", "manage.py", "publish_outbox", "--once")
            require("published=0, failed=0" in rerun, "Second relay pass published another event")
            evidence["second_relay"] = "published=0, failed=0"
            payment = shell(
                "payment-sim",
                f"import json; from payments.models import Payment; p=Payment.objects.get(idempotency_key={purchase['id']!r}); "
                "print('MET83_JSON='+json.dumps({'status':p.status,'charge_count':p.charge_count,"
                "'idempotency_key':str(p.idempotency_key)}))",
            )
            require(
                payment["status"] == "APPROVED" and payment["charge_count"] == 1,
                "Real simulated payment was not approved",
            )
            require(payment["idempotency_key"] == purchase["id"], "Payment does not correspond to this purchase")
            evidence["payment"] = payment
            browser_id = dc("ps", "-a", "-q", "browser")
            poll(
                lambda: command("docker", "inspect", "--format", "{{.State.Status}}", browser_id) == "exited",
                "Browser did not finish its UI assertions",
                timeout=120,
            )
            browser_exit = int(command("docker", "inspect", "--format", "{{.State.ExitCode}}", browser_id))
            evidence["browser_exit_code"] = browser_exit
            evidence["browser_image_id"] = command("docker", "inspect", "--format", "{{.Image}}", browser_id)
            evidence["browser_log"] = redact(dc("logs", "--no-color", "browser"))
            require(browser_exit == 0, "Browser assertions failed: " + evidence["browser_log"])
            evidence["after_browser_purchase_totals"] = purchase_totals()
            before_totals = evidence["before_browser_purchase_totals"]
            after_totals = evidence["after_browser_purchase_totals"]
            require(
                all(
                    after_totals[key] - before_totals[key] == 1
                    for key in (
                        "payments",
                        "purchases",
                        "tickets",
                        "outbox_events",
                        "inbox_events",
                        "inbox_notifications",
                        "notifications",
                    )
                ),
                "Browser purchase did not add exactly one row to each payment, purchase, ticket, outbox, and notification table",
            )
            evidence["browser"] = json.loads((browser_dir / "browser.json").read_text())
            evidence["browser_runtime"] = json.loads((browser_dir / "runtime.json").read_text())
            evidence_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(browser_dir / "passenger.png", screenshot_path)
            evidence["browser_screenshot"] = {
                "path": screenshot_path.name,
                "sha256": hashlib.sha256(screenshot_path.read_bytes()).hexdigest(),
            }
            evidence["core_state"] = shell(
                "core-api",
                "import json; from django.db import connection; from accounts.models import User; "
                "print('MET83_JSON='+json.dumps({'db':connection.settings_dict['NAME'],'host':connection.settings_dict['HOST'],"
                "'users':User.objects.count(),'tables':connection.introspection.table_names()}))",
            )
            evidence["containers"] = {}
            for service in (
                "core-api",
                "core-db",
                "web",
                "ticketing-api",
                "relay",
                "notification-api",
                "notification-consumer",
                "payment-sim",
                "ticketing-db",
                "notification-db",
                "rabbitmq",
            ):
                evidence["containers"][service] = container_identity(service)
            evidence["result"] = "passed"
            print(
                "Observed HTTP 201 purchase -> real payment -> AMQP -> HTTP 200 passenger inbox; duplicate count remains one.",
                flush=True,
            )
            if after is not None:
                after(run_id)
            if on_stack is not None:
                on_stack(run_id, dc)
        except Exception as exc:
            evidence["result"] = "failed"
            evidence["error"] = redact(str(exc))
            evidence["failure_logs"] = redact(dc("logs", "--no-color", "--tail", "40", check=False))
            raise
        finally:
            cleanup = subprocess.run(
                (*compose, "down", "--volumes", "--remove-orphans"),
                cwd=scratch,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            evidence["cleanup_exit_code"] = cleanup.returncode
            if "DEMO_TAG" in env:
                tags = [
                    f"met83/{image}:{env['DEMO_TAG']}"
                    for image in ("core", "ticketing", "notification", "payment", "web", "browser", "contract-probe")
                ]
                tags += [
                    f"met83/{image}:{env['DEMO_TAG']}-incompatible-{case}"
                    for image, case in (("payment", "http"), ("ticketing", "event"))
                ]
                for tag in tags:
                    found = subprocess.run(("docker", "image", "inspect", tag), capture_output=True)
                    if found.returncode == 0:
                        command("docker", "image", "rm", tag)
            evidence["finished_at"] = datetime.now(UTC).isoformat()
            if fixture_hook:
                manifest = evidence.pop("source_sha256", {})
                evidence["source_snapshot"] = {
                    "files": len(manifest),
                    "snapshot_digest": hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest(),
                }
                evidence.pop("failure_logs", None)  # Compact fixture evidence; command failures remain recorded.
            evidence_path.parent.mkdir(parents=True, exist_ok=True)
            evidence_path.write_text(redact(json.dumps(evidence, indent=2)) + "\n", encoding="utf-8")
            require(cleanup.returncode == 0, "Docker cleanup failed; inspect this task's Compose project")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--verify-contracts", action="store_true", help="Run the NFR-083 deployed compatibility gate")
    parser.add_argument(
        "--verify-service-auth", action="store_true", help="Run NFR-053 HTTP/AMQP authentication and NFR-083 regression"
    )
    parser.add_argument(
        "--contract-candidate", choices=("http", "event"), help="Isolated initially incompatible source; gate must fail"
    )
    parser.add_argument(
        "--verify-independence",
        action="store_true",
        help="verify NFR-002 supporting-service deployment and core network API",
    )
    args = parser.parse_args()
    if args.contract_candidate and not args.verify_contracts:
        parser.error("--contract-candidate requires --verify-contracts")
    demonstrate(
        args.evidence.resolve(),
        verify_contracts=args.verify_contracts or args.verify_service_auth,
        contract_candidate=args.contract_candidate,
        verify_service_auth=args.verify_service_auth,
        verify_independence=args.verify_independence,
    )
