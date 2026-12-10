"""NFR-026 / MET-102: the availability calculation and probe classification (tests/system/availability.py).

Pure functions plus one probe round-trip against a local stdlib HTTP server. No Docker, VM or credentials.
"""

import json
import socket
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any  # Any: JSON bodies

import availability as av
import pytest

T0 = datetime(2026, 11, 1, tzinfo=UTC)


def sample(sli: str, offset_s: float, ok: bool = True, counted: bool = True) -> av.Sample:
    return av.Sample(sli, T0 + timedelta(seconds=offset_s), counted, ok, av.GOOD if ok else "http_503")


def series(sli: str, slots: int, bad: set[int] = frozenset(), interval: int = 60) -> list[av.Sample]:
    return [sample(sli, i * interval + 1, ok=i not in bad) for i in range(slots)]


@pytest.mark.req("NFR-026")
@pytest.mark.parametrize(
    ("sli", "status", "elapsed", "body", "expected"),
    [
        ("consultation", 200, 0.1, {"results": [], "next": None}, (True, True, "ok")),
        ("consultation", 200, 0.1, {"error": {}}, (True, False, "bad_body")),
        ("consultation", 503, 0.1, {"error": {}}, (True, False, "http_503")),
        ("consultation", 500, 0.1, None, (True, False, "http_500")),
        ("consultation", 429, 0.1, None, (True, False, "http_429")),
        ("consultation", None, 5.0, None, (True, False, "no_response")),
        ("consultation", 200, 5.5, {"results": []}, (True, False, "too_slow")),
        ("validation", 200, 0.2, {"result": "REJECTED", "reason": "UNKNOWN_TICKET"}, (True, True, "ok")),
        ("validation", 200, 0.2, {"result": "ACCEPTED", "reason": None}, (True, False, "unexpected_decision")),
        ("validation", 200, 0.2, {"result": "REJECTED", "reason": "EXPIRED"}, (True, False, "unexpected_decision")),
        ("validation", 401, 0.1, {"error": {}}, (False, False, "probe_invalid_http_401")),
        ("validation", 404, 0.1, {"error": {}}, (False, False, "probe_invalid_http_404")),
    ],
)
def test_classify_counts_service_failures_and_ignores_probe_faults(
    sli: str, status: int | None, elapsed: float, body: Any, expected: tuple[bool, bool, str]
) -> None:
    outcome = av.classify(sli, status, elapsed, body, timeout_s=5.0)
    assert (outcome.counted, outcome.ok, outcome.reason) == expected


@pytest.mark.req("NFR-026")
def test_numerator_and_denominator_are_good_and_measured_slots() -> None:
    end = T0 + timedelta(minutes=10)
    result = av.compute(series("validation", 10, bad={3, 4}), sli="validation", start=T0, end=end, now=end)
    assert result["slots"] == {"total": 10, "good": 8, "bad": 2, "unobserved": 0, "excluded_maintenance": 0}
    assert result["availability"] == 0.8
    assert result["coverage"] == 1.0
    assert result["downtime_seconds"] == 120
    assert result["bad_periods"] == [{"start": "2026-11-01T00:03:00.000Z", "end": "2026-11-01T00:05:00.000Z"}]


@pytest.mark.req("NFR-026")
def test_other_sli_and_probe_faults_do_not_count() -> None:
    end = T0 + timedelta(minutes=3)
    samples = [
        sample("consultation", 1, ok=False),
        sample("validation", 1),
        sample("validation", 61, ok=False, counted=False),  # probe credential rejected
    ]
    result = av.compute(samples, sli="validation", start=T0, end=end, now=end)
    assert result["slots"] == {"total": 3, "good": 1, "bad": 0, "unobserved": 2, "excluded_maintenance": 0}
    assert result["availability"] == 1.0
    assert result["coverage"] == pytest.approx(1 / 3)


