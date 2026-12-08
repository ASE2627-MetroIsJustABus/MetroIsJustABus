# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-010 / MET-89: one synchronous and one asynchronous flow on the disposable MET-83 stack.

Reuses run_distributed_architecture.demonstrate() to build, start, verify and tear down the stack, then:
1. sync: a validator device POSTs a validation to ticketing and gets the accept/reject answer at once;
2. async: staff register a disruption through core; core's outbox relay publishes it; the notification consumer
   puts it in the subscribed passenger's inbox;
3. decoupling: with the notification consumer stopped, core still answers at once; the event waits in RabbitMQ and
   reaches the inbox exactly once after the consumer is started again.
Results go to --out/results.json. Generated passwords and tokens stay in memory and are checked not to appear in it.

    uv run tests/system/run_sync_async.py --out docs/testing/nfr-010-sync-async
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
from typing import Any  # Any: heterogeneous HTTP/JSON evidence
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from run_distributed_architecture import demonstrate, require

MARKER = "NFR010_JSON="
# Runs inside ticketing-api with `manage.py shell`: one validation through the real view, URL routing, serializer,
# services and PostgreSQL, with the validator device authenticated in-process. The device token lives in a secrets
# file that agents may not read (AGENTS.md), so the token check itself is covered by the API tests instead.
VALIDATE = """
import json, time
from rest_framework.test import APIClient
from common.auth import AuthenticatedValidatorDevice
client = APIClient(SERVER_NAME="localhost")
client.force_authenticate(user=AuthenticatedValidatorDevice())
started = time.monotonic()
response = client.post(
    "/api/ticketing/v1/validations",
    {{"ticketId": "{ticket}", "validatorId": "{validator}", "usedAt": "{used_at}"}},
    format="json",
)
print("NFR010_JSON=" + json.dumps({{"status": response.status_code, "elapsed_s": round(time.monotonic() - started, 3),
    "answer": response.json()}}))
"""


