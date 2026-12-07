"""DATA-01 reset guard: refuse ambiguous/non-owned resource targets before Docker."""

import pytest
from data01 import require_reset_target

pytestmark = pytest.mark.req("NFR-025")


@pytest.mark.parametrize("target", ["metro", "", "data01-ffffffffffff"])
def test_reset_rejects_non_owned_target(target: str) -> None:
    with pytest.raises(ValueError):
        require_reset_target(target, "data01-123456abcdef", confirmed=True)


def test_reset_requires_explicit_confirmation() -> None:
    with pytest.raises(ValueError):
        require_reset_target("data01-123456abcdef", "data01-123456abcdef", confirmed=False)