@pytest.mark.req("NFR-026")
def test_a_slot_with_any_failed_probe_is_bad() -> None:
    end = T0 + timedelta(minutes=1)
    samples = [sample("consultation", 1), sample("consultation", 30, ok=False)]
    result = av.compute(samples, sli="consultation", start=T0, end=end, now=end)
    assert (result["slots"]["good"], result["slots"]["bad"]) == (0, 1)


@pytest.mark.req("NFR-026")
def test_planned_maintenance_is_excluded_only_with_notice_and_only_for_its_slis() -> None:
    end = T0 + timedelta(minutes=10)
    planned = av.Maintenance(
        T0 + timedelta(minutes=2), T0 + timedelta(minutes=4), T0 - timedelta(days=2), ("validation",), "db upgrade"
    )
    late = av.Maintenance(
        T0 + timedelta(minutes=6), T0 + timedelta(minutes=7), T0 + timedelta(minutes=5), ("validation",), "hotfix"
    )
    samples = series("validation", 10, bad={2, 3, 6}) + series("consultation", 10, bad={2})
    validation = av.compute(samples, sli="validation", start=T0, end=end, maintenance=[planned, late], now=end)
    assert validation["slots"] == {"total": 10, "good": 7, "bad": 1, "unobserved": 0, "excluded_maintenance": 2}
    assert validation["availability"] == 7 / 8
    assert validation["excluded_seconds"] == 120
    assert [w["reason"] for w in validation["maintenance_not_excluded"]] == ["hotfix"]
    consultation = av.compute(samples, sli="consultation", start=T0, end=end, maintenance=[planned, late], now=end)
    assert consultation["slots"]["excluded_maintenance"] == 0
    assert consultation["slots"]["bad"] == 1


@pytest.mark.req("NFR-026")
def test_a_short_window_is_an_exercise_never_a_monthly_result() -> None:
    end = T0 + timedelta(hours=1)
    result = av.compute(series("consultation", 60), sli="consultation", start=T0, end=end, now=end)
    assert (result["kind"], result["verdict"]) == ("exercise", "not_assessed")
    assert result["availability"] == 1.0
    assert result["target_status"] == "proposed, not approved"


@pytest.mark.req("NFR-026")
def test_a_month_that_has_not_ended_is_never_reported_as_passed() -> None:
    end = datetime(2026, 12, 1, tzinfo=UTC)
    result = av.compute(series("consultation", 100), sli="consultation", start=T0, end=end, now=T0 + timedelta(days=3))
    assert (result["kind"], result["verdict"]) == ("monthly", "incomplete_month")


@pytest.mark.req("NFR-026")
def test_a_month_with_too_little_coverage_is_not_assessed_against_the_target() -> None:
    end = datetime(2026, 12, 1, tzinfo=UTC)
    result = av.compute(series("consultation", 100), sli="consultation", start=T0, end=end, now=end)
    assert result["verdict"] == "insufficient_coverage"
    assert result["availability"] == 1.0


@pytest.mark.req("NFR-026")
@pytest.mark.parametrize(("bad", "verdict"), [(216, "meets_proposed_target"), (217, "below_proposed_target")])
def test_a_complete_observed_month_is_compared_with_the_proposed_target(bad: int, verdict: str) -> None:
    # November 2026: 30 days = 43,200 one-minute slots; 0.5 % of them is 216 slots (3 h 36 min).
    end = datetime(2026, 12, 1, tzinfo=UTC)
    result = av.compute(series("validation", 43_200, bad=set(range(bad))), sli="validation", start=T0, end=end, now=end)
    assert result["slots"]["total"] == 43_200
    assert result["verdict"] == verdict


