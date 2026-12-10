"""Optional pytest entry point for the E2E-02 (MET-179) full-stack scenario; same checks as the CLI runner."""

import hashlib
import json
from pathlib import Path

import pytest
from run_e2e02_account_tickets import ticketing_checks, verify, write_summary


@pytest.mark.req("FR-034")
@pytest.mark.req("FR-081")
@pytest.mark.parametrize(
    ("field", "incorrect"),
    [
        ("typeName", "Wrong type"),
        ("terms", []),
        ("price", "1.51 EUR"),
        ("price", "1.50 USD"),
        ("status", "Status: Expired"),
    ],
)
def test_reconciliation_checks_visible_ticket_fields(field: str, incorrect: str | list[str]) -> None:
    db_ticket = {
        "id": "ticket-a",
        "passenger_id": "passenger-a",
        "terms": {"journeys": 1},
        "price_cents": 150,
        "currency": "EUR",
        "status": "ISSUED",
        "type_name": "Demo single",
    }
    state = {"purchases": {}, "tickets_a": ["ticket-a", "ticket-b"], "tickets_b": 0}
    journey = {
        "passenger_a": {"id": "passenger-a"},
        "api_tickets_a": [],
        "rendered_tickets_a": [],
        "passenger_b_foreign_detail_status": 404,
    }
    for purchase, ticket_id in zip(("first", "retried"), state["tickets_a"], strict=True):
        state["purchases"][purchase] = {
            "purchase_ids": [purchase],
            "statuses": ["COMPLETED"],
            "tickets": [dict(db_ticket, id=ticket_id)],
            "issued_state_changes": 1,
            "outbox_events": 1,
        }
        journey[purchase] = {"purchase_id": purchase, "ticket_id": ticket_id}
        journey["api_tickets_a"].append(
            {
                "id": ticket_id,
                "terms": db_ticket["terms"],
                "priceCents": db_ticket["price_cents"],
                "currency": db_ticket["currency"],
                "status": db_ticket["status"],
                "ticketType": {"name": db_ticket["type_name"]},
            }
        )
        journey["rendered_tickets_a"].append(
            {
                "ticketId": ticket_id,
                "typeName": "Demo single",
                "terms": ["journeys: 1"],
                "price": "1.50 EUR",
                "status": "Status: Issued",
            }
        )

    assert all(check["passed"] for check in ticketing_checks(journey, state))
    journey["rendered_tickets_a"][0][field] = incorrect
    failed = [check for check in ticketing_checks(journey, state) if not check["passed"]]
    assert [check["id"] for check in failed] == ["E2-05"]


@pytest.mark.req("FR-034")
@pytest.mark.parametrize(("exit_code", "result"), [(0, "pass"), (1, "fail"), (None, "fail")])
def test_summary_requires_browser_exit_and_records_tested_source(
    tmp_path: Path, exit_code: int | None, result: str
) -> None:
    stack = tmp_path / "stack.json"
    manifest = {"apps/web/src/main.tsx": "b" * 64, "apps/web/tests/e2e02-account-tickets.spec.ts": "a" * 64}
    evidence = {
        "revision": "head",
        "source_sha256": manifest,
        "browser_image_id": "sha256:" + "1" * 64,
        "result": "passed",
        "cleanup_exit_code": 0,
        "commands": [],
    }
    if exit_code is not None:
        evidence["commands"].append(
            {
                "argv": [
                    "docker",
                    "compose",
                    "run",
                    "browser",
                    "npm",
                    "run",
                    "test:e2e02",
                    "--",
                    "--reporter=list,json",
                ],
                "exit_code": exit_code,
            }
        )
    stack.write_text(json.dumps(evidence), encoding="utf-8")
    outcome = {"checks": [{"passed": True}], "playwright_stats": {"expected": 2, "unexpected": 0, "flaky": 0}}

    out = tmp_path / "out"
    write_summary(out, stack, outcome)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["result"] == result
    assert summary["browser_exit_code"] == exit_code
    assert summary["images"]["browser"] == evidence["browser_image_id"]
    assert (
        summary["source"]["snapshot_digest"]
        == hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    )


@pytest.mark.req("FR-031")
@pytest.mark.req("FR-033")
@pytest.mark.req("FR-034")
@pytest.mark.req("FR-036")
@pytest.mark.req("FR-037")
@pytest.mark.req("FR-081")
@pytest.mark.req("FR-102")
@pytest.mark.req("NFR-013")
@pytest.mark.req("NFR-033")
@pytest.mark.system
@pytest.mark.integration
def test_e2e02_registration_purchase_and_account_tickets(tmp_path: Path) -> None:
    summary = verify(tmp_path / "e2e02", tmp_path / "e2e02-stack.json")
    failed = [check["name"] for check in summary["checks"] if not check["passed"]]
    assert summary["result"] == "pass", summary.get("error") or failed
