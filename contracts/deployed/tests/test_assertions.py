"""Assertion and negative-control guards; deployed interaction evidence is separate."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("contract_probe", ROOT / "probe.py")
assert spec is not None and spec.loader is not None
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
pytestmark = pytest.mark.req("NFR-083")


def test_missing_payment_response_field_is_specific_failure() -> None:
    with pytest.raises(AssertionError, match="PAYMENT_RESPONSE_CONTRACT.*paymentId"):
        probe.validate_payment_response(200, {"status": "APPROVED"})


def test_supported_decline_and_approval_preserve_consumer_expectations() -> None:
    probe.validate_payment_response(200, {"paymentId": "12345678-1234-4678-9234-567812345678", "status": "APPROVED"})
    probe.validate_payment_response(
        200, {"paymentId": "12345678-1234-4678-9234-567812345678", "status": "DECLINED", "reason": "DECLINED"}
    )


def test_missing_event_passenger_is_specific_failure() -> None:
    example = json.loads((ROOT.parents[1] / "contracts/examples/ticket-purchased.v1.json").read_text())
    del example["payload"]["passengerId"]
    with pytest.raises(AssertionError, match="EVENT_CONTRACT.*passengerId"):
        probe.validate_event(example)


def test_infrastructure_failure_cannot_satisfy_negative_control() -> None:
    from contracts.deployed.gate import require_negative

    with pytest.raises(RuntimeError, match="expected contract failure"):
        require_negative({"exit_code": 1, "assertion": "Connection refused"}, "PAYMENT_RESPONSE_CONTRACT")
    with pytest.raises(RuntimeError, match="expected contract failure"):
        require_negative({"exit_code": 0, "assertion": "PAYMENT_RESPONSE_CONTRACT"}, "PAYMENT_RESPONSE_CONTRACT")
