import io
import json
import uuid

import pytest
from django.core.management import call_command

from tickets.benchmarks import (
    API_RESPONSE_TIME_BOUNDARY,
    ValidationLoadProfile,
    ValidationOutcomeKind,
    build_validation_workload,
    compute_percentile_ms,
    run_validation_latency_benchmark,
    summarize_latencies,
    verify_validation_outcome,
)


@pytest.mark.unit
@pytest.mark.req("NFR-041")
def test_build_validation_workload_respects_80_10_10_mix() -> None:
    """Verify workload builder produces the exact 80/10/10 validation outcome mix."""
    profile = ValidationLoadProfile(total_requests=20)
    accepted_ids = [uuid.uuid4() for _ in range(16)]
    exhausted_ids = [uuid.uuid4() for _ in range(2)]

    workload = build_validation_workload(
        profile,
        accepted_ticket_ids=accepted_ids,
        exhausted_ticket_ids=exhausted_ids,
    )

    assert len(workload) == 20
    counts = {kind: sum(1 for item in workload if item.expected_outcome == kind) for kind in ValidationOutcomeKind}
    assert counts[ValidationOutcomeKind.ACCEPTED] == 16
    assert counts[ValidationOutcomeKind.UNKNOWN_TICKET] == 2
    assert counts[ValidationOutcomeKind.NO_JOURNEYS_LEFT] == 2


@pytest.mark.unit
@pytest.mark.req("NFR-041")
def test_compute_percentile_ms_and_summarize_latencies() -> None:
    """Verify percentile and summary latency calculations on sorted and unsorted samples."""
    samples = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]

    assert compute_percentile_ms(samples, 50.0) == pytest.approx(55.0)
    assert compute_percentile_ms(samples, 95.0) == pytest.approx(95.5)

    summary = summarize_latencies(list(reversed(samples)))
    assert summary.mean_ms == pytest.approx(55.0)
    assert summary.median_ms == pytest.approx(55.0)
    assert summary.p95_ms == pytest.approx(95.5)
    assert summary.p99_ms == pytest.approx(99.1)
    assert summary.max_ms == pytest.approx(100.0)


@pytest.mark.unit
@pytest.mark.req("NFR-041")
def test_verify_validation_outcome_detects_mismatches() -> None:
    """Verify correctness checker accepts matching outcomes and flags mismatches."""
    ticket_id = uuid.uuid4()
    validator_id = uuid.uuid4()
    stop_id = uuid.uuid4()
    profile = ValidationLoadProfile(total_requests=10)
    workload = build_validation_workload(
        profile,
        accepted_ticket_ids=[ticket_id] * 8,
        exhausted_ticket_ids=[uuid.uuid4()],
    )
    accepted_item = workload[0]

    ok_payload = {
        "result": "ACCEPTED",
        "reason": None,
        "ticketId": str(accepted_item.ticket_id),
        "validatorId": str(validator_id),
        "stopId": str(stop_id),
    }
    assert (
        verify_validation_outcome(
            accepted_item,
            status_code=200,
            payload=ok_payload,
            expected_validator_id=validator_id,
            expected_stop_id=stop_id,
        )
        is None
    )

    bad_payload = {**ok_payload, "result": "REJECTED", "reason": "EXPIRED"}
    error = verify_validation_outcome(
        accepted_item,
        status_code=200,
        payload=bad_payload,
        expected_validator_id=validator_id,
        expected_stop_id=stop_id,
    )
    assert error is not None
    assert "ACCEPTED" in error


@pytest.mark.django_db
@pytest.mark.req("NFR-041")
def test_validation_latency_benchmark_reports_p95_and_correctness() -> None:
    """NFR-041: Measure API response latency p95 and verify validation correctness under load."""
    profile = ValidationLoadProfile(total_requests=20, target_p95_seconds=1.0)
    result = run_validation_latency_benchmark(profile)

    assert result.total_requests == 20
    assert result.accepted_count == 16
    assert result.rejected_unknown_ticket_count == 2
    assert result.rejected_no_journeys_left_count == 2
    assert result.unexpected_error_count == 0
    assert result.correctness_passed is True
    assert result.correctness_failures == []
    assert result.measurement_boundary == API_RESPONSE_TIME_BOUNDARY
    assert result.p95_ms > 0.0
    assert result.p95_ms < 1000.0
    assert result.meets_p95_target is True


@pytest.mark.django_db
@pytest.mark.req("NFR-041")
def test_measure_validation_latency_management_command_outputs_json() -> None:
    """Verify the measure_validation_latency management command outputs p95 and correctness JSON."""
    out = io.StringIO()
    call_command("measure_validation_latency", "--requests", "10", "--target", "1.0", "--json", stdout=out)

    payload = json.loads(out.getvalue())
    assert payload["totalRequests"] == 10
    assert payload["measurementBoundary"] == API_RESPONSE_TIME_BOUNDARY
    assert payload["correctnessPassed"] is True
    assert payload["targetP95Seconds"] == 1.0
    assert payload["targetStatus"] == "provisional"
    assert payload["p95Ms"] < 1000.0
