# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-012 / MET-91: delay or stop real dependencies of the disposable MET-83 stack and record what callers see.

Reuses run_distributed_architecture.demonstrate() to build, start, verify and tear down the stack. Scenarios
(.ai/sdd/specs/call-timeouts/design.md): a) payment-sim slow, b) payment-sim stopped, c) RabbitMQ stopped,
d) a backend stopped or hung behind nginx. Results go to --out as JSON; generated passwords and tokens stay in
memory and are never written.

    uv run tests/system/run_call_timeouts.py --out docs/testing/nfr-012-timeouts
"""

import argparse
import json
import secrets
import subprocess
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous HTTP/JSON evidence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from run_distributed_architecture import demonstrate, require

MARKER = "NFR012_JSON="


class Stack:
    def __init__(self, project: str) -> None:
        self.project = project
        self.web = f"http://127.0.0.1:{self.port('web', 8080)}"

    def container(self, service: str) -> str:
        out = self.docker(
            "ps", "-aq",
            "--filter", f"label=com.docker.compose.project={self.project}",
            "--filter", f"label=com.docker.compose.service={service}",
        )  # fmt: skip
        require(bool(out), f"No container for {service}")
        return out.splitlines()[0]

    def port(self, service: str, inner: int) -> str:
        return self.docker("port", self.container(service), str(inner)).splitlines()[0].rsplit(":", 1)[1]

    @staticmethod
    def docker(*args: str, check: bool = True, timeout: int = 180) -> str:
        result = subprocess.run(("docker", *args), capture_output=True, text=True, timeout=timeout)
        if check and result.returncode:
            raise RuntimeError(f"docker {args[0]} failed ({result.returncode}): {result.stderr[-2000:]}")
        return result.stdout.strip()

    def py(self, service: str, code: str, *, shell: bool = True) -> Any:
        argv = ("python", "manage.py", "shell", "-c", code) if shell else ("python", "-c", code)
        out = self.docker("exec", self.container(service), *argv)
        return json.loads(next(line.removeprefix(MARKER) for line in out.splitlines() if line.startswith(MARKER)))

    def http(
        self, method: str, path: str, *, body: Any = None, headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        data = None if body is None else json.dumps(body).encode()
        request = Request(
            self.web + path, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})}
        )
        started = time.monotonic()
        try:
            with urlopen(request, timeout=60) as response:  # noqa: S310  # local disposable stack only
                status, raw, response_headers = response.status, response.read(), dict(response.headers)
        except HTTPError as error:
            status, raw, response_headers = error.code, error.read(), dict(error.headers)
        elapsed = round(time.monotonic() - started, 3)
        try:
            parsed: Any = json.loads(raw)
        except ValueError:
            parsed = raw.decode(errors="replace")[:200]
        return {
            "status": status,
            "elapsed_s": elapsed,
            "content_type": response_headers.get("Content-Type"),
            "retry_after": response_headers.get("Retry-After"),
            "body": parsed,
        }

    def wait(self, check: Any, what: str, timeout: float = 120) -> float:
        started = time.monotonic()
        while time.monotonic() - started < timeout:
            try:
                if check():
                    return round(time.monotonic() - started, 1)
            except (RuntimeError, URLError, OSError, StopIteration, ValueError):
                pass
            time.sleep(0.5)
        raise RuntimeError(f"Timed out waiting for {what}")

    def state(self, service: str) -> dict[str, Any]:
        raw = self.docker("inspect", "--format", "{{json .State}}|{{.RestartCount}}", self.container(service))
        state_json, restarts = raw.rsplit("|", 1)
        state = json.loads(state_json)
        return {"status": state["Status"], "exit_code": state["ExitCode"], "restart_count": int(restarts)}

    def log_count(self, service: str, event: str) -> int:
        result = subprocess.run(("docker", "logs", self.container(service)), capture_output=True, text=True, timeout=60)
        return (result.stdout + result.stderr).count(f'"event": "{event}"')


def purchase_state(stack: Stack, purchase_id: str) -> Any:
    return stack.py(
        "ticketing-api",
        "import json; from purchases.models import Purchase; from tickets.models import Ticket; "
        "from outbox.models import OutboxEvent; "
        f"p=Purchase.objects.get(id='{purchase_id}'); "
        f"o=OutboxEvent.objects.filter(body__payload__purchaseId='{purchase_id}'); "
        f"print('{MARKER}'+json.dumps({{'status':p.status,'attempts':p.attempts,"
        "'tickets':Ticket.objects.filter(purchase_id=p.id).count(),"
        "'outbox':[{'status':e.status,'attempts':e.attempts,'event_id':str(e.event_id)} for e in o]}))",
    )


def payment_state(stack: Stack, purchase_id: str) -> Any:
    # Reads the service token inside the payment-sim container; it is never printed.
    return stack.py(
        "payment-sim",
        "import json,urllib.request,urllib.error\n"
        "t=open('/run/secrets/payment_token').read().strip()\n"
        f"r=urllib.request.Request('http://localhost:8000/api/payment-sim/v1/payments/{purchase_id}',"
        "headers={'Authorization':'Bearer '+t})\n"
        "try:\n d=json.load(urllib.request.urlopen(r,timeout=5)); out={k:d.get(k) for k in ('status','chargeCount','requestCount')}\n"
        "except urllib.error.HTTPError as e:\n out={'http_status':e.code,'recorded':False}\n"
        f"print('{MARKER}'+json.dumps(out))",
        shell=False,
    )


def notification_state(stack: Stack, event_id: str) -> Any:
    return stack.py(
        "notification-api",
        "import json; from inbox.models import InboxEvent, InboxNotification; "
        "from notifications.models import NotificationRecord; "
        f"print('{MARKER}'+json.dumps({{'inbox_events':InboxEvent.objects.filter(event_id='{event_id}').count(),"
        f"'inbox_notifications':InboxNotification.objects.filter(event_id='{event_id}').count(),"
        f"'notification_records':NotificationRecord.objects.filter(event_id='{event_id}').count()}}))",
    )


def scenarios(out_dir: Path, project: str) -> None:
    stack = Stack(project)
    results: dict[str, Any] = {"started_at": datetime.now(UTC).isoformat(), "project": project}
    password = secrets.token_hex(16)
    email = f"nfr012-{uuid.uuid4().hex[:10]}@example.invalid"
    registered = stack.http(
        "POST",
        "/api/core/v1/auth/register",
        body={"email": email, "password": password, "fullName": "NFR-012 passenger", "phone": ""},
    )
    require(registered["status"] == 201, f"register failed: {registered['status']}")
    login = stack.http("POST", "/api/core/v1/auth/login", body={"email": email, "password": password})
    token = login["body"]["accessToken"]
    auth = {"Authorization": f"Bearer {token}"}
    ticket_type = stack.http("GET", "/api/ticketing/v1/ticket-types")["body"]["results"][0]

    def buy(payment_token: str, key: str | None = None) -> tuple[str, dict[str, Any]]:
        key = key or str(uuid.uuid4())
        response = stack.http(
            "POST",
            "/api/ticketing/v1/purchases",
            body={
                "ticketTypeId": ticket_type["id"],
                "expectedPriceCents": ticket_type["priceCents"],
                "paymentMethodToken": payment_token,
            },
            headers={**auth, "Idempotency-Key": key, "X-Correlation-Id": f"nfr012-{uuid.uuid4().hex[:8]}"},
        )
        return key, response

    def pid(response: dict[str, Any]) -> str:
        return str(response["body"]["id"])

    # a) payment-sim slower than ticketing's read timeout (token sim_slow, SIM_SLOW_SECONDS default 4 s > read 3 s)
    key, slow = buy("sim_slow")
    time.sleep(2)  # let payment-sim finish its delayed answer before inspecting it
    retry = buy("sim_slow", key)[1]
    results["a_payment_sim_slow"] = {
        "response": slow,
        "purchase": purchase_state(stack, pid(slow)),
        "payment_sim": payment_state(stack, pid(slow)),
        "client_retry_same_key": {"response": retry, "payment_sim_after_retry": payment_state(stack, pid(slow))},
    }

    # b) payment-sim stopped, then started again
    stack.docker("stop", stack.container("payment-sim"))
    key, down = buy("sim_approve")
    state_down = purchase_state(stack, pid(down))
    stack.docker("start", stack.container("payment-sim"))
    back_after = stack.wait(
        lambda: stack.py("payment-sim", f"print('{MARKER}'+'true')", shell=False), "payment-sim restart"
    )
    results["b_payment_sim_stopped"] = {
        "response": down,
        "purchase": state_down,
        "payment_sim_back_after_s": back_after,
        "client_retry_same_key": {"response": buy("sim_approve", key)[1], "purchase": purchase_state(stack, pid(down))},
        "payment_sim_record_for_pending_purchase": payment_state(stack, pid(down)),
        "new_purchase_after_recovery": buy("sim_approve")[1],
    }

    # c) RabbitMQ stopped: purchase still 201; relay and consumer exit and are restarted; events published once later
    relay_before, consumer_before = stack.state("relay"), stack.state("notification-consumer")
    stack.docker("stop", stack.container("rabbitmq"))
    stopped_at = time.monotonic()
    _, during = buy("sim_approve")
    started = time.monotonic()
    once = subprocess.run(
        ("docker", "exec", stack.container("ticketing-api"), "python", "manage.py", "publish_outbox", "--once"),
        capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    once_result = {
        "exit_code": once.returncode,
        "elapsed_s": round(time.monotonic() - started, 3),
        "stderr_tail": once.stderr.strip().splitlines()[-1:],
    }
    stack.wait(
        lambda: stack.state("relay")["restart_count"] > relay_before["restart_count"], "relay restart", timeout=90
    )
    stack.wait(
        lambda: stack.state("notification-consumer")["restart_count"] > consumer_before["restart_count"],
        "consumer restart",
        timeout=90,
    )
    while_down = purchase_state(stack, pid(during))
    down_seconds = round(time.monotonic() - stopped_at, 1)
    relay_down, consumer_down = stack.state("relay"), stack.state("notification-consumer")
    stack.docker("start", stack.container("rabbitmq"))
    rabbit_back_s = stack.wait(
        lambda: (
            subprocess.run(
                (
                    "docker",
                    "exec",
                    stack.container("rabbitmq"),
                    "rabbitmq-diagnostics",
                    "-q",
                    "check_port_connectivity",
                ),
                capture_output=True,
                timeout=60,
            ).returncode
            == 0
        ),
        "RabbitMQ ready",
    )
    published_after_s = stack.wait(
        lambda: purchase_state(stack, pid(during))["outbox"][0]["status"] == "PUBLISHED",
        "outbox published",
        timeout=300,
    )
    event_id = purchase_state(stack, pid(during))["outbox"][0]["event_id"]
    delivered_after_s = stack.wait(
        lambda: notification_state(stack, event_id)["inbox_notifications"] >= 1, "inbox notification", timeout=300
    )
    time.sleep(5)  # allow any duplicate delivery to show up before counting
    results["c_rabbitmq_stopped"] = {
        "purchase_response_while_down": during,
        "purchase_while_down": while_down,
        "broker_down_for_s": down_seconds,
        "publish_outbox_once_while_down": once_result,
        "relay_state_while_down": relay_down,
        "consumer_state_while_down": consumer_down,
        "relay_connection_failed_log_lines": stack.log_count("relay", "outbox_relay_connection_failed"),
        "consumer_connection_lost_log_lines": stack.log_count(
            "notification-consumer", "notification_consumer_connection_lost"
        ),
        "rabbitmq_ready_after_start_s": rabbit_back_s,
        "outbox_published_after_broker_ready_s": published_after_s,
        "inbox_delivered_after_publish_s": delivered_after_s,
        "purchase_after_recovery": purchase_state(stack, pid(during)),
        "notification_after_recovery": notification_state(stack, event_id),
        "relay_after_recovery": stack.state("relay"),
        "consumer_after_recovery": stack.state("notification-consumer"),
    }

    # d) backend stopped (core) and hung (notification paused) behind nginx
    stack.docker("stop", stack.container("core-api"))
    core_down = stack.http("GET", "/api/core/v1/lines", headers={"X-Correlation-Id": "nfr012-core-down"})
    stack.docker("start", stack.container("core-api"))
    core_back_s = stack.wait(lambda: stack.http("GET", "/api/core/v1/lines")["status"] == 200, "core-api back")
    stack.docker("pause", stack.container("notification-api"))
    try:
        hung = stack.http(
            "GET", "/api/notifications/v1/inbox", headers={**auth, "X-Correlation-Id": "nfr012-notification-hung"}
        )
    finally:
        stack.docker("unpause", stack.container("notification-api"))
    results["d_backend_behind_nginx"] = {
        "core_api_stopped": core_down,
        "core_api_back_after_s": core_back_s,
        "notification_api_paused": hung,
        "notification_api_after_unpause": stack.http("GET", "/api/notifications/v1/inbox", headers=auth)["status"],
    }
    results["finished_at"] = datetime.now(UTC).isoformat()
    text = json.dumps(results, indent=2)
    require(token not in text and password not in text, "Evidence must not contain generated credentials")
    (out_dir / "results.json").write_text(text + "\n", encoding="utf-8")
    print(text, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "results.json").exists(), "Choose a new --out directory; evidence is never overwritten")
    # The MET-83 runner's own evidence holds a SHA-256 manifest of source files that gitleaks reports as generic API
    # keys, so it is written outside the committed evidence folder.
    stack_evidence = Path(tempfile.mkdtemp(prefix="nfr012-")) / "stack-evidence.json"
    print(f"MET-83 stack evidence: {stack_evidence}", flush=True)
    demonstrate(stack_evidence, after=lambda project: scenarios(out, project))
