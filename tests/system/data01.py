"""DATA-01 coordinator using the existing disposable deployment (no Django imports)."""

import hashlib
import json
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from queue import Empty, Queue
from typing import Any  # Any: deployment callbacks/management JSON, never persisted wholesale
from urllib.request import Request, urlopen

from run_distributed_architecture import demonstrate

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = ROOT / "tests/fixtures/data01/v1/expectations.json"
SERVICES = ("core-api", "ticketing-api", "notification-api")


def require_reset_target(target: str, owned: str, *, confirmed: bool) -> None:
    if not confirmed or target != owned or not re.fullmatch(r"data01-[a-f0-9]{12}", target):
        raise ValueError("Reset requires the exact owned disposable DATA-01 target and explicit confirmation")


def fixture(
    ctx: dict[str, Any], service: str, action: str = "seed", *, target: str | None = None, check: bool = True
) -> dict[str, Any]:
    output = ctx["dc"](
        "exec",
        "-T",
        service,
        "python",
        "manage.py",
        "seed_data01",
        "--target",
        target or ctx["project"],
        "--action",
        action,
        check=check,
    )
    if not check:
        return {"exit_code": ctx["evidence"]["commands"][-1]["exit_code"]}
    return json.loads(
        next(line.removeprefix("DATA01_JSON=") for line in output.splitlines() if line.startswith("DATA01_JSON="))
    )


def inspect_all(ctx: dict[str, Any]) -> dict[str, Any]:
    return {service: fixture(ctx, service, "inspect") for service in SERVICES}


def verify_base(observed: dict[str, Any], expected: dict[str, Any]) -> None:
    core = observed["core-api"]["observations"]
    for key in ("line_order", "variants", "winter_departure_utc", "summer_departure_utc", "trip_offsets"):
        assert core[key] == expected[key], (key, core[key], expected[key])
    assert core["roles"] == ["passenger", "staff"]
    assert core["baseline_disruptions"] == ["ACTIVE", "PLANNED"]
    assert observed["ticketing-api"]["observations"]["types"] == expected["ticket_types"]
    assert observed["ticketing-api"]["observations"]["issued_tickets"] == []
    notification = observed["notification-api"]["observations"]
    assert len(notification["subscriptions"]) == 3
    assert notification["purchase_confirmations"] == notification["change_notifications"] == 0


