"""Modular simulator-to-service round-trip latency benchmark for NFR-041."""

from __future__ import annotations

import math
import random
import statistics
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from validator_sim.client import ApiRequestError, ValidatorSimClient

SIMULATOR_ROUND_TRIP_BOUNDARY = "simulator_to_service_round_trip"
DEFAULT_TARGET_P95_SECONDS = 1.0
PROVISIONAL_TARGET_STATUS = "provisional"


@dataclass(frozen=True)
class SimulatorLoadProfile:
    """Configuration for a simulator-to-service validation round-trip benchmark."""

    total_requests: int = 100
    accepted_ratio: float = 0.8
    unknown_ticket_ratio: float = 0.1
    no_journeys_left_ratio: float = 0.1
    target_p95_seconds: float = DEFAULT_TARGET_P95_SECONDS
    seed: int = 163


@dataclass(frozen=True)
class SimulatorWorkloadItem:
    """Single validation request specification with its expected API result and reason."""

    index: int
    ticket_id: str
    expected_result: str
    expected_reason: str | None


@dataclass(frozen=True)
class SimulatorRoundTripSample:
    """Measured round-trip duration and correctness outcome for one simulator call."""

    expected_result: str
    expected_reason: str | None
    actual_result: str | None
    actual_reason: str | None
    latency_ms: float
    error: str | None


@dataclass(frozen=True)
class SimulatorLatencySummary:
    """Aggregated round-trip latency percentiles in milliseconds."""

    mean_ms: float
    median_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float


