"""Dead-letter context, inspection and controlled replay over an AMQP 0-9-1 channel (NFR-016).

Cross-cutting broker plumbing shared by the consumers: no domain logic, no database access and no AMQP client
dependency. Callers pass their channel (a pika ``BlockingChannel`` in production) and a properties factory
(``pika.BasicProperties``), so this module stays importable without pika.

Design: ``.ai/sdd/specs/dead-letter-recovery/design.md``.
"""

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any  # Any: AMQP channel, method frames and properties are client objects or test doubles

RETRY_COUNT_HEADER = "x-retry-count"
REPLAY_COUNT_HEADER = "x-replay-count"
REPLAYED_AT_HEADER = "x-replayed-at"
ORIGINAL_EXCHANGE_HEADER = "x-original-exchange"
ORIGINAL_ROUTING_KEY_HEADER = "x-original-routing-key"
ERROR_TYPE_HEADER = "x-failure-error-type"
ERROR_MESSAGE_HEADER = "x-failure-error-message"
FAILED_AT_HEADER = "x-failure-failed-at"
FAILURE_QUEUE_HEADER = "x-failure-queue"
FAILURE_RETRIES_HEADER = "x-failure-retries"
BROKER_DEATH_HEADER = "x-death"

MAX_ERROR_MESSAGE_CHARS = 500

PropertiesFactory = Callable[..., Any]
Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def headers_of(properties: Any) -> dict[str, Any]:
    """Return a copy of a delivery's headers (empty when absent or not a mapping)."""
    raw = getattr(properties, "headers", None)
    return dict(raw) if isinstance(raw, Mapping) else {}


def describe_error(exc: BaseException) -> tuple[str, str]:
    """Return (error type, bounded message) for a failure, without echoing rejected input values.

    Pydantic validation errors embed the offending input in ``str(exc)``; their summary is built from the error
    locations and messages only. Other messages are collapsed to one line and truncated.
    """
    error_type = type(exc).__name__
    errors = getattr(exc, "errors", None)
    message: str
    if callable(errors):
        try:
            items = errors(include_input=False, include_url=False, include_context=False)
            message = "; ".join(
                f"{'.'.join(str(p) for p in item.get('loc', ()))}: {item.get('msg', '')}" for item in items
            )
        except TypeError:
            message = str(exc)
    else:
        message = str(exc)
    message = " ".join(message.split()) or error_type
    if len(message) > MAX_ERROR_MESSAGE_CHARS:
        message = message[: MAX_ERROR_MESSAGE_CHARS - 3] + "..."
    return error_type, message


def with_original_route(headers: dict[str, Any], *, exchange: str | None, routing_key: str | None) -> dict[str, Any]:
    """Record the first delivery's exchange and routing key; later retry or replay hops keep them."""
    if exchange is not None and ORIGINAL_EXCHANGE_HEADER not in headers:
        headers[ORIGINAL_EXCHANGE_HEADER] = exchange
    if routing_key is not None and ORIGINAL_ROUTING_KEY_HEADER not in headers:
        headers[ORIGINAL_ROUTING_KEY_HEADER] = routing_key
    return headers


def original_routing_key(properties: Any, delivered_routing_key: str | None) -> str | None:
    """Routing key the producer used, even after a retry-queue or replay hop changed the delivered one."""
    recorded = headers_of(properties).get(ORIGINAL_ROUTING_KEY_HEADER)
    return _text(recorded) if recorded is not None else delivered_routing_key


def failure_headers(
    properties: Any,
    *,
    exc: BaseException,
    queue: str,
    exchange: str | None,
    routing_key: str | None,
    retries: int,
    failed_at: datetime,
) -> dict[str, Any]:
    """Headers for a dead-lettered copy: the original headers plus the final failure's diagnostic context."""
    headers = with_original_route(headers_of(properties), exchange=exchange, routing_key=routing_key)
    error_type, error_message = describe_error(exc)
    headers[ERROR_TYPE_HEADER] = error_type
    headers[ERROR_MESSAGE_HEADER] = error_message
    headers[FAILED_AT_HEADER] = _iso(failed_at)
    headers[FAILURE_QUEUE_HEADER] = queue
    headers[FAILURE_RETRIES_HEADER] = max(0, int(retries))
    return headers


