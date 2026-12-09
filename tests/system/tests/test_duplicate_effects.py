"""Optional pytest entry point for the same real acceptance scenarios as the CLI."""

from pathlib import Path

import pytest
from duplicate_effects import verify


@pytest.mark.req("NFR-022")
@pytest.mark.req("FR-033")
@pytest.mark.req("FR-045")
@pytest.mark.req("FR-066")
@pytest.mark.system
@pytest.mark.integration
@pytest.mark.failure
def test_post_effect_communication_failures(tmp_path: Path) -> None:
    verify(tmp_path / "met98.json")