class Stack:
    def __init__(self, project: str) -> None:
        self.project = project
        port = self.docker("port", self.container("web"), "8080").splitlines()[0].rsplit(":", 1)[1]
        self.web = f"http://127.0.0.1:{port}"

    def container(self, service: str) -> str:
        out = self.docker(
            "ps", "-aq",
            "--filter", f"label=com.docker.compose.project={self.project}",
            "--filter", f"label=com.docker.compose.service={service}",
        )  # fmt: skip
        require(bool(out), f"No container for {service}")
        return out.splitlines()[0]

    @staticmethod
    def docker(*args: str, timeout: int = 180) -> str:
        result = subprocess.run(("docker", *args), capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError(f"docker {args[0]} failed ({result.returncode}): {result.stderr[-2000:]}")
        return result.stdout.strip()

    def marked(self, *argv: str) -> Any:
        out = self.docker("exec", *argv)
        return json.loads(next(line.removeprefix(MARKER) for line in out.splitlines() if line.startswith(MARKER)))

    def shell(self, service: str, code: str) -> Any:
        return self.marked(self.container(service), "python", "manage.py", "shell", "-c", code)

    def http(self, method: str, path: str, body: Any = None, token: str = "") -> dict[str, Any]:
        headers = {"Content-Type": "application/json", "X-Correlation-Id": f"nfr010-{uuid.uuid4().hex[:8]}"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body).encode()
        request = Request(self.web + path, data=data, method=method, headers=headers)
        started = time.monotonic()
        try:
            with urlopen(request, timeout=30) as response:  # noqa: S310  # local disposable stack only
                status, raw = response.status, response.read()
        except HTTPError as error:
            status, raw = error.code, error.read()
        return {"status": status, "elapsed_s": round(time.monotonic() - started, 3), "body": json.loads(raw or b"{}")}


def wait_for(check: Callable[[], Any], what: str, timeout: float = 120) -> tuple[Any, float]:
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        value = check()
        if value:
            return value, round(time.monotonic() - started, 2)
        time.sleep(0.2)
    raise RuntimeError(f"Timed out waiting for {what}")


def scenarios(out_dir: Path, project: str) -> None:
    stack = Stack(project)
    results: dict[str, Any] = {"started_at": datetime.now(UTC).isoformat(), "project": project}
    secret_values: list[str] = []

    # Accounts: a staff user (provisioned server-side, as A-07 requires) and a subscribed passenger.
    staff_email, staff_password = f"staff-{uuid.uuid4().hex[:8]}@example.invalid", secrets.token_hex(16)
    passenger_email, passenger_password = f"passenger-{uuid.uuid4().hex[:8]}@example.invalid", secrets.token_hex(16)
    secret_values += [staff_password, passenger_password]
    stack.shell(
        "core-api",
        "import json; from accounts.services import create_user_credentials; "
        f"create_user_credentials(email='{staff_email}', raw_password='{staff_password}', "
        "full_name='NFR-010 staff', role='staff'); print('NFR010_JSON=true')",
    )
    staff = stack.http("POST", "/api/core/v1/auth/login", {"email": staff_email, "password": staff_password})
    staff_token = staff["body"]["accessToken"]
    registered = stack.http(
        "POST",
        "/api/core/v1/auth/register",
        {"email": passenger_email, "password": passenger_password, "fullName": "NFR-010 passenger", "phone": ""},
    )
    require(registered["status"] == 201, f"register failed: {registered['status']}")
    passenger_token = stack.http(
        "POST", "/api/core/v1/auth/login", {"email": passenger_email, "password": passenger_password}
    )["body"]["accessToken"]
    secret_values += [staff_token, passenger_token]

    line = stack.http("POST", "/api/core/v1/staff/lines", {"code": "NFR10", "name": "NFR-010 line"}, staff_token)
    require(line["status"] == 201, f"line create failed: {line['status']}")
    line_id = line["body"]["id"]
    subscription = stack.http(
        "POST", "/api/notifications/v1/subscriptions", {"entityType": "LINE", "entityId": line_id}, passenger_token
    )
    require(subscription["status"] == 201, f"subscription failed: {subscription['status']}")

    def inbox() -> list[dict[str, Any]]:
        return stack.http("GET", "/api/notifications/v1/inbox", token=passenger_token)["body"].get("items", [])

    def disruption(title: str) -> dict[str, Any]:
        response = stack.http(
            "POST",
            "/api/core/v1/staff/disruptions",
            {"type": "DELAY", "title": title, "delayMinutes": 7, "scope": {"lineIds": [line_id]}},
            staff_token,
        )
        require(response["status"] == 201, f"disruption create failed: {response['status']} {response['body']}")
        return response

    # 1. Synchronous: validation at the stop entrance needs the accept/reject answer before boarding.
    ids = stack.shell(
        "ticketing-api",
        "import json, uuid; from tickets.models import Ticket, Validator; "
        "v=Validator.objects.create(stop_id=uuid.uuid4(), code='NFR010-'+uuid.uuid4().hex[:6]); "
        "t=Ticket.objects.order_by('issued_at').first(); "
        "print('NFR010_JSON='+json.dumps({'validator':str(v.id),'ticket':str(t.id),'status':t.status}))",
    )
    used_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    validations = [
        stack.shell("ticketing-api", VALIDATE.format(ticket=ids["ticket"], validator=ids["validator"], used_at=used_at))
        for _ in range(2)
    ]
    results["sync_validation"] = {"ticket_status_before": ids["status"], "validations": validations}

    # 2. Asynchronous: disruption -> core outbox -> core relay -> RabbitMQ -> notification consumer -> inbox.
    first = disruption("NFR-010 delay (consumer running)")
    first_id = first["body"]["id"]
    arrived, delay = wait_for(
        lambda: [n for n in inbox() if "consumer running" in n.get("title", "") + n.get("body", "")],
        "first notification",
    )
    results["async_disruption_to_inbox"] = {
        "core_api_response": {"status": first["status"], "elapsed_s": first["elapsed_s"], "disruption_id": first_id},
        "inbox_after_s": delay,
        "notifications": len(arrived),
        "notification": {k: arrived[0].get(k) for k in ("changeType", "entityType", "title")},
    }

    # 3. Decoupling: consumer stopped; core still answers at once; the event waits in RabbitMQ.
    stack.docker("stop", stack.container("notification-consumer"))
    second = disruption("NFR-010 delay (consumer stopped)")
    time.sleep(5)  # give the relay time to publish; nothing may reach the inbox while the consumer is down
    waiting = stack.marked(
        stack.container("ticketing-api"), "python", "-c",
        "import urllib.request as u, json;"
        "d=u.urlopen('http://rabbitmq:15692/metrics/detailed?family=queue_coarse_metrics',timeout=10).read().decode();"
        f"print('{MARKER}'+json.dumps([l for l in d.splitlines() if l.startswith('rabbitmq_detailed_queue_messages{{')]))",
    )  # fmt: skip
    inbox_while_down = [n for n in inbox() if "consumer stopped" in n.get("title", "") + n.get("body", "")]
    stack.docker("start", stack.container("notification-consumer"))
    arrived2, delay2 = wait_for(
        lambda: [n for n in inbox() if "consumer stopped" in n.get("title", "") + n.get("body", "")],
        "notification after consumer restart",
    )
    time.sleep(5)  # a redelivery would show up as a second inbox item
    final = [n for n in inbox() if "consumer stopped" in n.get("title", "") + n.get("body", "")]
    results["async_decoupling"] = {
        "core_api_response_with_consumer_down": {"status": second["status"], "elapsed_s": second["elapsed_s"]},
        "rabbitmq_queue_depth_while_down": waiting,
        "inbox_while_consumer_down": len(inbox_while_down),
        "inbox_after_consumer_start_s": delay2,
        "notifications_after_5_more_seconds": len(final),
    }
    results["finished_at"] = datetime.now(UTC).isoformat()

    text = json.dumps(results, indent=2)
    require(not any(value in text for value in secret_values), "Evidence must not contain generated credentials")
    (out_dir / "results.json").write_text(text + "\n", encoding="utf-8")
    print(text, flush=True)
    require(len(arrived2) == 1 and len(final) == 1, "Notification did not arrive exactly once after the restart")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "results.json").exists(), "Choose a new --out directory; evidence is never overwritten")
    # The runner's own evidence holds a SHA-256 source manifest that gitleaks reports as generic API keys,
    # so it is written outside the committed evidence folder.
    stack_evidence = Path(tempfile.mkdtemp(prefix="nfr010-")) / "stack-evidence.json"
    print(f"MET-83 stack evidence: {stack_evidence}", flush=True)
    demonstrate(stack_evidence, after=lambda project: scenarios(out, project))
