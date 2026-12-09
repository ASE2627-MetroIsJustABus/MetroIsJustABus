# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-015 / MET-94: interrupt the purchase -> notification workflow before publication and before consumption, and
show that the outbox and the idempotent inbox restore one consistent outcome.

Reuses run_distributed_architecture.demonstrate() (its `after(project)` hook) to build, start and tear down the
disposable MET-83 stack. Then, with a throw-away passenger (password in memory only):
(a) before publication: stop the ticketing `relay`, buy a ticket and check the state: ticket issued, outbox row PENDING,
    nothing queued, no inbox event. Start the relay; the row becomes PUBLISHED and exactly one notification arrives.
(b) after publication, before consumption: stop `notification-consumer`, buy a ticket and check the state: row
    PUBLISHED, message waiting in RabbitMQ, no inbox event. Start the consumer; exactly one inbox event and one
    notification.
After each scenario the per-purchase counts must be 1 ticket, 1 PUBLISHED outbox row, 1 inbox event, 1 inbox
notification and 1 notification record. Results go to --out/results.json.

    uv run tests/system/run_consistency.py --out docs/testing/nfr-015-consistency
"""

import argparse
import json
import secrets
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from run_distributed_architecture import demonstrate, require

MARKER = "NFR015_JSON="
QUEUE = "notification-service.events"


def now() -> str:
    return datetime.now(UTC).isoformat()


def docker(*args: str, timeout: int = 120) -> str:
    result = subprocess.run(("docker", *args), capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"docker {args[0]} failed ({result.returncode}): {result.stderr[-1500:]}")
    return result.stdout.strip()


class Stack:
    def __init__(self, project: str) -> None:
        self.project = project

    def container(self, service: str) -> str:
        out = docker(
            "ps", "-aq",
            "--filter", f"label=com.docker.compose.project={self.project}",
            "--filter", f"label=com.docker.compose.service={service}",
        )  # fmt: skip
        require(bool(out), f"No container for {service}")
        return out.splitlines()[0]

    def shell(self, service: str, code: str) -> Any:
        out = docker("exec", self.container(service), "python", "manage.py", "shell", "-c", code)
        return json.loads(next(line.removeprefix(MARKER) for line in out.splitlines() if line.startswith(MARKER)))

    def state(self, service: str) -> str:
        return docker("inspect", "--format", "{{.State.Status}}", self.container(service))

    def queue_depth(self) -> dict[str, int]:
        out = docker(
            "exec", self.container("rabbitmq"), "rabbitmqctl", "-q", "list_queues", "name", "messages_ready",
            "messages_unacknowledged",
        )  # fmt: skip
        for line in out.splitlines():
            parts = line.split()
            if parts and parts[0] == QUEUE:
                return {"ready": int(parts[1]), "unacked": int(parts[2])}
        return {"ready": 0, "unacked": 0}


def http(base: str, method: str, path: str, body: dict | None = None, **headers: str) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    request = Request(base + path, data=data, method=method, headers={"Content-Type": "application/json", **headers})
    try:
        with urlopen(request, timeout=30) as response:  # noqa: S310  # local stack
            return response.status, json.loads(response.read().decode() or "null")
    except HTTPError as error:
        return error.code, error.read().decode()[:300]
    except (URLError, TimeoutError, OSError) as error:
        return 0, type(error).__name__


def wait(check: Callable[[], Any], what: str, timeout: float = 120) -> float:
    started = time.monotonic()
    while not check():
        require(time.monotonic() - started < timeout, f"Timed out waiting for {what}")
        time.sleep(1)
    return round(time.monotonic() - started, 1)


def counts(stack: Stack, purchase_id: str) -> dict[str, Any]:
    """Effects of one purchase in every component that owns one (ticketing, RabbitMQ, notification)."""
    ticketing = stack.shell(
        "ticketing-api",
        "import json; from tickets.models import Ticket; from outbox.models import OutboxEvent\n"
        f"rows = list(OutboxEvent.objects.filter(body__payload__purchaseId='{purchase_id}'))\n"
        f"print('{MARKER}' + json.dumps({{"
        f"'tickets': Ticket.objects.filter(purchase_id='{purchase_id}').count(),"
        "'outbox_rows': len(rows),"
        "'outbox_status': [r.status for r in rows],"
        "'outbox_attempts': [r.attempts for r in rows],"
        "'event_ids': [str(r.event_id) for r in rows]}))",
    )
    event_ids = ticketing["event_ids"]
    notification = stack.shell(
        "notification-api",
        "import json; from inbox.models import InboxEvent, InboxNotification\n"
        "from notifications.models import NotificationRecord\n"
        f"ids = {event_ids!r}\n"
        f"print('{MARKER}' + json.dumps({{"
        "'inbox_events': InboxEvent.objects.filter(event_id__in=ids).count(),"
        "'inbox_notifications': InboxNotification.objects.filter(event_id__in=ids).count(),"
        "'notification_records': NotificationRecord.objects.filter(event_id__in=ids).count(),"
        "'record_status': list(NotificationRecord.objects.filter(event_id__in=ids).values_list('status', flat=True))"
        "}))",
    )
    return {**ticketing, **notification, "queue": stack.queue_depth()}


def consistent(c: dict[str, Any]) -> bool:
    return (
        c["tickets"] == 1
        and c["outbox_rows"] == 1
        and c["outbox_status"] == ["PUBLISHED"]
        and c["inbox_events"] == 1
        and c["inbox_notifications"] == 1
        and c["notification_records"] == 1
    )


def scenarios(out_dir: Path, project: str) -> None:
    stack = Stack(project)
    run = uuid.uuid4().hex[:8]
    results: dict[str, Any] = {
        "requirement": "NFR-015",
        "environment": "disposable local Docker Compose (MET-83 stack); NOT shared dev",
        "project": project,
        "workflow": "purchase -> ticket + outbox (ticketing) -> relay -> RabbitMQ -> notification-consumer -> inbox",
        "started_at": now(),
    }
    try:
        web = "http://127.0.0.1:" + docker("port", stack.container("web"), "8080").splitlines()[0].rsplit(":", 1)[1]
        password = "nfr015-" + secrets.token_hex(12)  # in memory only
        email = f"nfr015-{run}@example.invalid"
        reg, _ = http(
            web, "POST", "/api/core/v1/auth/register", {"email": email, "password": password, "fullName": "NFR015"}
        )
        login_status, login = http(web, "POST", "/api/core/v1/auth/login", {"email": email, "password": password})
        require(login_status == 200, f"login failed: {login_status}")
        token = login["accessToken"]
        _, catalogue = http(web, "GET", "/api/ticketing/v1/ticket-types")
        ticket_type = catalogue["results"][0]
        results["setup"] = {"register_status": reg, "login_status": login_status}

        def purchase(correlation: str) -> tuple[int, str]:
            status, body = http(
                web, "POST", "/api/ticketing/v1/purchases",
                {"ticketTypeId": ticket_type["id"], "expectedPriceCents": ticket_type["priceCents"],
                 "paymentMethodToken": "sim_approve"},
                **{"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4()),
                   "X-Correlation-Id": correlation},
            )  # fmt: skip
            require(status == 201, f"purchase failed: {status} {body}")
            return status, body["id"]

        # (a) Interrupted before publication: relay stopped.
        a: dict[str, Any] = {"interruption": "after the local commit, before publication (relay stopped)", "events": {}}
        relay = stack.container("relay")
        docker("stop", relay)
        a["events"]["relay_stopped"] = now()
        a["relay_state"] = stack.state("relay")
        a["purchase_status"], pid = purchase(f"nfr015-a-{run}")
        a["purchase_id"] = pid
        time.sleep(5)  # long enough for a running relay (0.2 s poll) to have published
        a["while_interrupted"] = counts(stack, pid)
        c = a["while_interrupted"]
        require(c["tickets"] == 1 and c["outbox_status"] == ["PENDING"], f"unexpected state before publication: {c}")
        require(c["inbox_events"] == 0 and c["notification_records"] == 0, "notification before publication")
        docker("start", relay)
        a["events"]["relay_started"] = now()
        a["recovered_after_s"] = wait(lambda: consistent(counts(stack, pid)), "consistent outcome after relay start")
        a["events"]["consistent"] = now()
        a["final"] = counts(stack, pid)
        results["a_before_publication"] = a

        # (b) Interrupted after publication, before consumption: consumer stopped.
        b: dict[str, Any] = {"interruption": "after publication, before consumption (consumer stopped)", "events": {}}
        consumer = stack.container("notification-consumer")
        docker("stop", consumer)
        b["events"]["consumer_stopped"] = now()
        b["consumer_state"] = stack.state("notification-consumer")
        b["purchase_status"], pid = purchase(f"nfr015-b-{run}")
        b["purchase_id"] = pid
        wait(lambda: counts(stack, pid)["outbox_status"] == ["PUBLISHED"], "outbox row published")
        b["while_interrupted"] = counts(stack, pid)
        c = b["while_interrupted"]
        require(c["queue"]["ready"] >= 1, f"no message waiting in {QUEUE}: {c['queue']}")
        require(c["inbox_events"] == 0 and c["notification_records"] == 0, "notification before consumption")
        docker("start", consumer)
        b["events"]["consumer_started"] = now()
        b["recovered_after_s"] = wait(lambda: consistent(counts(stack, pid)), "consistent outcome after consumer start")
        b["events"]["consistent"] = now()
        wait(lambda: stack.queue_depth()["ready"] == 0, "queue drained", timeout=60)
        b["final"] = counts(stack, pid)
        results["b_before_consumption"] = b

        results["result"] = "passed"
    except Exception as exc:  # noqa: BLE001  # keep partial evidence, then fail the run
        results["result"] = "failed"
        results["error"] = str(exc)[-2000:]
        raise
    finally:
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
    stack_evidence = Path(tempfile.mkdtemp(prefix="nfr015-")) / "stack-evidence.json"
    print(f"MET-83 stack evidence: {stack_evidence}", flush=True)
    demonstrate(stack_evidence, after=lambda project: scenarios(out, project))
