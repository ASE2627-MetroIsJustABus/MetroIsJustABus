"""NFR-020 / MET-96: disable the notification application boundary on the disposable MET-83 stack.

Reuses run_distributed_architecture.demonstrate(on_stack=...) for build, generated secrets and owned cleanup.
On the healthy stack, through the passenger ingress (web nginx), it:

1. seeds the demo network and one published schedule in core-backend (owning service);
2. records the consultation baseline (lines, stops, line stops, stop lines, line schedule, stop departures);
3. stops notification-api and notification-consumer;
4. checks the function matrix: consultation answers 200 with the baseline body, a new passenger registers,
   signs in and buys a ticket; notification functions answer DEPENDENCY_UNAVAILABLE within the bound; the
   purchase event waits in the durable notification queue;
5. starts both services again and checks the passenger's inbox shows that purchase exactly once.

Design: .ai/sdd/specs/component-isolation/design.md. Results are written to the evidence path; tokens and
passwords are never written.
"""

import json
import secrets
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous HTTP/Docker evidence JSON
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from run_distributed_architecture import demonstrate, poll, require

MARKER = "NFR020_JSON="
SERVICE_DATE = "2026-06-08"  # Inside the seeded schedule's validity window; every weekday runs.
NOTIFICATION = ("notification-api", "notification-consumer")
QUEUE = "notification-service.events"
TIMEOUT_S = 15  # Above nginx's 10 s proxy bound: a hang fails the check instead of passing silently.
SEED = """
import json
from datetime import date, time
from django.core.management import call_command
from network.models import Line, RoutePattern, Stop
from schedules.models import ScheduleVariant
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule
call_command('seed_network', verbosity=0)
line = Line.objects.get(code='L1')
pattern = RoutePattern.objects.get(line=line, direction_label='Outbound', revision=1)
ps = list(pattern.pattern_stops.order_by('position').values_list('id', flat=True))
schedule = create_schedule(
    line=line, name='NFR-020 isolation', valid_from=date(2026, 1, 1), valid_to=date(2027, 12, 31),
    variants=[VariantSpec(code='DAILY', name='Every day', condition_type=ScheduleVariant.ConditionType.WEEKLY,
                          weekdays=[1, 2, 3, 4, 5, 6, 7])],
)
create_scheduled_trip(
    schedule, schedule.variants.get(), pattern=pattern, public_identifier='ISO-0800', start_time=time(8, 0),
    stop_times=[StopTimeSpec(ps[0], 0, 0), StopTimeSpec(ps[1], 10, 11), StopTimeSpec(ps[2], 20, 20)],
)
publish_schedule(schedule)
print('NFR020_JSON=' + json.dumps({
    'line_id': str(line.id), 'stop_id': str(Stop.objects.get(code='S-UNI').id), 'trip': 'ISO-0800',
}))
"""


