"""DATA-01 reset guard: refuse ambiguous/non-owned resource targets before Docker."""

import inspect

import pytest
from data01 import require_reset_target
from run_distributed_architecture import demonstrate

pytestmark = pytest.mark.req("NFR-025")


@pytest.mark.parametrize("target", ["metro", "", "data01-ffffffffffff"])
def test_reset_rejects_non_owned_target(target: str) -> None:
    with pytest.raises(ValueError):
        require_reset_target(target, "data01-123456abcdef", confirmed=True)


def test_reset_requires_explicit_confirmation() -> None:
    with pytest.raises(ValueError):
        require_reset_target("data01-123456abcdef", "data01-123456abcdef", confirmed=False)


@pytest.mark.req("NFR-081")
def test_demonstrate_keeps_fixture_hook_and_main_runner_options() -> None:
    params = inspect.signature(demonstrate).parameters
    for name in (
        "after",
        "verify_contracts",
        "contract_candidate",
        "verify_service_auth",
        "fixture_hook",
        "verify_independence",
    ):
        assert name in params
