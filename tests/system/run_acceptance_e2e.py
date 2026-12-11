# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-082 (MET-131): one acceptance scenario across the deployed components, over real HTTP.

Run with: uv run tests/system/run_acceptance_e2e.py --evidence <new.json>

Reuses run_distributed_architecture.demonstrate(): a task-owned Docker Compose project from
tests/system/distributed-architecture.compose.yml, images built from an isolated source snapshot, throw-away secrets,
and `down --volumes` on success and on failure. The DATA-01 seed (tests/system/data01.py) provides the network,
schedules, staff account, ticket types and validator. Every step calls the deployed containers over HTTP and then
checks the persisted effect in the owning service. Tokens and passwords stay in memory and are never written.

Steps: A1 consultation, A2 passenger purchase, A3 validation, A4 occupancy (NOT COVERED: occupancy-service is not in
the Compose file), A5 staff disruption -> notification, A6 notification outage and recovery, A7 authorisation.
"""

import argparse
import json
import secrets
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any  # Any: heterogeneous HTTP/JSON/evidence values
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from data01 import EXPECTED, SERVICES, fixture, inspect_all, verify_base
from run_distributed_architecture import demonstrate

SERVICE_DATE = "2026-03-16"  # DATA-01 weekly variant (tests/fixtures/data01/v1/expectations.json)
MARKER = "MET83_JSON="


class Step:
    """One acceptance step: requirement IDs, assertions on response and persisted effect, timing."""

    def __init__(self, record: list[dict[str, Any]], step_id: str, title: str, requirements: list[str]) -> None:
        self.entry: dict[str, Any] = {"id": step_id, "title": title, "requirements": requirements, "checks": []}
        record.append(self.entry)

    def __enter__(self) -> "Step":
        self.started = time.monotonic()
        self.entry["started_at"] = datetime.now(UTC).isoformat()
        return self

    def check(self, condition: bool, what: str) -> None:
        self.entry["checks"].append(what)
        if not condition:
            raise AssertionError(f"{self.entry['id']}: {what}")

    def __exit__(self, exc_type: Any, exc: Any, _tb: Any) -> None:
        self.entry["seconds"] = round(time.monotonic() - self.started, 3)
        self.entry["result"] = "passed" if exc_type is None else "failed"
        if exc is not None:
            self.entry["error"] = str(exc)[:500]


def acceptance(ctx: dict[str, Any]) -> None:
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    ids = expected["ids"]
    dc: Callable[..., str] = ctx["dc"]
    evidence: dict[str, Any] = ctx["evidence"]
    evidence.update(
        requirement="NFR-082",
        task="MET-131",
        scope="Acceptance scenario A1-A7 over real HTTP against the deployed Compose containers",
    )
    steps: list[dict[str, Any]] = []
    evidence["steps"] = steps
    urls: dict[str, str] = ctx["urls"]

    def http(
        service: str, method: str, path: str, body: Any = None, *, token: str = "", key: str = ""
    ) -> tuple[int, Any]:
        headers = {"X-Correlation-Id": f"{ctx['project']}-e2e"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if key:
            headers["Idempotency-Key"] = key
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            urls[service] + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers=headers,
            method=method,
        )
        try:
            with urlopen(request, timeout=10) as response:  # noqa: S310 - task-owned 127.0.0.1 Compose ports
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except HTTPError as error:
            raw = error.read()
            return error.code, json.loads(raw) if raw else None

    def shell(service: str, code: str) -> Any:
        return ctx["shell"](service, code + "; print('" + MARKER + "'+json.dumps(result, default=str))")

    def wait(check: Callable[[], bool], what: str, timeout: float = 60) -> float:
        started = time.monotonic()
        ctx["poll"](check, what, timeout)
        return round(time.monotonic() - started, 3)

    def login(email: str, password: str) -> dict[str, Any]:
        status, body = http("core-api", "POST", "/api/core/v1/auth/login", {"email": email, "password": password})
        if status != 200:
            raise AssertionError(f"login for {email} answered {status}")
        return body

    def inbox(token: str) -> list[dict[str, Any]]:
        status, body = http("notification-api", "GET", "/api/notifications/v1/inbox", token=token)
        if status != 200:
            raise AssertionError(f"inbox answered {status}")
        return body["items"]

    def core_event_id(event_type: str, disruption_id: str) -> str | None:
        found = shell(
            "core-api",
            "import json; from outbox.models import OutboxEvent; "
            f"rows=[str(e.event_id) for e in OutboxEvent.objects.filter(event_type={event_type!r}, "
            f"status='PUBLISHED') if e.body['payload'].get('disruptionId')=={disruption_id!r}]; "
            "result=rows",
        )
        return found[0] if len(found) == 1 else None

    # Setup: DATA-01 seed in every service (the same verified baseline as run_data01.py), both outbox relays started.
    for service in SERVICES:
        fixture(ctx, service)
    verify_base(inspect_all(ctx), expected)
    dc("up", "-d", "core-relay", "relay")
    listed = dc("images", "--format", "json").strip()
    images = json.loads(listed) if listed.startswith("[") else [json.loads(line) for line in listed.splitlines()]
    evidence["images"] = [
        {key: image.get(key) for key in ("ContainerName", "Repository", "Tag", "ID")} for image in images
    ]

    with Step(steps, "A1", "Visitor consults lines, line stops, a departure board and one trip", [
        "FR-001", "FR-002", "FR-005", "FR-009", "FR-024"]) as step:  # fmt: skip
        status, lines = http("core-api", "GET", "/api/core/v1/lines")
        codes = {row["code"]: row["id"] for row in lines["results"]}
        step.check(status == 200 and codes.get("D01-A") == ids["line:A"], "lines list the seeded line D01-A")
        status, line = http("core-api", "GET", f"/api/core/v1/lines/{ids['line:A']}/stops")
        orders = [[stop["code"] for stop in pattern["stops"]] for pattern in line["patterns"]]
        step.check(status == 200 and expected["line_order"]["D01-A"] in orders, "line stops in the seeded order")
        status, board = http(
            "core-api", "GET", f"/api/core/v1/stops/{ids['stop:CEN']}/departures?serviceDate={SERVICE_DATE}"
        )
        departures = [d for d in board["departures"] if d["lineCode"] == "D01-A"]
        times = [d["scheduledDepartureAt"] for d in board["departures"]]
        step.check(status == 200 and departures and times == sorted(times), "board lists D01-A, ordered by time")
        departure = departures[0]
        status, trip = http("core-api", "GET", f"/api/core/v1/trips/{departure['tripId']}?serviceDate={SERVICE_DATE}")
        at_stop = [s for s in trip["stopTimes"] if s["stopId"] == ids["stop:CEN"]]
        step.check(
            status == 200
            and trip["lineCode"] == "D01-A"
            and trip["operationalStatus"] == departure["operationalStatus"]
            and at_stop
            and at_stop[0]["scheduledDepartureAt"] == departure["scheduledDepartureAt"],
            "trip detail agrees with the board for the same trip and date",
        )
        step.entry["observed"] = {"departures_at_CEN": len(board["departures"]), "trip_stops": len(trip["stopTimes"])}

    password_a = secrets.token_urlsafe(18)  # memory only
    email_a = f"{ctx['project']}-a@example.invalid"
    with Step(steps, "A2", "Passenger registers, signs in, lists ticket types, buys a ticket and sees it", [
        "FR-020", "FR-021", "FR-031", "FR-032", "FR-034", "FR-033", "FR-037"]) as step:  # fmt: skip
        status, registered = http(
            "core-api", "POST", "/api/core/v1/auth/register",
            {"email": email_a, "password": password_a, "fullName": "Acceptance Passenger A"},
        )  # fmt: skip
        step.check(status == 201 and registered["role"] == "passenger", "registration creates a passenger")
        session_a = login(email_a, password_a)
        token_a, passenger_a = session_a["accessToken"], session_a["user"]["id"]
        step.check(passenger_a == registered["id"], "sign-in returns the registered account")
        status, types = http("ticketing-api", "GET", "/api/ticketing/v1/ticket-types", token=token_a)
        step.check(status == 200 and any(t["id"] == ids["type:single"] for t in types["results"]), "catalogue")
        purchase_key = str(uuid.uuid4())
        order = {"ticketTypeId": ids["type:single"], "expectedPriceCents": 150, "paymentMethodToken": "sim_approve"}
        status, purchase = http("ticketing-api", "POST", "/api/ticketing/v1/purchases", order, token=token_a,
                                key=purchase_key)  # fmt: skip
        step.check(status == 201 and purchase["status"] == "COMPLETED" and purchase.get("ticketId"), "purchase")
        ticket_id = purchase["ticketId"]
        status, replay = http("ticketing-api", "POST", "/api/ticketing/v1/purchases", order, token=token_a,
                              key=purchase_key)  # fmt: skip
        step.check(replay["id"] == purchase["id"] and replay["ticketId"] == ticket_id, "same key replays the purchase")
        status, tickets = http("ticketing-api", "GET", "/api/ticketing/v1/tickets", token=token_a)
        step.check(status == 200 and [t["id"] for t in tickets["results"]] == [ticket_id], "ticket in the account")
        stored = shell(
            "ticketing-api",
            "import json; from tickets.models import Ticket; from purchases.models import Purchase; "
            f"result={{'tickets':Ticket.objects.filter(passenger_id={passenger_a!r}).count(),"
            f"'purchases':Purchase.objects.filter(passenger_id={passenger_a!r}).count(),"
            f"'status':Purchase.objects.get(id={purchase['id']!r}).status}}",
        )
        step.check(
            stored == {"tickets": 1, "purchases": 1, "status": "COMPLETED"}, "one purchase and one ticket stored"
        )
        payments = shell("payment-sim", "import json; from payments.models import Payment; "
                         "result=Payment.objects.count()")  # fmt: skip
        step.check(payments == 1, "payment-sim recorded exactly one charge")
        step.entry["observed"] = {"stored": stored, "payments": payments}

    with Step(steps, "A3", "Validator validates the ticket; a second use is refused; a retry is replayed", [
        "FR-040", "FR-042", "FR-045", "NFR-013", "NFR-053"]) as step:  # fmt: skip
        validator = ctx["validator_token"]
        first_key = str(uuid.uuid4())
        use = {"ticketId": ticket_id, "validatorId": ids["validator:CEN"], "usedAt": datetime.now(UTC).isoformat()}
        status, accepted = http("ticketing-api", "POST", "/api/ticketing/v1/validations", use, token=validator,
                                key=first_key)  # fmt: skip
        step.check(status == 200 and accepted["result"] == "ACCEPTED", "first validation accepted")
        step.check(accepted["stopId"] == ids["stop:CEN"], "stop derived from the validator")
        status, retried = http("ticketing-api", "POST", "/api/ticketing/v1/validations", use, token=validator,
                               key=first_key)  # fmt: skip
        step.check(status == 200 and retried["attemptId"] == accepted["attemptId"], "same key replays one attempt")
        second = {**use, "usedAt": datetime.now(UTC).isoformat()}  # a later, distinct use
        status, refused = http("ticketing-api", "POST", "/api/ticketing/v1/validations", second, token=validator,
                               key=str(uuid.uuid4()))  # fmt: skip
        step.check(
            status == 200 and refused["result"] == "REJECTED" and refused["reason"] == "NO_JOURNEYS_LEFT",
            "a second distinct use of a single-journey ticket is refused with NO_JOURNEYS_LEFT",
        )
        status, ticket = http("ticketing-api", "GET", f"/api/ticketing/v1/tickets/{ticket_id}", token=token_a)
        step.check(status == 200 and ticket["remainingJourneys"] == 0, "the ticket shows no journeys left")
        attempts = shell(
            "ticketing-api",
            "import json; from tickets.models import ValidationAttempt; "
            f"rows=ValidationAttempt.objects.filter(ticket_id={ticket_id!r}); "
            "result=sorted(r.result for r in rows)",
        )
        step.check(attempts == ["ACCEPTED", "REJECTED"], "exactly two attempts stored (the retry added none)")
        step.entry["observed"] = {"attempts": attempts, "reason": refused["reason"]}

    steps.append(
        {
            "id": "A4",
            "title": "Validation reaches occupancy and the trip's expected crowding updates",
            "requirements": ["FR-050", "FR-051", "NFR-031"],
            "result": "not_covered",
            "reason": "occupancy-service is not part of tests/system/distributed-architecture.compose.yml; "
            "DATA-01 records occupancy as PROVISIONAL_EXCLUDED. Covered elsewhere: occupancy integration tests "
            "(test_nfr031_propagation.py, test_idempotency.py) against real RabbitMQ and PostgreSQL.",
        }
    )

    title_created = f"{ctx['project']} acceptance notice"
    with Step(steps, "A5", "Passenger subscribes; staff creates a disruption; exactly one notification arrives", [
        "FR-060", "FR-064", "FR-069", "FR-090", "FR-101"]) as step:  # fmt: skip
        status, subscription = http(
            "notification-api", "POST", "/api/notifications/v1/subscriptions",
            {"entityType": "LINE", "entityId": ids["line:A"]}, token=token_a,
        )  # fmt: skip
        step.check(status == 201 and subscription["active"], "subscription to line D01-A created")
        staff = login("data01-staff@example.invalid", ctx["test_password"])
        step.check(staff["user"]["role"] == "staff", "staff signs in with the staff role")
        token_staff = staff["accessToken"]
        now = datetime.now(UTC)
        status, disruption = http(
            "core-api", "POST", "/api/core/v1/staff/disruptions",
            {"type": "OTHER", "title": title_created, "description": "NFR-082 acceptance run",
             "effectiveFrom": now.isoformat(), "effectiveTo": (now + timedelta(hours=2)).isoformat(),
             "scope": {"lineIds": [ids["line:A"]]}},
            token=token_staff,
        )  # fmt: skip
        step.check(status == 201, "staff created the disruption")
        disruption_id = disruption["id"]
        status, public = http("core-api", "GET", f"/api/core/v1/disruptions/{disruption_id}")
        step.check(status == 200 and public["title"] == title_created, "the disruption is published to passengers")
        created_event: list[str] = []

        def created_delivered() -> bool:
            event_id = core_event_id("DisruptionCreated", disruption_id)
            if event_id is None:
                return False
            created_event[:] = [event_id]
            return any(item["eventId"] == event_id for item in inbox(token_a))

        step.entry["delivery_seconds"] = wait(created_delivered, "DisruptionCreated notification did not arrive")
        time.sleep(2)  # a duplicate would arrive within the consumer's next poll
        matching = [item for item in inbox(token_a) if item["eventId"] == created_event[0]]
        step.check(len(matching) == 1 and matching[0]["title"] == title_created, "exactly one notification")
        stored = shell(
            "notification-api",
            "import json; from inbox.models import InboxNotification; "
            f"result=InboxNotification.objects.filter(passenger_id={passenger_a!r}, event_id={created_event[0]!r}).count()",
        )
        step.check(stored == 1, "one inbox row stored for that event")

    title_updated = f"{ctx['project']} acceptance notice (updated)"
    with Step(steps, "A6", "Notification service down: consultation still works; the change arrives once on recovery", [
        "NFR-020", "NFR-021", "NFR-023", "NFR-025", "FR-066"]) as step:  # fmt: skip
        dc("stop", "notification-consumer", "notification-api")
        status, _ = http("core-api", "GET", "/api/core/v1/lines")
        step.check(status == 200, "consultation answers while notification-service is down")
        status, _ = http("ticketing-api", "GET", "/api/ticketing/v1/tickets", token=token_a)
        step.check(status == 200, "the account's tickets answer while notification-service is down")
        status, updated = http(
            "core-api", "PATCH", f"/api/core/v1/staff/disruptions/{disruption_id}",
            {"title": title_updated}, token=token_staff,
        )  # fmt: skip
        step.check(status == 200 and updated["title"] == title_updated, "staff changes the disruption")
        updated_event: list[str] = []

        def retained() -> bool:
            event_id = core_event_id("DisruptionUpdated", disruption_id)
            queues = dc("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages")
            depth = [
                line.split("\t") for line in queues.splitlines() if line.startswith("notification-service.events\t")
            ]
            if event_id is None or not depth or int(depth[0][1]) < 1:
                return False
            updated_event[:] = [event_id]
            return True

        wait(retained, "the change was not retained in the notification queue during the outage")
        step.entry["retained_in_queue"] = True
        dc("start", "notification-api", "notification-consumer")
        urls["notification-api"] = "http://" + dc("port", "notification-api", "8000")  # new host port after restart
        wait(lambda: http("notification-api", "GET", "/health/ready")[0] == 200, "notification API did not recover")

        def update_delivered() -> bool:
            return any(item["eventId"] == updated_event[0] for item in inbox(token_a))

        step.entry["recovery_delivery_seconds"] = wait(update_delivered, "the retained change was not delivered")

        def drained() -> bool:
            queues = dc("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages",
                        "messages_unacknowledged")  # fmt: skip
            return "notification-service.events\t0\t0" in queues

        wait(drained, "the notification queue did not drain")
        matching = [item for item in inbox(token_a) if item["eventId"] == updated_event[0]]
        step.check(
            len(matching) == 1 and matching[0]["title"] == title_updated, "exactly one notification after recovery"
        )
        earlier = [item for item in inbox(token_a) if item["eventId"] == created_event[0]]
        step.check(len(earlier) == 1, "the earlier notification was not delivered again")

    with Step(steps, "A7", "Passenger B cannot see A's ticket; a passenger cannot call staff routes", [
        "FR-101", "FR-102", "NFR-050"]) as step:  # fmt: skip
        email_b = f"{ctx['project']}-b@example.invalid"
        password_b = secrets.token_urlsafe(18)  # memory only
        status, _ = http("core-api", "POST", "/api/core/v1/auth/register",
                         {"email": email_b, "password": password_b, "fullName": "Acceptance Passenger B"})  # fmt: skip
        step.check(status == 201, "passenger B registered")
        token_b = login(email_b, password_b)["accessToken"]
        status, tickets_b = http("ticketing-api", "GET", "/api/ticketing/v1/tickets", token=token_b)
        step.check(status == 200 and tickets_b["results"] == [], "B's ticket list is empty")
        status, _ = http("ticketing-api", "GET", f"/api/ticketing/v1/tickets/{ticket_id}", token=token_b)
        step.check(status == 404, "A's ticket is not found for B (existence not revealed)")
        status, inbox_b = http("notification-api", "GET", "/api/notifications/v1/inbox", token=token_b)
        step.check(status == 200 and inbox_b["items"] == [], "B's inbox holds none of A's notifications")
        status, _ = http("core-api", "POST", "/api/core/v1/staff/disruptions",
                         {"type": "OTHER", "title": "not allowed"}, token=token_a)  # fmt: skip
        step.check(status == 403, "a passenger is refused a staff write route")
        status, _ = http("ticketing-api", "GET", f"/api/ticketing/v1/staff/tickets/{ticket_id}", token=token_a)
        step.check(status == 403, "a passenger is refused the staff ticket lookup")
        count = shell("core-api", "import json; from disruptions.models import Disruption; "
                      "result=Disruption.objects.filter(title='not allowed').count()")  # fmt: skip
        step.check(count == 0, "the refused staff write stored nothing")

    failed = [s["id"] for s in steps if s["result"] == "failed"]
    evidence["summary"] = {
        "passed": [s["id"] for s in steps if s["result"] == "passed"],
        "not_covered": [s["id"] for s in steps if s["result"] == "not_covered"],
        "failed": failed,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence", required=True, type=Path, help="new JSON file for the run's evidence")
    demonstrate(parser.parse_args().evidence.resolve(), fixture_hook=acceptance)
