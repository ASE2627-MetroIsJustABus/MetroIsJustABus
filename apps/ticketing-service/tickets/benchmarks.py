"""Modular validation latency benchmark for NFR-041 (ticketing-service API response time)."""

from __future__ import annotations

import math
import random
import statistics
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from django.conf import settings
from rest_framework.test import APIClient

from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket, ValidationAttempt, Validator

VALIDATIONS_URL = "/api/ticketing/v1/validations"
API_RESPONSE_TIME_BOUNDARY = "api_response_time"
DEFAULT_TARGET_P95_SECONDS = 1.0
CONFIRMED_TARGET_STATUS = "confirmed"


class ValidationOutcomeKind(StrEnum):
    """Expected validation outcome categories matching the A-10 validation mix."""

    ACCEPTED = "ACCEPTED"
    UNKNOWN_TICKET = "UNKNOWN_TICKET"
    NO_JOURNEYS_LEFT = "NO_JOURNEYS_LEFT"


@dataclass(frozen=True)
class ValidationLoadProfile:
    """Configuration for a reproducible validation latency benchmark run (NFR-041, A-10)."""

    total_requests: int = 100
    accepted_ratio: float = 0.8
    unknown_ticket_ratio: float = 0.1
    no_journeys_left_ratio: float = 0.1
    target_p95_seconds: float = DEFAULT_TARGET_P95_SECONDS
    seed: int = 163


@dataclass(frozen=True)
class ValidationWorkloadItem:
    """Single validation request specification with its expected business outcome."""

    index: int
    ticket_id: uuid.UUID
    expected_outcome: ValidationOutcomeKind


@dataclass(frozen=True)
class LatencySummary:
    """Aggregated percentile and summary latency metrics in milliseconds."""

    mean_ms: float
    median_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float


@dataclass(frozen=True)
class ValidationSample:
    """Observed timing and correctness outcome for a single validation request."""

    expected_outcome: ValidationOutcomeKind
    latency_ms: float
    status_code: int
    error: str | None


@dataclass(frozen=True)
class ValidationBenchmarkFixtures:
    """Database fixtures provisioned for a validation latency benchmark run."""

    validator: Validator
    ticket_type: TicketType
    accepted_tickets: list[Ticket]
    exhausted_tickets: list[Ticket]