def copy_properties(properties: Any, headers: dict[str, Any], properties_factory: PropertiesFactory) -> Any:
    """Persistent copy of a delivery's properties with replaced headers (eventId-bearing fields preserved)."""
    return properties_factory(
        delivery_mode=2,
        content_type=getattr(properties, "content_type", None) or "application/json",
        message_id=getattr(properties, "message_id", None),
        correlation_id=getattr(properties, "correlation_id", None),
        type=getattr(properties, "type", None),
        timestamp=getattr(properties, "timestamp", None),
        headers=headers,
    )


def confirmed_publish(channel: Any, *, exchange: str, routing_key: str, body: bytes, properties: Any) -> bool:
    """Publish with mandatory routing on a confirm-mode channel; False when the broker did not take it.

    pika's ``BlockingChannel`` in confirm mode raises on a broker nack or an unroutable return and returns None on
    success, so only an exception or an explicit False counts as failure.
    """
    try:
        result = channel.basic_publish(
            exchange=exchange, routing_key=routing_key, body=body, properties=properties, mandatory=True
        )
    except Exception:
        return False
    return result is not False


@dataclass(frozen=True)
class DeadLetterEntry:
    """One retained message, as an operator sees it. ``body`` is withheld from ``to_dict`` unless asked for."""

    position: int
    event_id: str | None
    event_type: str | None
    producer: str | None
    correlation_id: str | None
    message_id: str | None
    routing_key: str | None
    error_type: str | None
    error_message: str | None
    failed_at: str | None
    failure_queue: str | None
    retries: int | None
    replay_count: int
    broker_deaths: list[dict[str, Any]] = field(default_factory=list)
    body: bytes = b""

    @property
    def body_sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()

    def matches(self, keys: Iterable[str]) -> bool:
        wanted = set(keys)
        return bool(wanted) and (self.event_id in wanted or self.message_id in wanted)

    def to_dict(self, *, include_payload: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "position": self.position,
            "eventId": self.event_id,
            "type": self.event_type,
            "producer": self.producer,
            "correlationId": self.correlation_id,
            "messageId": self.message_id,
            "routingKey": self.routing_key,
            "errorType": self.error_type,
            "errorMessage": self.error_message,
            "failedAt": self.failed_at,
            "failureQueue": self.failure_queue,
            "retries": self.retries,
            "replayCount": self.replay_count,
            "brokerDeaths": self.broker_deaths,
            "bodyBytes": len(self.body),
            "bodySha256": self.body_sha256,
        }
        if include_payload:
            data["body"] = self.body.decode("utf-8", errors="replace")
        return data


