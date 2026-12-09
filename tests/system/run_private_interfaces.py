# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""MET-86 / NFR-004: reuse one disposable deployment for actual boundary checks."""

import argparse
import json
import uuid
from pathlib import Path
from typing import Any  # Any: existing deployment callback / compact semantic JSON
from urllib.request import Request, urlopen

from data01 import fixture, http
from run_distributed_architecture import demonstrate

OWNER_CHECK = """
import json
from django.conf import settings
from django.db import connection
assert set(settings.DATABASES) == {'default'}
with connection.cursor() as cursor:
    cursor.execute('select current_database(), current_user')
    name, user = cursor.fetchone()
print('MET83_JSON='+json.dumps({'database':name,'user':user,'host':settings.DATABASES['default']['HOST'],'aliases':list(settings.DATABASES)}))
"""

DENIAL_CHECK = """
import json,re,socket,psycopg
from django.conf import settings
cfg=settings.DATABASES['default']
with socket.create_connection((TARGET_HOST,5432),timeout=2):
    pass
try:
    conn=psycopg.connect(host=TARGET_HOST,port=5432,dbname=TARGET_DATABASE,user=cfg['USER'],password=cfg['PASSWORD'],connect_timeout=3)
except psycopg.OperationalError as exc:
    message=str(exc)
    rejection=re.search(r'password authentication failed for user "[^"\\r\\n]+"',message)
    assert rejection is not None, 'Expected authentication denial, not another connection error'
    print('MET83_JSON='+json.dumps({'tcp_reachable':True,'target_host':TARGET_HOST,'target_database':TARGET_DATABASE,'credential_owner':cfg['NAME'],'denial':rejection.group(0),'sqlstate':exc.sqlstate or 'unknown'}))
else:
    conn.close()
    raise AssertionError('Cross-owner database connection unexpectedly authorised')
"""


def verify(evidence_path: Path) -> None:
    if evidence_path.exists():
        raise ValueError("Choose a new evidence path")
    result: dict[str, Any] = {"task": "MET-86", "requirement": "NFR-004", "result": "incomplete"}

    def boundaries(ctx: dict[str, Any]) -> None:
        ctx["evidence"]["task"] = "MET-86 / NFR-004"
        result["project"] = ctx["project"]
        result["owners"] = {}
        for service, owner in (
            ("core-api", "core"),
            ("ticketing-api", "ticketing"),
            ("notification-api", "notification"),
        ):
            observed = ctx["shell"](service, OWNER_CHECK)
            assert observed["database"] == owner and observed["user"] == owner
            result["owners"][service] = observed
        result["cross_owner_attempts"] = []
        for caller, host, database in (
            ("ticketing-api", "notification-db", "notification"),
            ("notification-api", "ticketing-db", "ticketing"),
        ):
            # Only the caller's already-configured credentials are used. No target password is supplied.
            observed = ctx["shell"](caller, f"TARGET_HOST={host!r}; TARGET_DATABASE={database!r}\n" + DENIAL_CHECK)
            result["cross_owner_attempts"].append({"caller": caller, **observed})
        for service in ("core-api", "ticketing-api"):
            fixture(ctx, service)
        status, login = http(
            ctx,
            "core-api",
            "/api/core/v1/auth/login",
            {"email": "data01-passenger@example.invalid", "password": ctx["test_password"]},
        )
        assert status == 200
        expected = json.loads(
            (Path(__file__).resolve().parents[2] / "tests/fixtures/data01/v1/expectations.json").read_text()
        )
        payload = {
            "ticketTypeId": expected["ids"]["type:single"],
            "expectedPriceCents": 150,
            "paymentMethodToken": "sim_approve",
        }
        request = Request(
            ctx["urls"]["ticketing-api"] + "/api/ticketing/v1/purchases",
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + login["accessToken"],
                "Idempotency-Key": str(uuid.uuid4()),
                "X-Correlation-Id": "met86-explicit-interfaces",
            },
        )
        with urlopen(request, timeout=10) as response:
            purchase = json.load(response)
            assert response.status == 201 and purchase["status"] == "COMPLETED"
        ctx["dc"]("exec", "-T", "ticketing-api", "python", "manage.py", "publish_outbox", "--once")

        def arrived() -> bool:
            code, inbox = http(ctx, "notification-api", "/api/notifications/v1/inbox", token=login["accessToken"])
            return code == 200 and len(inbox["items"]) == 1 and purchase["ticketId"] in inbox["items"][0]["body"]

        ctx["poll"](arrived, "Actual AMQP consumer confirmation did not reach the passenger inbox")
        status, inbox = http(ctx, "notification-api", "/api/notifications/v1/inbox", token=login["accessToken"])
        event = ctx["shell"](
            "ticketing-api",
            "import json; from outbox.models import OutboxEvent; e=OutboxEvent.objects.get(); assert e.status=='PUBLISHED'; print('MET83_JSON='+json.dumps({'event_id':str(e.event_id),'routing_key':e.routing_key,'type':e.event_type,'producer':e.body['producer'],'version':e.body['version']}))",
        )
        assert event["event_id"] == inbox["items"][0]["eventId"]
        payment = ctx["shell"](
            "payment-sim",
            "import json; from payments.models import Payment; p=Payment.objects.get(); assert p.status=='APPROVED' and p.charge_count==1; print('MET83_JSON='+json.dumps({'approved':True,'charge_count':p.charge_count,'database_owner':'payment-sim'}))",
        )
        result["business"] = {
            "purchase_http": 201,
            "purchase_id": purchase["id"],
            "ticket_id": purchase["ticketId"],
            "notification_http": status,
            "inbox_count": len(inbox["items"]),
            "event": event,
            "payment": payment,
        }
        result["result"] = "passed"
        print(
            "NFR-004: owner access passed; both cross-owner connections denied by PostgreSQL; real purchase/payment/event/inbox passed",
            flush=True,
        )

    child = evidence_path.with_name(evidence_path.stem + "-environment.json")
    try:
        demonstrate(child, fixture_hook=boundaries)
    except Exception as exc:
        result.update(result="failed", error=str(exc))
        raise
    finally:
        if child.exists():
            result["cleanup_exit_code"] = json.loads(child.read_text())["cleanup_exit_code"]
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True, type=Path)
    verify(parser.parse_args().evidence.resolve())