@dataclass(frozen=True)
class ValidationBenchmarkResult:
    """Complete result report for a validation latency and correctness benchmark (NFR-041)."""

    total_requests: int
    accepted_count: int
    rejected_unknown_ticket_count: int
    rejected_no_journeys_left_count: int
    unexpected_error_count: int
    correctness_passed: bool
    correctness_failures: list[str]
    elapsed_total_seconds: float
    throughput_rps: float
    mean_ms: float
    median_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    measurement_boundary: str = API_RESPONSE_TIME_BOUNDARY
    target_p95_seconds: float = DEFAULT_TARGET_P95_SECONDS
    target_status: str = CONFIRMED_TARGET_STATUS
    meets_p95_target: bool = True
    latencies_ms: list[float] = field(default_factory=list)

    def summary(self) -> str:
        """Format a human-readable summary of p95 latency and correctness results."""
        return (
            f"Validation Latency Benchmark (NFR-041):\n"
            f"  Measurement Boundary: {self.measurement_boundary}\n"
            f"  Total Requests: {self.total_requests} "
            f"(ACCEPTED={self.accepted_count}, UNKNOWN_TICKET={self.rejected_unknown_ticket_count}, "
            f"NO_JOURNEYS_LEFT={self.rejected_no_journeys_left_count}, ERRORS={self.unexpected_error_count})\n"
            f"  Correctness Under Load: {'PASSED' if self.correctness_passed else 'FAILED'}\n"
            f"  Total Time: {self.elapsed_total_seconds:.3f} s\n"
            f"  Throughput: {self.throughput_rps:.1f} req/s\n"
            f"  Mean Latency: {self.mean_ms:.2f} ms\n"
            f"  Median Latency (p50): {self.median_ms:.2f} ms\n"
            f"  95th Percentile (p95): {self.p95_ms:.2f} ms\n"
            f"  99th Percentile (p99): {self.p99_ms:.2f} ms\n"
            f"  Max Latency: {self.max_ms:.2f} ms\n"
            f"  Target p95 (< {self.target_p95_seconds:.2f}s, {self.target_status}): "
            f"{'PASSED' if self.meets_p95_target else 'FAILED'}"
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the benchmark result to a JSON-friendly dictionary."""
        return {
            "measurementBoundary": self.measurement_boundary,
            "totalRequests": self.total_requests,
            "acceptedCount": self.accepted_count,
            "rejectedUnknownTicketCount": self.rejected_unknown_ticket_count,
            "rejectedNoJourneysLeftCount": self.rejected_no_journeys_left_count,
            "unexpectedErrorCount": self.unexpected_error_count,
            "correctnessPassed": self.correctness_passed,
            "correctnessFailures": self.correctness_failures,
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


def compute_outcome_counts(profile: ValidationLoadProfile) -> tuple[int, int, int]:
    """Compute exact integer request counts for accepted, unknown, and exhausted outcomes."""
    if profile.total_requests <= 0:
        raise ValueError("total_requests must be positive.")
    unknown_count = round(profile.total_requests * profile.unknown_ticket_ratio)
    exhausted_count = round(profile.total_requests * profile.no_journeys_left_ratio)
    accepted_count = profile.total_requests - unknown_count - exhausted_count
    if accepted_count < 0:
        raise ValueError("Outcome ratios exceed 1.0.")
    return accepted_count, unknown_count, exhausted_count


def build_validation_workload(
    profile: ValidationLoadProfile,
    *,
    accepted_ticket_ids: Sequence[uuid.UUID],
    exhausted_ticket_ids: Sequence[uuid.UUID],
) -> list[ValidationWorkloadItem]:
    """Build a deterministic, shuffled workload matching the configured outcome mix."""
    accepted_count, unknown_count, exhausted_count = compute_outcome_counts(profile)
    if len(accepted_ticket_ids) < accepted_count:
        raise ValueError("Not enough accepted ticket IDs for the requested workload.")
    if len(exhausted_ticket_ids) < exhausted_count:
        raise ValueError("Not enough exhausted ticket IDs for the requested workload.")

    rng = random.Random(profile.seed)  # noqa: S311  # deterministic non-cryptographic workload shuffle
    raw_items: list[tuple[uuid.UUID, ValidationOutcomeKind]] = []
    for i in range(accepted_count):
        raw_items.append((accepted_ticket_ids[i], ValidationOutcomeKind.ACCEPTED))
    for _ in range(unknown_count):
        raw_items.append((uuid.UUID(int=rng.getrandbits(128)), ValidationOutcomeKind.UNKNOWN_TICKET))
    for i in range(exhausted_count):
        raw_items.append((exhausted_ticket_ids[i], ValidationOutcomeKind.NO_JOURNEYS_LEFT))

    rng.shuffle(raw_items)
    return [
        ValidationWorkloadItem(index=idx, ticket_id=ticket_id, expected_outcome=outcome)
        for idx, (ticket_id, outcome) in enumerate(raw_items)
    ]


def compute_percentile_ms(latencies_ms: Sequence[float], percentile: float) -> float:
    """Compute a linearly interpolated percentile from a non-empty sequence of latencies."""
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


def summarize_latencies(latencies_ms: Sequence[float]) -> LatencySummary:
    """Compute mean, median, p95, p99, and max latency metrics in milliseconds."""
    if not latencies_ms:
        raise ValueError("latencies_ms must not be empty.")
    return LatencySummary(
        mean_ms=float(statistics.mean(latencies_ms)),
        median_ms=compute_percentile_ms(latencies_ms, 50.0),
        p95_ms=compute_percentile_ms(latencies_ms, 95.0),
        p99_ms=compute_percentile_ms(latencies_ms, 99.0),
        max_ms=float(max(latencies_ms)),
    )


def _create_benchmark_ticket(
    *,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
    status: str,
    remaining_journeys: int,
    now: datetime,
) -> Ticket:
    """Create a single Purchase and Ticket pair for benchmark fixture setup."""
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint=f"bench-{uuid.uuid4()}",
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        payment_method_token="tok_bench",
        status=Purchase.Status.COMPLETED,
        payment_id=f"pay_bench_{uuid.uuid4()}",
        next_attempt_at=now,
        completed_at=now,
        response_status=201,
        response_body={},
        correlation_id="bench-setup",
    )
    return Ticket.objects.create(
        purchase=purchase,
        passenger_id=passenger_id,
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        status=status,
        issued_at=now,
        remaining_journeys=remaining_journeys,
    )


def setup_validation_benchmark_fixtures(profile: ValidationLoadProfile) -> ValidationBenchmarkFixtures:
    """Provision an active validator and issued/exhausted tickets for the benchmark workload."""
    accepted_count, _unknown_count, exhausted_count = compute_outcome_counts(profile)
    now = datetime.now(UTC)
    validator = Validator.objects.create(
        stop_id=uuid.uuid4(),
        status=Validator.Status.ACTIVE,
        code=f"bench-val-{uuid.uuid4().hex[:8]}",
    )
    ticket_type = TicketType.objects.create(
        code=f"BENCH_TEN_{uuid.uuid4().hex[:8]}",
        name="Benchmark 10-Journey Ticket",
        description="Benchmark ticket type for NFR-041 validation latency measurement.",
        price_cents=1200,
        currency="EUR",
        terms={"journeys": 10},
    )
    passenger_id = uuid.uuid4()
    accepted_tickets = [
        _create_benchmark_ticket(
            passenger_id=passenger_id,
            ticket_type=ticket_type,
            status=Ticket.Status.ISSUED,
            remaining_journeys=10,
            now=now,
        )
        for _ in range(accepted_count)
    ]
    exhausted_tickets = [
        _create_benchmark_ticket(
            passenger_id=passenger_id,
            ticket_type=ticket_type,
            status=Ticket.Status.USED_UP,
            remaining_journeys=0,
            now=now,
        )
        for _ in range(exhausted_count)
    ]
    return ValidationBenchmarkFixtures(
        validator=validator,
        ticket_type=ticket_type,
        accepted_tickets=accepted_tickets,
        exhausted_tickets=exhausted_tickets,
    )


def build_authenticated_validator_client() -> APIClient:
    """Create an APIClient configured with the service's validator bearer token."""
    token = getattr(settings, "VALIDATOR_TOKEN", "") or "bench-validator-device-token"
    settings.VALIDATOR_TOKEN = token
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


def verify_validation_outcome(
    item: ValidationWorkloadItem,
    *,
    status_code: int,
    payload: Mapping[str, Any],
    expected_validator_id: uuid.UUID,
    expected_stop_id: uuid.UUID,
) -> str | None:
    """Verify a single validation HTTP response matches the expected outcome and fields."""
    if status_code != 200:
        return f"Request {item.index} returned HTTP {status_code} instead of 200."

    expected_result = "ACCEPTED" if item.expected_outcome == ValidationOutcomeKind.ACCEPTED else "REJECTED"
    expected_reason = None if item.expected_outcome == ValidationOutcomeKind.ACCEPTED else item.expected_outcome.value

    if payload.get("result") != expected_result:
        return f"Request {item.index} expected result {expected_result}, got {payload.get('result')!r}."
    if payload.get("reason") != expected_reason:
        return f"Request {item.index} expected reason {expected_reason!r}, got {payload.get('reason')!r}."
    if payload.get("ticketId") != str(item.ticket_id):
        return f"Request {item.index} ticketId mismatch."
    if payload.get("validatorId") != str(expected_validator_id):
        return f"Request {item.index} validatorId mismatch."
    if payload.get("stopId") != str(expected_stop_id):
        return f"Request {item.index} stopId mismatch."
    return None


def execute_single_validation_request(
    client: APIClient,
    *,
    item: ValidationWorkloadItem,
    validator_id: uuid.UUID,
    stop_id: uuid.UUID,
    used_at: datetime,
) -> ValidationSample:
    """Send one POST /api/ticketing/v1/validations request and measure its API response time."""
    request_body = {
        "ticketId": str(item.ticket_id),
        "validatorId": str(validator_id),
        "usedAt": used_at.isoformat(),
    }
    idempotency_key = str(uuid.uuid4())
    started = time.perf_counter()
    response = client.post(
        VALIDATIONS_URL,
        data=request_body,
        format="json",
        HTTP_IDEMPOTENCY_KEY=idempotency_key,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    payload = response.json() if hasattr(response, "json") else {}
    error = verify_validation_outcome(
        item,
        status_code=response.status_code,
        payload=payload,
        expected_validator_id=validator_id,
        expected_stop_id=stop_id,
    )
    return ValidationSample(
        expected_outcome=item.expected_outcome,
        latency_ms=elapsed_ms,
        status_code=response.status_code,
        error=error,
    )


def verify_database_consistency(
    fixtures: ValidationBenchmarkFixtures,
    workload: Sequence[ValidationWorkloadItem],
) -> list[str]:
    """Verify persisted ValidationAttempt counts and Ticket remaining_journeys after the run."""
    failures: list[str] = []
    recorded_attempts = ValidationAttempt.objects.filter(validator=fixtures.validator).count()
    if recorded_attempts != len(workload):
        failures.append(f"Expected {len(workload)} ValidationAttempt rows, found {recorded_attempts}.")

    for ticket in fixtures.accepted_tickets:
        ticket.refresh_from_db()
        if ticket.remaining_journeys != 9:
            failures.append(
                f"Accepted ticket {ticket.id} expected remaining_journeys=9, got {ticket.remaining_journeys}."
            )

    for ticket in fixtures.exhausted_tickets:
        ticket.refresh_from_db()
        if ticket.remaining_journeys != 0:
            failures.append(
                f"Exhausted ticket {ticket.id} expected remaining_journeys=0, got {ticket.remaining_journeys}."
            )
    return failures


def run_validation_latency_benchmark(
    profile: ValidationLoadProfile | None = None,
) -> ValidationBenchmarkResult:
    """Run the end-to-end validation API latency benchmark and verify correctness under load (NFR-041)."""
    active_profile = profile or ValidationLoadProfile()
    fixtures = setup_validation_benchmark_fixtures(active_profile)
    workload = build_validation_workload(
        active_profile,
        accepted_ticket_ids=[ticket.id for ticket in fixtures.accepted_tickets],
        exhausted_ticket_ids=[ticket.id for ticket in fixtures.exhausted_tickets],
    )
    client = build_authenticated_validator_client()
    used_at = datetime.now(UTC)

    samples: list[ValidationSample] = []
    benchmark_start = time.perf_counter()
    for item in workload:
        samples.append(
            execute_single_validation_request(
                client,
                item=item,
                validator_id=fixtures.validator.id,
                stop_id=fixtures.validator.stop_id,
                used_at=used_at,
            )
        )
    elapsed_total_seconds = time.perf_counter() - benchmark_start

    latencies_ms = [sample.latency_ms for sample in samples]
    latency_summary = summarize_latencies(latencies_ms)
    response_failures = [sample.error for sample in samples if sample.error is not None]
    db_failures = verify_database_consistency(fixtures, workload)
    all_failures = response_failures + db_failures

    accepted_count = sum(
        1 for sample in samples if sample.error is None and sample.expected_outcome == ValidationOutcomeKind.ACCEPTED
    )
    unknown_count = sum(
        1
        for sample in samples
        if sample.error is None and sample.expected_outcome == ValidationOutcomeKind.UNKNOWN_TICKET
    )
    exhausted_count = sum(
        1
        for sample in samples
        if sample.error is None and sample.expected_outcome == ValidationOutcomeKind.NO_JOURNEYS_LEFT
    )
    error_count = sum(1 for sample in samples if sample.error is not None)
    meets_target = latency_summary.p95_ms < (active_profile.target_p95_seconds * 1000.0)

    return ValidationBenchmarkResult(
        total_requests=len(workload),
        accepted_count=accepted_count,
        rejected_unknown_ticket_count=unknown_count,
        rejected_no_journeys_left_count=exhausted_count,
        unexpected_error_count=error_count,
        correctness_passed=len(all_failures) == 0,
        correctness_failures=all_failures,
        elapsed_total_seconds=elapsed_total_seconds,
        throughput_rps=len(workload) / elapsed_total_seconds if elapsed_total_seconds > 0 else 0.0,
        mean_ms=latency_summary.mean_ms,
        median_ms=latency_summary.median_ms,
        p95_ms=latency_summary.p95_ms,
        p99_ms=latency_summary.p99_ms,
        max_ms=latency_summary.max_ms,
        measurement_boundary=API_RESPONSE_TIME_BOUNDARY,
        target_p95_seconds=active_profile.target_p95_seconds,
        target_status=CONFIRMED_TARGET_STATUS,
        meets_p95_target=meets_target,
        latencies_ms=latencies_ms,
    )
