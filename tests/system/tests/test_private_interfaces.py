"""Optional pytest entry point for the same real NFR-004 deployment verifier."""

from pathlib import Path

import pytest
from run_private_interfaces import verify


@pytest.mark.req("NFR-004")
@pytest.mark.system
@pytest.mark.integration
def test_real_private_database_boundaries(tmp_path: Path) -> None:
    verify(tmp_path / "nfr004.json")
