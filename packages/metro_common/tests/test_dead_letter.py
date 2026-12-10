"""Unit tests for dead-letter context, inspection and replay helpers (NFR-016, MET-95)."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from metro_common.dead_letter import (
    DeadLetterQueue,
    describe_error,
    failure_headers,
    original_routing_key,
    parse_entry,
)
from metro_common.events import TicketValidatedV1
from pydantic import ValidationError

pytestmark = pytest.mark.unit

AT = datetime(2026, 12, 9, 8, 30, tzinfo=UTC)


def _props(**kwargs: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "headers": None,
        "content_type": "application/json",
        "message_id": None,
        "correlation_id": None,
        "type": None,
        "timestamp": None,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


@dataclass
class FakeChannel:
    """Holds a queue of (properties, body); records settlements like a broker would."""

    messages: list[tuple[Any, bytes]]
    publish_ok: bool = True
    confirms: int = 0
    published: list[dict[str, Any]] = field(default_factory=list)
    acked: list[int] = field(default_factory=list)
    nacks: list[dict[str, Any]] = field(default_factory=list)
    _next: int = 0

    def basic_get(self, queue: str, auto_ack: bool) -> tuple[Any, Any, Any]:
        assert auto_ack is False
        if self._next >= len(self.messages):
            return None, None, None
        props, body = self.messages[self._next]
        self._next += 1
        return SimpleNamespace(delivery_tag=self._next), props, body

    def basic_publish(self, **kwargs: Any) -> None:
        if not self.publish_ok:
            raise RuntimeError("unroutable")
        self.published.append(kwargs)

    def basic_ack(self, delivery_tag: int) -> None:
        self.acked.append(delivery_tag)

    def basic_nack(self, delivery_tag: int, multiple: bool = False, requeue: bool = True) -> None:
        self.nacks.append({"delivery_tag": delivery_tag, "multiple": multiple, "requeue": requeue})

    def confirm_delivery(self) -> None:
        self.confirms += 1


def _envelope(event_id: str) -> bytes:
    return json.dumps({"eventId": event_id, "type": "TicketValidated", "producer": "ticketing-service"}).encode()


def _dlq(channel: FakeChannel) -> DeadLetterQueue:
    return DeadLetterQueue(channel, "svc.events.dlq", properties_factory=SimpleNamespace, clock=lambda: AT)


@pytest.mark.req("NFR-016")
def test_validation_error_summary_never_echoes_rejected_input() -> None:
    with pytest.raises(ValidationError) as caught:
        TicketValidatedV1.model_validate({"validationId": "passenger-secret-value"})
    error_type, message = describe_error(caught.value)
    assert error_type == "ValidationError"
    assert "passenger-secret-value" not in message
    assert "validationId" in message or "validation_id" in message


@pytest.mark.req("NFR-016")
def test_error_message_is_one_bounded_line() -> None:
    _, message = describe_error(RuntimeError("line one\nline two " + "x" * 2000))
    assert "\n" not in message
    assert len(message) == 500 and message.endswith("...")


@pytest.mark.req("NFR-016")
def test_failure_headers_keep_original_headers_route_and_add_context() -> None:
    props = _props(headers={"x-retry-count": 3, "x-original-routing-key": "core.trip.delayed", "keep": "me"})
    headers = failure_headers(
        props,
        exc=ValueError("bad payload"),
        queue="svc.events",
        exchange="metro.events.retry",
        routing_key="svc.events",
        retries=3,
        failed_at=AT,
    )
    assert headers["keep"] == "me"
    assert headers["x-original-routing-key"] == "core.trip.delayed"
    assert headers["x-original-exchange"] == "metro.events.retry"
    assert headers["x-failure-error-type"] == "ValueError"
    assert headers["x-failure-error-message"] == "bad payload"
    assert headers["x-failure-failed-at"] == "2026-12-09T08:30:00Z"
    assert headers["x-failure-queue"] == "svc.events"
    assert headers["x-failure-retries"] == 3
    assert props.headers == {"x-retry-count": 3, "x-original-routing-key": "core.trip.delayed", "keep": "me"}
    assert original_routing_key(props, "svc.events") == "core.trip.delayed"
    assert original_routing_key(_props(), "core.trip.delayed") == "core.trip.delayed"


@pytest.mark.req("NFR-016")
def test_entry_from_broker_dead_lettering_and_malformed_body() -> None:
    death = [
        {
            "reason": "rejected",
            "queue": "svc.events",
            "count": 1,
            "exchange": "metro.events",
            "routing-keys": ["core.disruption.created"],
            "time": AT,
        }
    ]
    entry = parse_entry(1, _props(headers={"x-death": death}), b"{not json")
    assert entry.event_id is None
    assert entry.error_type is None
    assert entry.routing_key == "core.disruption.created"
    assert entry.failure_queue == "svc.events"
    assert entry.broker_deaths[0]["reason"] == "rejected"
    assert entry.broker_deaths[0]["time"] == "2026-12-09T08:30:00Z"
    data = entry.to_dict()
    assert "body" not in data and data["bodyBytes"] == 9
    assert entry.to_dict(include_payload=True)["body"] == "{not json"


@pytest.mark.req("NFR-016")
def test_inspect_returns_every_message_to_the_queue() -> None:
    channel = FakeChannel([(_props(), _envelope("a")), (_props(), _envelope("b")), (_props(), _envelope("c"))])
    entries = _dlq(channel).inspect(limit=2)
    assert [e.event_id for e in entries] == ["a", "b"]
    assert channel.acked == [] and channel.published == []
    assert channel.nacks == [{"delivery_tag": 2, "multiple": True, "requeue": True}]


@pytest.mark.req("NFR-016")
def test_replay_moves_only_selected_events_with_fresh_retry_budget() -> None:
    retried = _props(
        headers={"x-retry-count": 2, "x-death": [{"reason": "expired"}], "x-failure-error-type": "RuntimeError"},
        message_id="m-b",
    )
    channel = FakeChannel([(_props(), _envelope("a")), (retried, _envelope("b")), (_props(), _envelope("c"))])
    result = _dlq(channel).replay("svc.events", keys=["b"])
    assert channel.confirms == 1
    assert [e.event_id for e in result.replayed] == ["b"] and result.kept == 2 and result.failed == []
    (sent,) = channel.published
    assert sent["exchange"] == "" and sent["routing_key"] == "svc.events" and sent["mandatory"] is True
    assert sent["body"] == _envelope("b")
    headers = sent["properties"].headers
    assert "x-retry-count" not in headers and "x-death" not in headers
    assert headers["x-replay-count"] == 1 and headers["x-replayed-at"] == "2026-12-09T08:30:00Z"
    assert headers["x-failure-error-type"] == "RuntimeError"
    assert sent["properties"].message_id == "m-b" and sent["properties"].delivery_mode == 2
    assert channel.acked == [2]
    assert channel.nacks == [{"delivery_tag": 3, "multiple": True, "requeue": True}]


@pytest.mark.req("NFR-016")
def test_unconfirmed_replay_keeps_the_message_in_the_dead_letter_queue() -> None:
    channel = FakeChannel([(_props(), _envelope("a"))], publish_ok=False)
    result = _dlq(channel).replay("svc.events", replay_all=True)
    assert result.replayed == [] and [e.event_id for e in result.failed] == ["a"]
    assert channel.acked == []
    assert channel.nacks == [{"delivery_tag": 1, "multiple": True, "requeue": True}]


@pytest.mark.req("NFR-016")
def test_replay_requires_an_explicit_selection() -> None:
    channel = FakeChannel([(_props(), _envelope("a"))])
    with pytest.raises(ValueError):
        _dlq(channel).replay("svc.events")
    assert channel.nacks == [] and channel.acked == []
