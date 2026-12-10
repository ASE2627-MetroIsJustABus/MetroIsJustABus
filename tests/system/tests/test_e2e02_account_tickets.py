"""Optional pytest entry point for the E2E-02 (MET-179) full-stack scenario; same checks as the CLI runner."""

from pathlib import Path

import pytest
from run_e2e02_account_tickets import verify


@pytest.mark.req("FR-033")
@pytest.mark.req("FR-034")
@pytest.mark.req("FR-036")
@pytest.mark.req("FR-037")
@pytest.mark.req("FR-081")
@pytest.mark.req("FR-102")
@pytest.mark.req("NFR-013")
@pytest.mark.system
@pytest.mark.integration
def test_e2e02_registration_purchase_and_account_tickets(tmp_path: Path) -> None:
    summary = verify(tmp_path / "e2e02", tmp_path / "e2e02-stack.json")
    failed = [check["name"] for check in summary["checks"] if not check["passed"]]
    assert summary["result"] == "pass", summary.get("error") or failed
