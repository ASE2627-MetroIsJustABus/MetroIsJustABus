# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""E2E-02 / MET-179: registration, ticket purchase and account ticket views on the MET-83 stack.

Reuses run_distributed_architecture.demonstrate(): it builds the images from an allowlisted snapshot of the
working tree, starts the disposable stack and runs the NFR-001 browser purchase. `on_stack` then runs the E2E-02
browser journey (`npm run test:e2e02`, apps/web/tests/e2e02-account-tickets.spec.ts) in the browser image against the
same web container, and reconciles what the browser saw with the ticketing and payment-sim records (checks E2-05,
E2-06, E2-08 of .ai/sdd/specs/e2e-account-tickets/requirements.md). Payment is simulated (A-04): payment-sim with the
approving token, never a real payment.

Writes to --out: summary.json (checks, reconciliation, source and image identity) and journey.json (browser side).
The stack evidence goes to --stack-evidence (a new path, outside the repository).

    uv run tests/system/run_e2e02_account_tickets.py --out <new dir> --stack-evidence <tmp>/e2e02-stack.json
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any  # Any: JSON evidence and the runner's `dc` callback

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_distributed_architecture import demonstrate  # noqa: E402

MARKER = "MET83_JSON="
REQUIREMENTS = ["FR-031", "FR-033", "FR-034", "FR-036", "FR-037", "FR-081", "FR-102", "NFR-013", "NFR-033"]
PAYMENT_NOTE = "simulated (payment-sim, sim_approve); no real payment"
BROWSER_COMMAND = ("browser", "npm", "run", "test:e2e02", "--", "--reporter=list,json")
STATUS_LABELS = {
    "ISSUED": "Issued",
    "ACTIVE": "Active",
    "USED_UP": "Used up",
    "EXPIRED": "Expired",
    "CANCELLED": "Cancelled",
}

# Runs in the ticketing container with its own settings. Input (ids only, no secrets) arrives on stdin.
TICKETING_STATE = """
import json, sys
from outbox.models import OutboxEvent
from purchases.models import Purchase
from tickets.models import Ticket, TicketStateChange
j = json.load(sys.stdin)
out = {"purchases": {}}
for name in ("first", "retried"):
    rows = Purchase.objects.filter(passenger_id=j["a"], idempotency_key=j[name])
    ids = [str(i) for i in rows.values_list("id", flat=True)]
    tickets = Ticket.objects.filter(purchase__in=rows).select_related("ticket_type")
    out["purchases"][name] = {
        "purchase_ids": ids,
        "statuses": list(rows.values_list("status", flat=True)),
        "tickets": [
            {"id": str(t.id), "passenger_id": str(t.passenger_id), "terms": t.terms_snapshot,
             "price_cents": t.price_cents, "currency": t.currency, "status": t.status,
             "type_name": t.ticket_type.name}
            for t in tickets
        ],
        "issued_state_changes": TicketStateChange.objects.filter(ticket__in=tickets, to_status="ISSUED").count(),
        "outbox_events": OutboxEvent.objects.filter(body__payload__purchaseId__in=ids).count(),
    }
out["tickets_a"] = sorted(str(i) for i in Ticket.objects.filter(passenger_id=j["a"]).values_list("id", flat=True))
out["tickets_b"] = Ticket.objects.filter(passenger_id=j["b"]).count()
print("MET83_JSON=" + json.dumps(out))
"""

PAYMENT_STATE = """
import json, sys
from payments.models import Payment
ids = json.load(sys.stdin)
rows = Payment.objects.filter(idempotency_key__in=ids)
print("MET83_JSON=" + json.dumps([
    {"purchase_id": str(r.idempotency_key), "status": r.status, "charge_count": r.charge_count,
     "request_count": r.request_count}
    for r in rows
]))
"""


def query(dc: Callable[..., str], service: str, code: str, data: Any) -> Any:
    """Run read-only ORM code in a service container and return its marked JSON line."""
    output = dc("exec", "-T", service, "python", "manage.py", "shell", "-c", code, input_text=json.dumps(data))
    return json.loads(next(line.removeprefix(MARKER) for line in output.splitlines() if line.startswith(MARKER)))


def expected_ticket_display(ticket: dict[str, Any]) -> dict[str, Any]:
    """Project the stored ticket into the English labels passengers see."""
    cents = ticket["price_cents"]
    major, minor = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    terms = ticket["terms"]
    return {
        "ticketId": ticket["id"],
        "typeName": ticket["type_name"],
        "status": f"Status: {STATUS_LABELS[ticket['status']]}",
        "price": f"{sign}{major}.{minor:02d} {ticket['currency']}",
        "terms": sorted(
            f"{name}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))}"
            for name, value in (terms.items() if isinstance(terms, dict) else ())
        ),
    }


