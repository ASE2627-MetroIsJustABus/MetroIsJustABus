import json
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from validator_sim.benchmark import (
    SIMULATOR_ROUND_TRIP_BOUNDARY,
    SimulatorLoadProfile,
    build_simulator_workload,
    measure_single_validation_round_trip,
    run_validator_round_trip_benchmark,
)
from validator_sim.client import ValidatorSimClient


class _BenchmarkTicketingTransport:
    """In-memory transport stub returning accepted, unknown, or exhausted validation outcomes."""

    def __init__(
        self,
        *,
        accepted_ticket_ids: set[str],
        exhausted_ticket_ids: set[str],
        validator_id: str,
        stop_id: str,
    ) -> None:
        self._accepted_ticket_ids = accepted_ticket_ids
        self._exhausted_ticket_ids = exhausted_ticket_ids
        self._validator_id = validator_id
        self._stop_id = stop_id

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Return deterministic validation responses for simulator round-trip benchmark tests."""
        body: dict[str, Any] = json.loads(request.content.decode("utf-8"))
        ticket_id = body["ticketId"]
        if ticket_id in self._accepted_ticket_ids:
            result, reason = "ACCEPTED", None
        elif ticket_id in self._exhausted_ticket_ids:
            result, reason = "REJECTED", "NO_JOURNEYS_LEFT"
        else:
            result, reason = "REJECTED", "UNKNOWN_TICKET"

        return httpx.Response(
            200,
            json={
                "attemptId": str(uuid.uuid4()),
                "result": result,
                "reason": reason,
                "ticketId": ticket_id,
                "validatorId": self._validator_id,
                "stopId": self._stop_id,
                "usedAt": body["usedAt"],
                "decidedAt": datetime.now(UTC).isoformat(),
            },
        )


@pytest.mark.unit
@pytest.mark.req("NFR-041")
def test_build_simulator_workload_produces_80_10_10_mix() -> None:
    """Verify simulator workload generator distributes 80% accepted, 10% unknown, 10% exhausted."""
    profile = SimulatorLoadProfile(total_requests=20)
    workload = build_simulator_workload(
        profile,
        accepted_ticket_ids=[str(uuid.uuid4()) for _ in range(16)],
        exhausted_ticket_ids=[str(uuid.uuid4()) for _ in range(2)],
    )

    assert len(workload) == 20
    assert sum(1 for item in workload if item.expected_result == "ACCEPTED") == 16
    assert sum(1 for item in workload if item.expected_reason == "UNKNOWN_TICKET") == 2
    assert sum(1 for item in workload if item.expected_reason == "NO_JOURNEYS_LEFT") == 2


@pytest.mark.unit
@pytest.mark.req("NFR-041")
def test_measure_single_validation_round_trip_records_latency_and_correctness() -> None:
    """Verify single round-trip helper measures latency and validates response fields."""
    ticket_id = str(uuid.uuid4())
    validator_id = str(uuid.uuid4())
    stop_id = str(uuid.uuid4())
    transport = _BenchmarkTicketingTransport(
        accepted_ticket_ids={ticket_id},
        exhausted_ticket_ids=set(),
        validator_id=validator_id,
        stop_id=stop_id,
    )
    client = ValidatorSimClient(
        "http://ticketing.test",
        token="sim-token",
        transport=httpx.MockTransport(transport.handler),
    )
    workload = build_simulator_workload(
        SimulatorLoadProfile(total_requests=10),
        accepted_ticket_ids=[ticket_id] * 8,
        exhausted_ticket_ids=[str(uuid.uuid4())],
    )

    sample = measure_single_validation_round_trip(client, item=workload[0], validator_id=validator_id)

    assert sample.latency_ms > 0.0
    assert sample.error is None
    assert sample.actual_result == "ACCEPTED"


@pytest.mark.unit
@pytest.mark.req("NFR-041")
def test_run_validator_round_trip_benchmark_reports_p95_and_correctness() -> None:
    """NFR-041: Measure simulator-to-service round-trip p95 and validation correctness."""
    accepted_ids = [str(uuid.uuid4()) for _ in range(16)]
    exhausted_ids = [str(uuid.uuid4()) for _ in range(2)]
    validator_id = str(uuid.uuid4())
    stop_id = str(uuid.uuid4())
    transport = _BenchmarkTicketingTransport(
        accepted_ticket_ids=set(accepted_ids),
        exhausted_ticket_ids=set(exhausted_ids),
        validator_id=validator_id,
        stop_id=stop_id,
    )
    client = ValidatorSimClient(
        "http://ticketing.test",
        token="sim-token",
        transport=httpx.MockTransport(transport.handler),
    )

    report = run_validator_round_trip_benchmark(
        client,
        profile=SimulatorLoadProfile(total_requests=20, target_p95_seconds=1.0),
        validator_id=validator_id,
        accepted_ticket_ids=accepted_ids,
        exhausted_ticket_ids=exhausted_ids,
    )

    assert report.measurement_boundary == SIMULATOR_ROUND_TRIP_BOUNDARY
    assert report.total_requests == 20
    assert report.accepted_count == 16
    assert report.rejected_unknown_ticket_count == 2
    assert report.rejected_no_journeys_left_count == 2
    assert report.error_count == 0
    assert report.correctness_passed is True
    assert report.p95_ms > 0.0
    assert report.p95_ms < 1000.0
    assert report.target_p95_seconds == 1.0
    assert report.target_status == "confirmed"
    assert report.meets_p95_target is True
