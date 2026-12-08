from collections.abc import Iterator

import pytest
import structlog


@pytest.fixture(autouse=True)
def _reset_structlog() -> Iterator[None]:
    """Undo `cli.main`'s global `structlog.configure`, which binds the stream pytest captured for that test.

    Without this, a test that logs after a CLI test writes to a closed file (order-dependent failure, MET-129).
    """
    yield
    structlog.reset_defaults()