@dataclass(frozen=True)
class SimulatorBenchmarkReport:
    """Complete simulator-to-service round-trip latency and correctness report (NFR-041)."""

    total_requests: int
    accepted_count: int
    rejected_unknown_ticket_count: int
    rejected_no_journeys_left_count: int
    error_count: int
    correctness_passed: bool
    failures: list[str]
    elapsed_total_seconds: float
    throughput_rps: float
    mean_ms: float
    median_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    measurement_boundary: str = SIMULATOR_ROUND_TRIP_BOUNDARY
    target_p95_seconds: float = DEFAULT_TARGET_P95_SECONDS
    target_status: str = PROVISIONAL_TARGET_STATUS
    meets_p95_target: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Serialize the simulator round-trip report to a JSON-friendly dictionary."""
        return {
            "measurementBoundary": self.measurement_boundary,
            "totalRequests": self.total_requests,
            "acceptedCount": self.accepted_count,
            "rejectedUnknownTicketCount": self.rejected_unknown_ticket_count,
            "rejectedNoJourneysLeftCount": self.rejected_no_journeys_left_count,
            "errorCount": self.error_count,
            "correctnessPassed": self.correctness_passed,
            "failures": self.failures,
            "elapsedTotalSeconds": round(self.elapsed_total_seconds, 6),
            "throughputRps": round(self.throughput_rps, 2),
            "meanMs": round(self.mean_ms, 3),
            "medianMs": round(self.median_ms, 3),
            "p95Ms": round(self.p95_ms, 3),
            "p99Ms": round(self.p99_ms, 3),
            "maxMs": round(self.max_ms, 3),
            "targetP95Seconds": self.target_p95_seconds,
            "targetStatus": self.target_status,
            "meetsP95Target": self.meets_p95_target,
        }


def compute_simulator_outcome_counts(profile: SimulatorLoadProfile) -> tuple[int, int, int]:
    """Compute exact request counts for accepted, unknown-ticket, and exhausted-ticket calls."""
    if profile.total_requests <= 0:
        raise ValueError("total_requests must be positive.")
    unknown_count = round(profile.total_requests * profile.unknown_ticket_ratio)
    exhausted_count = round(profile.total_requests * profile.no_journeys_left_ratio)
    accepted_count = profile.total_requests - unknown_count - exhausted_count
    if accepted_count < 0:
        raise ValueError("Outcome ratios exceed 1.0.")
    return accepted_count, unknown_count, exhausted_count


def build_simulator_workload(
    profile: SimulatorLoadProfile,
    *,
    accepted_ticket_ids: Sequence[str],
    exhausted_ticket_ids: Sequence[str],
) -> list[SimulatorWorkloadItem]:
    """Construct a deterministic, shuffled workload matching the 80/10/10 validation mix."""
    accepted_count, unknown_count, exhausted_count = compute_simulator_outcome_counts(profile)
    if len(accepted_ticket_ids) < accepted_count:
        raise ValueError("Not enough accepted_ticket_ids for workload.")
    if len(exhausted_ticket_ids) < exhausted_count:
        raise ValueError("Not enough exhausted_ticket_ids for workload.")

    rng = random.Random(profile.seed)  # noqa: S311  # deterministic non-cryptographic workload shuffle
    raw_items: list[tuple[str, str, str | None]] = []
    for i in range(accepted_count):
        raw_items.append((accepted_ticket_ids[i], "ACCEPTED", None))
    for _ in range(unknown_count):
        raw_items.append((str(uuid.UUID(int=rng.getrandbits(128))), "REJECTED", "UNKNOWN_TICKET"))
    for i in range(exhausted_count):
        raw_items.append((exhausted_ticket_ids[i], "REJECTED", "NO_JOURNEYS_LEFT"))

    rng.shuffle(raw_items)
    return [
        SimulatorWorkloadItem(
            index=idx,
            ticket_id=ticket_id,
            expected_result=expected_result,
            expected_reason=expected_reason,
        )
        for idx, (ticket_id, expected_result, expected_reason) in enumerate(raw_items)
    ]


def compute_percentile_ms(latencies_ms: Sequence[float], percentile: float) -> float:
    """Compute a linearly interpolated percentile from a non-empty list of millisecond durations."""
    if not latencies_ms:
        raise ValueError("latencies_ms must not be empty.")
    if not 0.0 <= percentile <= 100.0:
        raise ValueError("percentile must be between 0 and 100.")
    ordered = sorted(latencies_ms)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (percentile / 100.0) * (len(ordered) - 1)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return float(ordered[lower])
    fraction = rank - lower
    return float(ordered[lower] + fraction * (ordered[upper] - ordered[lower]))


def summarize_simulator_latencies(latencies_ms: Sequence[float]) -> SimulatorLatencySummary:
    """Aggregate mean, median, p95, p99, and max round-trip latencies in milliseconds."""
    if not latencies_ms:
        raise ValueError("latencies_ms must not be empty.")
    return SimulatorLatencySummary(
        mean_ms=float(statistics.mean(latencies_ms)),
        median_ms=compute_percentile_ms(latencies_ms, 50.0),
        p95_ms=compute_percentile_ms(latencies_ms, 95.0),
        p99_ms=compute_percentile_ms(latencies_ms, 99.0),
        max_ms=float(max(latencies_ms)),
    )


def verify_simulator_response(item: SimulatorWorkloadItem, payload: Mapping[str, Any]) -> str | None:
    """Check that a simulator validation response matches the expected result, reason, and ticket ID."""
    if payload.get("result") != item.expected_result:
        return f"Request {item.index} expected result {item.expected_result}, got {payload.get('result')!r}."
    if payload.get("reason") != item.expected_reason:
        return f"Request {item.index} expected reason {item.expected_reason!r}, got {payload.get('reason')!r}."
    if payload.get("ticketId") != item.ticket_id:
        return f"Request {item.index} ticketId mismatch."
    return None


def measure_single_validation_round_trip(
    client: ValidatorSimClient,
    *,
    item: SimulatorWorkloadItem,
    validator_id: str,
    used_at: datetime | None = None,
) -> SimulatorRoundTripSample:
    """Execute one ValidatorSimClient.validate_ticket call and record its round-trip time and correctness."""
    timestamp = used_at or datetime.now(UTC)
    started = time.perf_counter()
    try:
        payload = client.validate_ticket(
            ticket_id=item.ticket_id,
            validator_id=validator_id,
            used_at=timestamp,
        )
    except ApiRequestError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return SimulatorRoundTripSample(
            expected_result=item.expected_result,
            expected_reason=item.expected_reason,
            actual_result=None,
            actual_reason=None,
            latency_ms=elapsed_ms,
            error=f"Request {item.index} failed with {exc.status_code} ({exc.code}): {exc}",
        )

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    error = verify_simulator_response(item, payload)
    return SimulatorRoundTripSample(
        expected_result=item.expected_result,
        expected_reason=item.expected_reason,
        actual_result=payload.get("result"),
        actual_reason=payload.get("reason"),
        latency_ms=elapsed_ms,
        error=error,
    )


def run_validator_round_trip_benchmark(
    client: ValidatorSimClient,
    *,
    profile: SimulatorLoadProfile,
    validator_id: str,
    accepted_ticket_ids: Sequence[str],
    exhausted_ticket_ids: Sequence[str],
) -> SimulatorBenchmarkReport:
    """Run the complete simulator-to-service round-trip benchmark and return p95 + correctness metrics."""
    workload = build_simulator_workload(
        profile,
        accepted_ticket_ids=accepted_ticket_ids,
        exhausted_ticket_ids=exhausted_ticket_ids,
    )
    used_at = datetime.now(UTC)

    samples: list[SimulatorRoundTripSample] = []
    started = time.perf_counter()
    for item in workload:
        samples.append(
            measure_single_validation_round_trip(
                client,
                item=item,
                validator_id=validator_id,
                used_at=used_at,
            )
        )
    elapsed_total_seconds = time.perf_counter() - started

    latencies_ms = [sample.latency_ms for sample in samples]
    summary = summarize_simulator_latencies(latencies_ms)
    failures = [sample.error for sample in samples if sample.error is not None]

    accepted_count = sum(1 for s in samples if s.error is None and s.expected_result == "ACCEPTED")
    unknown_count = sum(1 for s in samples if s.error is None and s.expected_reason == "UNKNOWN_TICKET")
    exhausted_count = sum(1 for s in samples if s.error is None and s.expected_reason == "NO_JOURNEYS_LEFT")
    error_count = sum(1 for s in samples if s.error is not None)

    return SimulatorBenchmarkReport(
        total_requests=len(workload),
        accepted_count=accepted_count,
        rejected_unknown_ticket_count=unknown_count,
        rejected_no_journeys_left_count=exhausted_count,
        error_count=error_count,
        correctness_passed=len(failures) == 0,
        failures=failures,
        elapsed_total_seconds=elapsed_total_seconds,
        throughput_rps=len(workload) / elapsed_total_seconds if elapsed_total_seconds > 0 else 0.0,
        mean_ms=summary.mean_ms,
        median_ms=summary.median_ms,
        p95_ms=summary.p95_ms,
        p99_ms=summary.p99_ms,
        max_ms=summary.max_ms,
        measurement_boundary=SIMULATOR_ROUND_TRIP_BOUNDARY,
        target_p95_seconds=profile.target_p95_seconds,
        target_status=PROVISIONAL_TARGET_STATUS,
        meets_p95_target=summary.p95_ms < (profile.target_p95_seconds * 1000.0),
    )