class Ingress:
    """HTTP through the passenger web ingress, exactly as the browser reaches the backends."""

    def __init__(self, base: str, correlation: str) -> None:
        self.base = base
        self.correlation = correlation
        self.token = ""

    def call(self, path: str, body: dict[str, Any] | None = None, *, idempotent: bool = False) -> dict[str, Any]:
        headers = {"X-Correlation-Id": self.correlation, "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        if idempotent:
            headers["Idempotency-Key"] = str(uuid.uuid4())
        data = json.dumps(body).encode() if body is not None else None
        started = time.monotonic()
        try:
            with urlopen(Request(self.base + path, data=data, headers=headers), timeout=TIMEOUT_S) as response:  # noqa: S310  # local stack
                status, raw = response.status, response.read()
        except HTTPError as error:
            status, raw = error.code, error.read()
        elapsed_ms = round((time.monotonic() - started) * 1000)
        try:
            parsed: Any = json.loads(raw) if raw else None
        except ValueError:
            parsed = raw[:200].decode(errors="replace")
        return {"path": path, "status": status, "elapsed_ms": elapsed_ms, "body": parsed}


def consultation_paths(seed: dict[str, str]) -> dict[str, str]:
    line, stop, day = seed["line_id"], seed["stop_id"], SERVICE_DATE
    return {
        "lines": "/api/core/v1/lines",
        "stops": "/api/core/v1/stops",
        "line stops": f"/api/core/v1/lines/{line}/stops",
        "stop lines": f"/api/core/v1/stops/{stop}/lines",
        "line schedule": f"/api/core/v1/lines/{line}/schedule?serviceDate={day}",
        "stop departures": f"/api/core/v1/stops/{stop}/departures?serviceDate={day}",
    }


NOTIFICATION_PATHS = {
    "inbox": "/api/notifications/v1/inbox",
    "subscriptions": "/api/notifications/v1/subscriptions",
    "preferences": "/api/notifications/v1/preferences",
}


def scenario(evidence: dict[str, Any], project: str, dc: Callable[..., str]) -> None:
    def shell(service: str, code: str) -> dict[str, Any]:
        output = dc("exec", "-T", service, "python", "manage.py", "shell", "-c", code, timeout=180)
        return json.loads(next(line.removeprefix(MARKER) for line in output.splitlines() if line.startswith(MARKER)))

    def running(service: str) -> bool:
        return service in dc("ps", "--status", "running", "--services").split()

    def queue() -> dict[str, int]:
        rows = dc("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages", "consumers")
        for row in rows.splitlines():
            name, *counts = row.split("\t")
            if name == QUEUE:
                return {"messages": int(counts[0]), "consumers": int(counts[1])}
        raise RuntimeError(f"Queue {QUEUE} not found")

    web = Ingress("http://" + dc("port", "web", "8080"), f"nfr020-{project}")
    evidence["seed"] = seed = shell("core-api", SEED)
    paths = consultation_paths(seed)
    # Relay and consumer already run (MET-83 flow); the stack is healthy and the queue is consumed.
    poll(lambda: queue()["consumers"] >= 1 and queue()["messages"] == 0, "Notification queue not drained at start")

    # Baseline: consultation and an anonymous notification call through the ingress, all services up.
    baseline = {name: web.call(path) for name, path in paths.items()}
    for name, result in baseline.items():
        require(result["status"] == 200, f"Baseline {name} failed: {result}")
    require(any(row["id"] == seed["line_id"] for row in baseline["lines"]["body"]["results"]), "Line not listed")
    require(seed["trip"] in json.dumps(baseline["line schedule"]["body"]), "Published trip not in line schedule")
    require(seed["trip"] in json.dumps(baseline["stop departures"]["body"]), "Published trip not in departures")
    baseline_notification = web.call(NOTIFICATION_PATHS["inbox"])
    require(baseline_notification["status"] == 401, f"Inbox should require sign-in: {baseline_notification}")
    evidence["baseline"] = {"consultation": baseline, "anonymous_inbox": baseline_notification, "queue": queue()}

    # Outage: disable the notification application boundary (API and event consumer).
    print("NFR-020: stopping notification-api and notification-consumer...", flush=True)
    dc("stop", *NOTIFICATION)
    require(not any(running(service) for service in NOTIFICATION), "Notification services still running")
    stopped_at = datetime.now(UTC).isoformat()

    consultation = {name: web.call(path) for name, path in paths.items()}
    for name, result in consultation.items():
        require(result["status"] == 200, f"Consultation {name} failed during the outage: {result}")
        require(result["body"] == baseline[name]["body"], f"Consultation {name} changed during the outage")

    email = f"nfr020-{uuid.uuid4().hex[:12]}@example.invalid"
    password = secrets.token_urlsafe(18)
    register = web.call("/api/core/v1/auth/register", {"email": email, "password": password, "fullName": "Isolation"})
    require(register["status"] == 201, f"Registration failed during the outage: {register['status']}")
    login = web.call("/api/core/v1/auth/login", {"email": email, "password": password})
    require(login["status"] == 200, f"Sign-in failed during the outage: {login['status']}")
    web.token = login["body"]["accessToken"]
    login["body"] = {"user": login["body"]["user"]["id"]}  # Never keep the token in evidence.
    types = web.call("/api/ticketing/v1/ticket-types")
    require(types["status"] == 200 and types["body"]["results"], f"Ticket types failed: {types}")
    ticket_type = types["body"]["results"][0]
    purchase = web.call(
        "/api/ticketing/v1/purchases",
        {"ticketTypeId": ticket_type["id"], "expectedPriceCents": ticket_type["priceCents"],
         "paymentMethodToken": "sim_approve"},
        idempotent=True,
    )  # fmt: skip
    require(
        purchase["status"] == 201 and purchase["body"]["status"] == "COMPLETED",
        f"Ticket purchase failed during the outage: {purchase}",
    )
    tickets = web.call("/api/ticketing/v1/tickets")
    require(
        tickets["status"] == 200 and purchase["body"]["ticketId"] in json.dumps(tickets["body"]),
        f"Issued ticket not listed during the outage: {tickets['status']}",
    )

    affected = {name: web.call(path) for name, path in NOTIFICATION_PATHS.items()}
    for name, result in affected.items():
        require(result["status"] in (502, 503, 504), f"{name} did not report the outage: {result}")
        require(
            isinstance(result["body"], dict) and result["body"]["error"]["code"] == "DEPENDENCY_UNAVAILABLE",
            f"{name} did not use the standard error shape: {result}",
        )

    # The purchase event leaves ticketing (relay) and waits, durable, for the stopped consumer.
    poll(lambda: queue()["messages"] >= 1, "Purchase event did not reach the notification queue", timeout=60)
    during_queue = queue()
    require(during_queue["consumers"] == 0, f"A consumer is still attached during the outage: {during_queue}")
    event = shell(
        "ticketing-api",
        "import json; from outbox.models import OutboxEvent; "
        f"e=OutboxEvent.objects.get(body__payload__purchaseId={purchase['body']['id']!r}); "
        "print('NFR020_JSON='+json.dumps({'event_id':str(e.event_id),'status':e.status}))",
    )
    require(event["status"] == "PUBLISHED", f"Purchase event not published during the outage: {event}")
    evidence["outage"] = {
        "stopped": list(NOTIFICATION),
        "stopped_at": stopped_at,
        "consultation": consultation,
        "consultation_equal_to_baseline": True,
        "register": {"status": register["status"], "elapsed_ms": register["elapsed_ms"]},
        "login": {"status": login["status"], "elapsed_ms": login["elapsed_ms"]},
        "ticket_types": {"status": types["status"], "elapsed_ms": types["elapsed_ms"]},
        "purchase": purchase,
        "tickets": {"status": tickets["status"], "elapsed_ms": tickets["elapsed_ms"]},
        "affected": affected,
        "queue": during_queue,
        "purchase_event": event,
        "core_ready": web.call("/api/core/v1/lines?limit=1")["status"],
    }

    # Recovery: start the notification boundary again; the retained event is processed once.
    print("NFR-020: starting notification-api and notification-consumer again...", flush=True)
    started = time.monotonic()
    dc("start", *NOTIFICATION)
    poll(lambda: web.call(NOTIFICATION_PATHS["inbox"])["status"] == 200, "Inbox did not recover", timeout=120)
    poll(lambda: queue()["messages"] == 0 and queue()["consumers"] >= 1, "Queue did not drain", timeout=120)

    def inbox_items() -> list[dict[str, Any]]:
        return web.call(NOTIFICATION_PATHS["inbox"])["body"]["items"]

    poll(lambda: len(inbox_items()) == 1, "Purchase notification did not appear after recovery", timeout=60)
    items = inbox_items()
    require(items[0]["eventId"] == event["event_id"], "Inbox notification is not the retained purchase event")
    evidence["recovery"] = {
        "recovered_after_s": round(time.monotonic() - started, 1),
        "inbox_items": len(items),
        "inbox_event_id": items[0]["eventId"],
        "queue": queue(),
        "affected_after_recovery": {name: web.call(path)["status"] for name, path in NOTIFICATION_PATHS.items()},
        "consultation_after_recovery": {name: web.call(path)["status"] for name, path in paths.items()},
    }
    require(
        all(status == 200 for status in evidence["recovery"]["affected_after_recovery"].values()),
        "Notification functions did not recover",
    )
    evidence["function_matrix"] = {
        "unaffected (worked during the outage)": [*paths, "register", "login", "ticket types", "purchase",
                                                   "ticket list"],
        "affected (DEPENDENCY_UNAVAILABLE during the outage, recovered after restart)": list(NOTIFICATION_PATHS),
        "deferred (retained in durable queue, delivered once after recovery)": ["purchase confirmation inbox"],
    }  # fmt: skip
    evidence["result"] = "passed"


def verify(evidence_path: Path) -> dict[str, Any]:
    """Run the NFR-020 deployed check and write its evidence to a new file."""
    require(not evidence_path.exists(), "Choose a new evidence path; existing evidence is never overwritten")
    evidence: dict[str, Any] = {
        "requirement": "NFR-020",
        "task": "MET-96",
        "environment": "disposable local Docker Compose (MET-83 stack); NOT shared dev",
        "started_at": datetime.now(UTC).isoformat(),
        "result": "incomplete",
    }
    # The stack's own evidence holds a source SHA-256 manifest, so it is kept outside committed evidence.
    stack_evidence = Path(tempfile.mkdtemp(prefix="nfr020-")) / "stack-evidence.json"
    evidence["stack_evidence"] = "temporary file outside the repository (MET-83 runner)"
    try:
        demonstrate(stack_evidence, on_stack=lambda project, dc: scenario(evidence, project, dc))
    except Exception as error:
        evidence["result"] = "failed"
        evidence["error"] = str(error)[-4000:]
        raise
    finally:
        evidence["finished_at"] = datetime.now(UTC).isoformat()
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(f"NFR-020 evidence: {evidence_path}", flush=True)
    return evidence


if __name__ == "__main__":  # pragma: no cover - use run_component_isolation.py
    raise SystemExit("Run tests/system/run_component_isolation.py")