@pytest.mark.req("NFR-026")
def test_calendar_month_detection() -> None:
    assert av.is_calendar_month(T0, datetime(2026, 12, 1, tzinfo=UTC))
    assert av.is_calendar_month(datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    assert not av.is_calendar_month(T0, datetime(2026, 11, 30, tzinfo=UTC))
    assert not av.is_calendar_month(T0 + timedelta(hours=1), datetime(2026, 12, 1, 1, tzinfo=UTC))


@pytest.mark.req("NFR-026")
def test_maintenance_windows_are_validated() -> None:
    with pytest.raises(ValueError, match="unknown SLI"):
        av.Maintenance.from_json(
            {
                "start": "2026-11-01T00:00:00Z",
                "end": "2026-11-01T01:00:00Z",
                "declared_at": "2026-10-01T00:00:00Z",
                "slis": ["web"],
            }
        )
    with pytest.raises(ValueError, match="end after"):
        av.Maintenance.from_json(
            {"start": "2026-11-01T01:00:00Z", "end": "2026-11-01T00:00:00Z", "declared_at": "2026-10-01T00:00:00Z"}
        )
    with pytest.raises(ValueError, match="time zone"):
        av.parse_time("2026-11-01T00:00:00")


@pytest.mark.req("NFR-026")
def test_samples_round_trip_through_json_lines() -> None:
    original = av.Sample("validation", T0, True, False, "http_503", 503, 12)
    assert av.Sample.from_json(json.loads(json.dumps(original.to_json()))) == original


class _Handler(BaseHTTPRequestHandler):
    seen: list[dict[str, Any]] = []

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self._reply(200, {"results": [], "next": None, "previous": None})

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append(
            {"auth": self.headers["Authorization"], "idem": self.headers.get("Idempotency-Key"), **body}
        )
        self._reply(200, {"result": "REJECTED", "reason": "UNKNOWN_TICKET"})

    def _reply(self, status: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args: Any) -> None:
        return


@pytest.fixture
def server() -> Iterator[str]:
    httpd = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()


@pytest.mark.req("NFR-026")
def test_probes_send_the_synthetic_request_and_classify_the_answer(server: str) -> None:
    validator = "5c1d1c2e-0000-4000-8000-000000000026"
    assert av.probe_consultation(server, 5.0).ok
    result = av.probe_validation(server, validator, "dummy-token", 5.0)
    assert (result.counted, result.ok, result.status) == (True, True, 200)
    sent = _Handler.seen[-1]
    assert sent["ticketId"] == av.PROBE_TICKET_ID and sent["validatorId"] == validator
    assert sent["auth"] == "Bearer dummy-token"
    assert sent["idem"] is None  # no idempotency record per probe


@pytest.mark.req("NFR-026")
def test_an_unreachable_service_is_a_counted_failure() -> None:
    result = av.probe_consultation("http://127.0.0.1:9", 1.0)
    assert (result.counted, result.ok, result.reason) == (True, False, "no_response")


def _raw_server(reply: bytes) -> tuple[socket.socket, threading.Thread]:
    """Accept one connection, read the request head, send `reply` as is and close."""
    listener = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        conn, _ = listener.accept()
        with conn:
            conn.recv(65536)
            conn.sendall(reply)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return listener, thread


@pytest.mark.req("NFR-026")
@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (b"NOT-HTTP garbage\r\n\r\n", (True, False, "no_response", None)),  # BadStatusLine
        (b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"res', (True, False, "no_response", None)),  # cut off
        (b'HTTP/1.1 503 Service Unavailable\r\nContent-Length: 100\r\n\r\n{"err', (True, False, "http_503", 503)),
    ],
    ids=["malformed-status-line", "cut-off-body", "cut-off-error-body"],
)
def test_a_malformed_or_cut_off_response_is_a_counted_failure_not_a_crash(
    reply: bytes, expected: tuple[bool, bool, str, int | None]
) -> None:
    listener, thread = _raw_server(reply)
    try:
        result = av.probe_consultation(f"http://127.0.0.1:{listener.getsockname()[1]}", 2.0)
    finally:
        thread.join(5)
        listener.close()
    assert (result.counted, result.ok, result.reason, result.status) == expected


@pytest.mark.req("NFR-026")
def test_the_exercise_readiness_check_treats_a_malformed_answer_as_not_ready() -> None:
    import run_availability_exercise as exercise

    listener, thread = _raw_server(b"NOT-HTTP garbage\r\n\r\n")
    try:
        assert exercise.ready(f"http://127.0.0.1:{listener.getsockname()[1]}") is False
    finally:
        thread.join(5)
        listener.close()
