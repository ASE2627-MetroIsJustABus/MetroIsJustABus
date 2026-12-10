"""Optional pytest entry point for the same deployed NFR-020 scenario as the CLI."""

from pathlib import Path

import pytest
from component_isolation import verify


@pytest.mark.req("NFR-020")
@pytest.mark.system
@pytest.mark.integration
@pytest.mark.failure
def test_notification_outage_keeps_consultation_and_purchase(tmp_path: Path) -> None:
    assert verify(tmp_path / "nfr020.json")["result"] == "passed"