def _death_summary(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    summary: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        when = item.get("time")
        keys = item.get("routing-keys")
        summary.append(
            {
                "reason": _text(item.get("reason")),
                "queue": _text(item.get("queue")),
                "count": _int(item.get("count"), default=0),
                "exchange": _text(item.get("exchange")),
                "routingKeys": [_text(k) for k in keys] if isinstance(keys, list) else [],
                "time": _iso(when) if isinstance(when, datetime) else _text(when),
            }
        )
    return summary


def parse_entry(position: int, properties: Any, body: bytes | str) -> DeadLetterEntry:
    """Read a retained message's envelope and failure context; a malformed body still yields an entry."""
    raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    envelope: dict[str, Any] = {}
    try:
        decoded = json.loads(raw)
        if isinstance(decoded, dict):
            envelope = decoded
    except (ValueError, UnicodeDecodeError):
        envelope = {}
    headers = headers_of(properties)
    deaths = _death_summary(headers.get(BROKER_DEATH_HEADER))
    routing_key = _text(headers.get(ORIGINAL_ROUTING_KEY_HEADER))
    if routing_key is None and deaths and deaths[-1]["routingKeys"]:
        routing_key = deaths[-1]["routingKeys"][0]
    retries_raw = headers.get(FAILURE_RETRIES_HEADER, headers.get(RETRY_COUNT_HEADER))
    return DeadLetterEntry(
        position=position,
        event_id=_text(envelope.get("eventId") or envelope.get("event_id")),
        event_type=_text(envelope.get("type") or envelope.get("event_type")),
        producer=_text(envelope.get("producer")),
        correlation_id=_text(envelope.get("correlationId") or envelope.get("correlation_id")),
        message_id=_text(getattr(properties, "message_id", None)),
        routing_key=routing_key,
        error_type=_text(headers.get(ERROR_TYPE_HEADER)),
        error_message=_text(headers.get(ERROR_MESSAGE_HEADER)),
        failed_at=_text(headers.get(FAILED_AT_HEADER)),
        failure_queue=_text(headers.get(FAILURE_QUEUE_HEADER)) or (deaths[0]["queue"] if deaths else None),
        retries=_int(retries_raw) if retries_raw is not None else None,
        replay_count=_int(headers.get(REPLAY_COUNT_HEADER)),
        broker_deaths=deaths,
        body=raw,
    )


@dataclass
class ReplayResult:
    replayed: list[DeadLetterEntry] = field(default_factory=list)
    failed: list[DeadLetterEntry] = field(default_factory=list)
    kept: int = 0


class DeadLetterQueue:
    """Non-destructive inspection and selective, confirmed replay of one consumer's dead-letter queue.

    Messages are taken with ``basic_get`` and held unacknowledged, so each is seen once per run. Anything not
    replayed is returned to the queue with a requeueing nack before the run ends; a crashed run's unacknowledged
    messages are requeued by the broker when the channel closes. A replayed message is acknowledged only after the
    broker confirms its copy in the target queue, so a failure leaves it in the dead-letter queue.
    """

    def __init__(
        self,
        channel: Any,
        dlq: str,
        *,
        properties_factory: PropertiesFactory,
        clock: Clock = _utc_now,
        confirm_mode_enabled: bool = False,
    ) -> None:
        self.channel = channel
        self.dlq = dlq
        self.properties_factory = properties_factory
        self.clock = clock
        self.confirm_mode_enabled = confirm_mode_enabled

    def _fetch(self, limit: int) -> list[tuple[int, Any, bytes, DeadLetterEntry]]:
        fetched: list[tuple[int, Any, bytes, DeadLetterEntry]] = []
        while len(fetched) < max(0, limit):
            method, properties, body = self.channel.basic_get(queue=self.dlq, auto_ack=False)
            if method is None:
                break
            raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
            fetched.append((method.delivery_tag, properties, raw, parse_entry(len(fetched) + 1, properties, raw)))
        return fetched

    def _requeue(self, unsettled: list[int]) -> None:
        if unsettled:
            # multiple=True returns every still-unacknowledged delivery up to the highest unsettled tag.
            self.channel.basic_nack(delivery_tag=max(unsettled), multiple=True, requeue=True)

    def inspect(self, limit: int = 50) -> list[DeadLetterEntry]:
        """Return up to ``limit`` retained messages and leave every one of them in the queue."""
        fetched: list[tuple[int, Any, bytes, DeadLetterEntry]] = []
        try:
            fetched = self._fetch(limit)
            return [entry for *_, entry in fetched]
        finally:
            self._requeue([tag for tag, *_ in fetched])

    def replay(
        self,
        target_queue: str,
        *,
        keys: Iterable[str] = (),
        replay_all: bool = False,
        limit: int = 50,
    ) -> ReplayResult:
        """Copy selected messages to ``target_queue`` with a fresh retry budget, then remove them from the DLQ.

        ``keys`` select by envelope ``eventId`` or AMQP ``message_id``; ``replay_all`` selects every inspected
        message. The copy goes through the default exchange straight to the consumer's own queue, so other
        consumers of ``metro.events`` never see it. Consumers deduplicate by ``eventId`` (inbox), so replaying an
        event that was already applied has no further effect.
        """
        wanted = {str(k) for k in keys}
        if not wanted and not replay_all:
            raise ValueError("Select messages to replay with event ids or replay_all")
        if not self.confirm_mode_enabled:
            self.channel.confirm_delivery()
            self.confirm_mode_enabled = True
        result = ReplayResult()
        unsettled: list[int] = []
        try:
            fetched = self._fetch(limit)
            unsettled = [tag for tag, *_ in fetched]
            for tag, properties, raw, entry in fetched:
                if not (replay_all or entry.matches(wanted)):
                    result.kept += 1
                    continue
                headers = headers_of(properties)
                headers.pop(RETRY_COUNT_HEADER, None)
                headers.pop(BROKER_DEATH_HEADER, None)
                headers[REPLAY_COUNT_HEADER] = entry.replay_count + 1
                headers[REPLAYED_AT_HEADER] = _iso(self.clock())
                copy = copy_properties(properties, headers, self.properties_factory)
                if confirmed_publish(self.channel, exchange="", routing_key=target_queue, body=raw, properties=copy):
                    self.channel.basic_ack(delivery_tag=tag)
                    unsettled.remove(tag)
                    result.replayed.append(entry)
                else:
                    result.failed.append(entry)
            return result
        finally:
            self._requeue(unsettled)