def http(
    ctx: dict[str, Any], service: str, path: str, body: dict[str, Any] | None = None, token: str = ""
) -> tuple[int, dict[str, Any]]:
    headers = {"X-Correlation-Id": "data01-http"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(
        ctx["urls"][service] + path, data=json.dumps(body).encode() if body is not None else None, headers=headers
    )
    with urlopen(request, timeout=5) as response:
        return response.status, json.load(response)


def broker(ctx: dict[str, Any], action: str, marker: str = "") -> dict[str, Any]:
    # Uses this application's actual settings and own broker; no credential in argv/output.
    code = "import json,pika; from django.conf import settings; "
    code += "c=pika.BlockingConnection(pika.ConnectionParameters(host=settings.RABBITMQ_HOST,port=settings.RABBITMQ_PORT,virtual_host=settings.RABBITMQ_VHOST,credentials=pika.PlainCredentials(settings.RABBITMQ_USER,settings.RABBITMQ_PASSWORD))); ch=c.channel(); "
    if action == "declare":
        code += (
            "q=ch.queue_declare(queue='data01.isolation',durable=True); result={'messages':q.method.message_count}; "
        )
    elif action == "publish":
        code += f"ch.confirm_delivery(); ch.basic_publish(exchange='',routing_key='data01.isolation',body={marker!r}.encode(),mandatory=True,properties=pika.BasicProperties(delivery_mode=2)); result={{'confirmed':True}}; "
    else:
        code += (
            "m,p,b=ch.basic_get(queue='data01.isolation',auto_ack=True); result={'message':b.decode() if m else None}; "
        )
    code += "c.close(); print('MET83_JSON='+json.dumps(result))"
    return ctx["shell"]("ticketing-api", code)


def integrated(ctx: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    # Passenger reads real API data; business operations use their existing explicit Clock injection.
    status, lines = http(ctx, "core-api", "/api/core/v1/lines")
    assert status == 200 and "D01-A" in json.dumps(lines) and "D01-B" in json.dumps(lines)
    staff_status, staff_login = http(
        ctx,
        "core-api",
        "/api/core/v1/auth/login",
        {"email": "data01-staff@example.invalid", "password": ctx["test_password"]},
    )
    assert staff_status == 200 and staff_login["user"]["role"] == "staff"
    assert staff_login["user"]["id"] == expected["ids"]["user:staff"]
    status, login = http(
        ctx,
        "core-api",
        "/api/core/v1/auth/login",
        {"email": "data01-passenger@example.invalid", "password": ctx["test_password"]},
    )
    assert status == 200 and login["user"]["id"] == expected["ids"]["user:passenger"]
    token = login["accessToken"]  # Memory only; never recorded.
    ticketing = fixture(ctx, "ticketing-api", "flow")
    assert ticketing["entitlements"] == expected["entitlements"]
    core = fixture(ctx, "core-api", "flow")
    assert [event["type"] for event in core["events"]] == ["DisruptionCreated"]
    for service in ("ticketing-api", "core-api"):
        ctx["dc"]("exec", "-T", service, "python", "manage.py", "publish_outbox", "--once")

    def arrived() -> bool:
        observed = fixture(ctx, "notification-api", "inspect")["observations"]
        return (
            observed["purchase_confirmations"] == expected["purchase_confirmations"]
            and observed["change_notifications"] == expected["targeted_change_notifications"]
        )

    ctx["poll"](arrived, "DATA-01 actual consumer results did not arrive")
    observed = fixture(ctx, "notification-api", "inspect")["observations"]
    assert observed["records"] == 4, observed  # Three purchases + one change, despite overlapping subscriptions.
    status, inbox = http(ctx, "notification-api", "/api/notifications/v1/inbox", token=token)
    assert status == 200 and len(inbox["items"]) == 4
    for trace in ticketing["traces"]:
        assert any(trace["ticket_id"] in item["body"] for item in inbox["items"])
    # Republish the same actual persisted producer event, not a fabricated receiver fixture.
    ctx["shell"](
        "core-api",
        "import json,pika; from outbox.models import OutboxEvent; from outbox.publisher import OutboxPublisher; "
        "e=OutboxEvent.objects.get(body__correlationId='data01-integrated'); p=OutboxPublisher(); p.setup_topology(); "
        "p.channel.basic_publish(exchange=p.exchange,routing_key=e.routing_key,body=json.dumps(e.body).encode(),mandatory=True,properties=pika.BasicProperties(delivery_mode=2,message_id=str(e.event_id))); p.close(); print('MET83_JSON='+json.dumps({'redelivered':True}))",
    )

    def drained() -> bool:
        queues = ctx["dc"](
            "exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages", "messages_unacknowledged"
        )
        return "notification-service.events\t0\t0" in queues

    ctx["poll"](drained, "DATA-01 duplicate was not acknowledged")
    assert fixture(ctx, "notification-api", "inspect")["observations"] == observed
    return {
        "entitlements": ticketing["entitlements"],
        "event_types": observed["event_types"],
        "purchase_confirmations": observed["purchase_confirmations"],
        "change_notifications": observed["change_notifications"],
        "notification_records": observed["records"],
        "passenger_inbox_http": status,
        "redelivery_deduplicated": True,
    }


def verify(evidence_path: Path, *, confirmed: bool) -> None:
    if not confirmed:
        raise ValueError("Use --confirm-disposable-reset to authorise only this run's test resource replacement")
    if evidence_path.exists():
        raise ValueError("Choose a new evidence path")
    expected = json.loads(EXPECTED.read_text())
    ready: Queue[dict[str, Any]] = Queue()
    released: dict[str, threading.Event] = {}
    futures: dict[str, Future[None]] = {}
    result: dict[str, Any] = {
        "task": "MET-172",
        "dataset": "data01-v1",
        "result": "incomplete",
        "environments": [],
        "expectations_digest": hashlib.sha256(EXPECTED.read_bytes()).hexdigest(),
    }
    with ThreadPoolExecutor(max_workers=3) as executor:

        def launch(label: str) -> dict[str, Any]:
            signal = threading.Event()
            released[label] = signal
            child_path = evidence_path.with_name(evidence_path.stem + "-" + label + ".json")

            def hook(ctx: dict[str, Any]) -> None:
                ctx["label"] = label
                ctx["release"] = signal
                ready.put(ctx)
                deadline = time.monotonic() + 1200
                while not signal.wait(1):
                    if time.monotonic() > deadline:
                        raise TimeoutError("DATA-01 coordinator did not release its environment")

            futures[label] = executor.submit(demonstrate, child_path, fixture_hook=hook)
            return {"label": label}

        def receive() -> dict[str, Any]:
            deadline = time.monotonic() + 1200
            while time.monotonic() < deadline:
                try:
                    ctx = ready.get(timeout=1)
                    ctx["future"] = futures[ctx["label"]]
                    return ctx
                except Empty:
                    for future in futures.values():
                        if future.done():
                            future.result()
            raise TimeoutError("DATA-01 environment bootstrap timed out")

        try:
            # Bootstrap both before touching either; explicit project names identify each independently.
            launch("first")
            launch("second")
            a, b = receive(), receive()
            ctxs = [a, b]
            seed_states = {}
            for ctx in ctxs:
                for service in SERVICES:
                    assert fixture(ctx, service, target="metro", check=False)["exit_code"] != 0
                initial = {service: fixture(ctx, service) for service in SERVICES}
                base = inspect_all(ctx)
                verify_base(base, expected)
                seed_states[ctx["project"]] = base
                repeat = {service: fixture(ctx, service) for service in SERVICES}
                assert all(item["created"] == 0 for item in repeat.values())
                assert inspect_all(ctx) == base
                flow = integrated(ctx, expected)
                resources = []
                for service in ("core-db", "ticketing-db", "notification-db", "payment-sim", "rabbitmq"):
                    identity = ctx["dc"]("ps", "-q", service)
                    volume_names = ctx["command"](
                        "docker",
                        "inspect",
                        "--format",
                        '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Name}}{{end}}{{end}}',
                        identity,
                    ).splitlines()
                    resources.append({"role": service, "container_id": identity, "volumes": volume_names})
                result["environments"].append(
                    {
                        "target": ctx["project"],
                        "fresh_seed": initial,
                        "repeated_seed": repeat,
                        "business": flow,
                        "resources": resources,
                    }
                )
                assert broker(ctx, "declare")["messages"] == 0
            assert result["environments"][0]["business"] == result["environments"][1]["business"]
            volume_sets = [
                {v for resource in item["resources"] for v in resource["volumes"]} for item in result["environments"]
            ]
            assert all(volume_sets) and volume_sets[0].isdisjoint(volume_sets[1]), (
                "Environments share persistent storage"
            )
            print(
                "DATA-01: both fresh/repeated seeds and integrated flows passed; persistent resources are disjoint",
                flush=True,
            )
            broker(a, "publish", "A-only")
            assert broker(b, "receive")["message"] is None
            assert broker(a, "receive")["message"] == "A-only"
            broker(b, "publish", "B-survives-reset")
            b_before = inspect_all(b)
            fixture(a, "core-api", "mutate")
            assert fixture(a, "core-api", check=False)["exit_code"] != 0
            changed_core = fixture(a, "core-api", "inspect")
            assert any(
                row["model"] == "network.line" and row["fields"]["name"] == "DATA-01 deliberately modified"
                for row in changed_core["snapshot"]
            ), "Refused seed silently overwrote the modified record"
            assert inspect_all(b) == b_before
            for bad in ("metro", "data01-000000000000"):
                try:
                    require_reset_target(bad, a["project"], confirmed=True)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Unsafe reset target accepted")
            require_reset_target(a["project"], a["project"], confirmed=True)
            for service in SERVICES:
                identity = a["dc"]("ps", "-q", service)
                owner = a["command"](
                    "docker", "inspect", "--format", '{{index .Config.Labels "com.docker.compose.project"}}', identity
                )
                assert owner == a["project"], "Reset resource ownership mismatch"
            # Release just A, explicitly linked to its worker rather than completion order.
            a["release"].set()
            a["future"].result(timeout=180)
            assert inspect_all(b) == b_before
            assert broker(b, "receive")["message"] == "B-survives-reset"
            launch("restored")
            restored = receive()
            for service in SERVICES:
                fixture(restored, service)
            restored_state = inspect_all(restored)
            verify_base(restored_state, expected)
            assert restored_state == seed_states[a["project"]], (
                "Reset/reseed did not recover the complete original fixture state"
            )
            assert broker(restored, "declare")["messages"] == 0
            restored_flow = integrated(restored, expected)
            assert restored_flow == result["environments"][0]["business"]
            assert inspect_all(b) == b_before
            result.update(
                result="passed",
                reset_reseed="original expected state recovered",
                broker_isolation=True,
                survivor_state_unchanged=True,
                restored_business=restored_flow,
                occupancy=expected["occupancy"],
            )
            print(
                "DATA-01: mutation refused; guarded replacement recovered expected state; survivor data/message unchanged",
                flush=True,
            )
        except Exception as exc:
            result["result"] = "failed"
            result["error"] = str(exc)
            raise
        finally:
            for event in released.values():
                event.set()
            failures = []
            for future in futures.values():
                try:
                    future.result(timeout=180)
                except Exception as exc:
                    failures.append(type(exc).__name__)
            result["worker_failures"] = failures
            cleanup_failures = []
            for label in futures:
                child_path = evidence_path.with_name(evidence_path.stem + "-" + label + ".json")
                if not child_path.exists() or json.loads(child_path.read_text())["cleanup_exit_code"] != 0:
                    cleanup_failures.append(label)
            result["cleanup_failures"] = cleanup_failures
            evidence_path.parent.mkdir(parents=True, exist_ok=True)
            evidence_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            if failures:
                raise RuntimeError("DATA-01 worker cleanup/verification failed: " + ", ".join(failures))