def ticketing_checks(journey: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    """E2-05, E2-06 and E2-08 against the ticketing database."""
    a = journey["passenger_a"]["id"]
    checks = []
    for name in ("first", "retried"):
        row = state["purchases"][name]
        tickets = row["tickets"]
        checks.append(
            {
                "id": "E2-08",
                "name": f"{name} purchase: one purchase, ticket, ISSUED state change and outbox event",
                "passed": len(row["purchase_ids"]) == 1
                and row["purchase_ids"][0] == journey[name]["purchase_id"]
                and row["statuses"] == ["COMPLETED"]
                and len(tickets) == 1
                and tickets[0]["id"] == journey[name]["ticket_id"]
                and row["issued_state_changes"] == 1
                and row["outbox_events"] == 1,
                "observed": row,
            }
        )
    stored = {t["id"]: t for name in ("first", "retried") for t in state["purchases"][name]["tickets"]}
    for api in journey["api_tickets_a"]:
        db = stored.get(api["id"], {})
        checks.append(
            {
                "id": "E2-05",
                "name": f"API ticket {api['id']} equals the stored row",
                "passed": db.get("passenger_id") == a
                and db.get("terms") == api["terms"]
                and db.get("price_cents") == api["priceCents"]
                and db.get("currency") == api["currency"]
                and db.get("status") == api["status"]
                and db.get("type_name") == api["ticketType"]["name"],
            }
        )
    rendered = sorted(
        (dict(ticket, terms=sorted(ticket["terms"])) for ticket in journey["rendered_tickets_a"]),
        key=lambda ticket: ticket["ticketId"],
    )
    expected = [expected_ticket_display(stored[ticket_id]) for ticket_id in sorted(stored)]
    checks.append(
        {
            "id": "E2-05",
            "name": "My tickets shows the passenger's stored tickets with matching type, terms, price and status",
            "passed": rendered == expected
            and [ticket["ticketId"] for ticket in rendered] == state["tickets_a"]
            and len(rendered) == 2,
            "observed": {"rendered": rendered, "expected": expected, "stored_ids": state["tickets_a"]},
        }
    )
    checks.append(
        {
            "id": "E2-06",
            "name": "second passenger owns no tickets and gets 404 on a foreign ticket",
            "passed": state["tickets_b"] == 0 and journey["passenger_b_foreign_detail_status"] == 404,
        }
    )
    return checks


def payment_checks(journey: dict[str, Any], payments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """E2-08 in payment-sim: one approved charge per purchase, also for the retried one."""
    expected = sorted(journey[name]["purchase_id"] for name in ("first", "retried"))
    return [
        {
            "id": "E2-08",
            "name": "payment-sim: one approved charge per purchase",
            "passed": sorted(p["purchase_id"] for p in payments) == expected
            and all(p["charge_count"] == 1 and p["status"] == "APPROVED" for p in payments),
            "observed": payments,
        }
    ]


def journey_checks(journey: dict[str, Any]) -> list[dict[str, Any]]:
    """E2-01 to E2-04 and E2-07 as asserted by the browser journey itself."""
    retried = journey["retried"]
    return [
        {"id": "E2-01..E2-04", "name": "browser journey passed", "passed": journey.get("result") == "passed"},
        {
            "id": "E2-07",
            "name": "lost response retried with the same Idempotency-Key and the stored response",
            "passed": retried["same_key"] is True and retried["lost_response_status"] == retried["retry_status"] == 201,
        },
    ]


def verify(out: Path, stack: Path) -> dict[str, Any]:
    """Run the scenario on a fresh stack and return summary.json's content."""
    if (out / "summary.json").exists():
        raise ValueError("Choose a new --out directory; evidence is never overwritten")
    outcome: dict[str, Any] = {"checks": []}

    def on_stack(project: str, dc: Callable[..., str]) -> None:
        outcome["compose_project"] = project
        raw = Path(tempfile.mkdtemp(prefix="e2e02-"))
        raw.chmod(0o777)
        try:
            log = dc(
                "run",
                "--rm",
                "-T",
                "--pull",
                "never",
                "-v",
                f"{raw.as_posix()}:/e2e02",
                "-e",
                "E2E02_OUT=/e2e02",
                "-e",
                "PLAYWRIGHT_JSON_OUTPUT_NAME=/e2e02/results.json",
                *BROWSER_COMMAND,
                timeout=900,
            )
            outcome["log_tail"] = log.splitlines()[-40:]
            report = json.loads((raw / "results.json").read_text(encoding="utf-8"))
            outcome["playwright_stats"] = report.get("stats", {})
            journey_file = raw / "journey.json"
            if not journey_file.exists():
                raise RuntimeError("The E2E-02 browser journey did not complete; see log_tail")
            journey = json.loads(journey_file.read_text(encoding="utf-8"))
            out.mkdir(parents=True, exist_ok=True)
            (out / "journey.json").write_text(json.dumps(journey, indent=2) + "\n", encoding="utf-8")
            keys = {
                "a": journey["passenger_a"]["id"],
                "b": journey["passenger_b"]["id"],
                "first": journey["first"]["idempotency_key"],
                "retried": journey["retried"]["idempotency_key"],
            }
            state = query(dc, "ticketing-api", TICKETING_STATE, keys)
            purchase_ids = [journey[name]["purchase_id"] for name in ("first", "retried")]
            payments = query(dc, "payment-sim", PAYMENT_STATE, purchase_ids)
            outcome["reconciliation"] = {"ticketing": state, "payment_sim": payments}
            outcome["checks"] = journey_checks(journey) + ticketing_checks(journey, state)
            outcome["checks"] += payment_checks(journey, payments)
        finally:
            shutil.rmtree(raw, ignore_errors=True)

    try:
        demonstrate(stack, on_stack=on_stack)
    except Exception as exc:  # noqa: BLE001 - recorded in summary.json, then the run fails
        outcome["error"] = f"{type(exc).__name__}: {str(exc)[:2000]}"
        print(f"[ERROR] {outcome['error']}", file=sys.stderr)
    write_summary(out, stack, outcome)
    return json.loads((out / "summary.json").read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stack-evidence", type=Path, required=True)
    args = parser.parse_args()
    summary = verify(args.out.resolve(), args.stack_evidence.resolve())
    print(f"E2E-02 {summary['result']}: {sum(c['passed'] for c in summary['checks'])}/{len(summary['checks'])} checks")
    return 0 if summary["result"] == "pass" else 1


def write_summary(out: Path, stack: Path, outcome: dict[str, Any]) -> None:
    """E2-09: source, images, commands and every check, with the simulated-payment statement."""
    evidence = json.loads(stack.read_text(encoding="utf-8")) if stack.exists() else {}
    stats = outcome.get("playwright_stats", {})
    checks = outcome["checks"]
    commands = evidence.get("commands", [])
    browser_exit = next(
        (
            command["exit_code"]
            for command in commands
            if tuple(command["argv"][-len(BROWSER_COMMAND) :]) == BROWSER_COMMAND
        ),
        None,
    )
    browser_image = evidence.get("browser_image_id")
    manifest = evidence.get("source_sha256", {})
    source = {key: evidence.get(key) for key in ("revision", "branch", "working_tree", "docker_server")}
    source["snapshot_digest"] = (
        hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest() if manifest else None
    )
    source["snapshot_files"] = len(manifest)
    source["demonstration_sha256"] = evidence.get("demonstration_sha256", {})
    images = {name: container.get("image_id") for name, container in evidence.get("containers", {}).items()}
    images["browser"] = browser_image
    passed = bool(checks) and all(c["passed"] for c in checks) and "error" not in outcome
    passed = passed and browser_exit == 0 and bool(browser_image) and bool(manifest)
    passed = (
        passed
        and stats.get("expected", 0) > 0
        and not any(stats.get(key) for key in ("unexpected", "flaky", "skipped"))
    )
    summary = {
        "issue": "MET-179",
        "scenario": "E2E-02",
        "requirements": REQUIREMENTS,
        "environment": "MET-83 disposable Docker Compose stack; Playwright browser image; NOT shared dev",
        "payment": PAYMENT_NOTE,
        "result": "pass" if passed else "fail",
        "error": outcome.get("error"),
        "source": source,
        "compose_project": outcome.get("compose_project"),
        "images": images,
        "commands": commands,
        "stack_result": evidence.get("result"),
        "stack_cleanup_exit_code": evidence.get("cleanup_exit_code"),
        "browser_exit_code": browser_exit,
        "playwright_stats": stats,
        "checks": checks,
        "reconciliation": outcome.get("reconciliation"),
        "log_tail": outcome.get("log_tail", []),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if not sys.flags.utf8_mode:
        # Playwright prints non-ASCII marks; on Windows the default console code page cannot decode them.
        raise SystemExit(subprocess.run((sys.executable, "-X", "utf8", *sys.argv), check=False).returncode)
    raise SystemExit(main())
