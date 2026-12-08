"""RabbitMQ outbox relay for ticketing-service (FR-036, NFR-015).

Same design and behaviour as core-backend's relay (apps/core-backend/outbox/publisher.py): publisher confirms,
mandatory routing, one row locked with select_for_update(skip_locked=True) per publish, conventions.md (Events).
"""

import importlib
import json
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any  # Any: pika BlockingConnection/Channel or test double
from uuid import UUID

import structlog
from django.conf import settings
from django.db import transaction
from metro_common.broker_auth import require_broker_credentials

from common.clock import Clock, default_clock
from outbox.models import OutboxEvent

logger = structlog.get_logger(__name__)

DEFAULT_EXCHANGE = "metro.events"


@dataclass(frozen=True)
class PublishBatchResult:
    """Summary of one outbox publish pass."""

    published: int = 0
    failed: int = 0
    published_event_ids: tuple[UUID, ...] = field(default_factory=tuple)


def _load_pika() -> ModuleType:
    return importlib.import_module("pika")


def _connection_lost_errors() -> tuple[type[BaseException], ...]:
    """pika exceptions meaning the connection or channel is gone, not that one message failed."""
    exceptions = _load_pika().exceptions
    return (
        exceptions.AMQPConnectionError,
        exceptions.ConnectionWrongStateError,
        exceptions.ChannelWrongStateError,
        exceptions.ChannelClosed,
    )


class BrokerUnavailable(Exception):
    """RabbitMQ could not be reached or the connection was lost (NFR-012). Pending rows stay PENDING."""


def connection_parameters(
    *, host: str, port: int, user: str, password: str, virtual_host: str = "/"
) -> Any:  # Any: pika.ConnectionParameters
    """Bounded connection parameters from settings (.ai/sdd/specs/call-timeouts/design.md, calls #2-#3)."""
    pika = _load_pika()
    return pika.ConnectionParameters(
        host=host,
        port=port,
        credentials=pika.PlainCredentials(user, password),
        virtual_host=virtual_host,
        socket_timeout=settings.RABBITMQ_SOCKET_TIMEOUT_SECONDS,
        stack_timeout=settings.RABBITMQ_STACK_TIMEOUT_SECONDS,
        connection_attempts=settings.RABBITMQ_CONNECTION_ATTEMPTS,
        retry_delay=settings.RABBITMQ_RETRY_DELAY_SECONDS,
        heartbeat=settings.RABBITMQ_HEARTBEAT_SECONDS,
        blocked_connection_timeout=settings.RABBITMQ_BLOCKED_CONNECTION_TIMEOUT_SECONDS,
    )


def _build_properties(
    event: OutboxEvent, correlation_id: str
) -> Any:  # Any: pika BasicProperties or fallback dataclass
    try:
        pika = _load_pika()
        return pika.BasicProperties(
            delivery_mode=2,
            content_type="application/json",
            message_id=str(event.event_id),
            correlation_id=correlation_id,
            type=event.event_type,
        )
    except ModuleNotFoundError:
        return _FallbackProperties(
            delivery_mode=2,
            content_type="application/json",
            message_id=str(event.event_id),
            correlation_id=correlation_id,
            type=event.event_type,
        )


@dataclass(frozen=True)
class _FallbackProperties:
    delivery_mode: int
    content_type: str
    message_id: str
    correlation_id: str
    type: str


class OutboxPublisher:
    """Publishes PENDING OutboxEvent rows to RabbitMQ topic exchange metro.events."""

    def __init__(
        self,
        *,
        host: str | None = None,
        port: int | None = None,
        user: str | None = None,
        password: str | None = None,
        exchange: str = DEFAULT_EXCHANGE,
        connection: Any | None = None,
        channel: Any | None = None,
        clock: Clock = default_clock,
    ) -> None:
        self.host = host or getattr(settings, "RABBITMQ_HOST", "localhost")
        self.port = port or getattr(settings, "RABBITMQ_PORT", 5672)
        self.user = user if user is not None else settings.RABBITMQ_USER
        self.password = password if password is not None else getattr(settings, "RABBITMQ_PASSWORD", "")
        self.virtual_host = settings.RABBITMQ_VHOST
        self.exchange = exchange
        self.connection = connection
        self.channel = channel
        self.clock = clock
        self._topology_ready = False
        self._returned_message: tuple[int, str] | None = None

    def connect(self) -> None:
        """Open RabbitMQ connection/channel when not injected."""
        if self.channel is not None and not getattr(self.channel, "is_closed", False):
            return

        pika = _load_pika()
        try:
            if self.connection is None or getattr(self.connection, "is_closed", False):
                require_broker_credentials(self.user, self.password)
                parameters = connection_parameters(
                    host=self.host,
                    port=self.port,
                    user=self.user,
                    password=self.password,
                    virtual_host=self.virtual_host,
                )
                self.connection = pika.BlockingConnection(parameters)

            self.channel = self.connection.channel()
        # pika raises the socket error itself (e.g. socket.gaierror) when the broker host cannot be resolved.
        except (pika.exceptions.AMQPError, OSError) as exc:
            raise BrokerUnavailable(f"{type(exc).__name__}: {exc}") from exc
        self._topology_ready = False

    def _on_returned_message(
        self,
        _channel: Any,
        _method: Any,
        _properties: Any,
        _body: bytes,
    ) -> None:
        reply_code = int(getattr(_method, "reply_code", 0))
        reply_text = str(getattr(_method, "reply_text", "unroutable"))
        self._returned_message = (reply_code, reply_text)

    def setup_topology(self) -> None:
        """Declare durable topic exchange, consumer bindings, and publisher confirms before publishing."""
        self.connect()
        assert self.channel is not None
        try:
            self.channel.exchange_declare(
                exchange=self.exchange,
                exchange_type="topic",
                durable=True,
            )
            queue_declare = getattr(self.channel, "queue_declare", None)
            queue_bind = getattr(self.channel, "queue_bind", None)
            if callable(queue_declare) and callable(queue_bind):
                self.channel.exchange_declare(
                    exchange="metro.events.dlx",
                    exchange_type="topic",
                    durable=True,
                )
                queue_unbind = getattr(self.channel, "queue_unbind", None)
                for consumer_queue, dlq_name, routing_key in (
                    ("notification-service.events", "notification-service.events.dlq", "ticketing.ticket.purchased"),
                    ("occupancy-service.events", "occupancy-service.events.dlq", "ticketing.ticket.validated"),
                ):
                    queue_declare(queue=dlq_name, durable=True)
                    queue_bind(queue=dlq_name, exchange="metro.events.dlx", routing_key=dlq_name)
                    if callable(queue_unbind):
                        queue_unbind(queue=dlq_name, exchange="metro.events.dlx", routing_key="#")
                    queue_declare(
                        queue=consumer_queue,
                        durable=True,
                        arguments={
                            "x-dead-letter-exchange": "metro.events.dlx",
                            "x-dead-letter-routing-key": dlq_name,
                        },
                    )
                    queue_bind(queue=consumer_queue, exchange=self.exchange, routing_key=routing_key)
            confirm_delivery = getattr(self.channel, "confirm_delivery", None)
            if callable(confirm_delivery):
                confirm_delivery()
        except (_load_pika().exceptions.AMQPError, OSError) as exc:
            raise BrokerUnavailable(f"{type(exc).__name__}: {exc}") from exc
        add_return_cb = getattr(self.channel, "add_on_return_callback", None)
        if callable(add_return_cb):
            add_return_cb(self._on_returned_message)
        self._topology_ready = True

    def _publish_single(self, event: OutboxEvent) -> bool:
        """Publish one locked outbox row with mandatory routing and return True if confirmed."""
        assert self.channel is not None
        correlation_id = str(event.body.get("correlationId") or "")
        properties = _build_properties(event, correlation_id)
        payload = json.dumps(event.body, separators=(",", ":")).encode("utf-8")
        self._returned_message = None

        try:
            confirmed = self.channel.basic_publish(
                exchange=self.exchange,
                routing_key=event.routing_key,
                body=payload,
                properties=properties,
                mandatory=True,
            )
        except _connection_lost_errors() as exc:
            # The broker connection itself is gone (NFR-012, CT-05): stop instead of failing every remaining row.
            # Raising inside the row's transaction rolls back its attempts increment; the row stays PENDING.
            raise BrokerUnavailable(f"{type(exc).__name__}: {exc}") from exc
        except Exception as exc:
            logger.error(
                "outbox_event_publish_failed",
                event_id=str(event.event_id),
                event_type=event.event_type,
                routing_key=event.routing_key,
                correlation_id=correlation_id,
                attempts=event.attempts,
                error=str(exc),
            )
            return False

        if confirmed is False or self._returned_message is not None:
            logger.error(
                "outbox_event_unconfirmed_or_unroutable",
                event_id=str(event.event_id),
                event_type=event.event_type,
                routing_key=event.routing_key,
                correlation_id=correlation_id,
                attempts=event.attempts,
                returned=self._returned_message,
            )
            return False
        return True

    def publish_pending(self, *, batch_size: int = 100) -> PublishBatchResult:
        """Publish up to batch_size PENDING outbox events atomically per confirmation."""
        if not self._topology_ready or self.channel is None or getattr(self.channel, "is_closed", False):
            self.setup_topology()

        pending_ids = list(
            OutboxEvent.objects.filter(status=OutboxEvent.Status.PENDING)
            .order_by("attempts", "updated_at", "created_at", "id")
            .values_list("id", flat=True)[:batch_size]
        )

        published_ids: list[UUID] = []
        failed = 0
        for row_id in pending_ids:
            with transaction.atomic():
                event = (
                    OutboxEvent.objects.select_for_update(skip_locked=True)
                    .filter(id=row_id, status=OutboxEvent.Status.PENDING)
                    .first()
                )
                if event is None:
                    continue

                event.attempts += 1
                if self._publish_single(event):
                    event.status = OutboxEvent.Status.PUBLISHED
                    event.published_at = self.clock.now()
                    event.save(update_fields=["status", "published_at", "attempts", "updated_at"])
                    published_ids.append(event.event_id)
                    logger.info(
                        "outbox_event_published",
                        event_id=str(event.event_id),
                        event_type=event.event_type,
                        routing_key=event.routing_key,
                        correlation_id=str(event.body.get("correlationId") or ""),
                    )
                else:
                    event.save(update_fields=["attempts", "updated_at"])
                    failed += 1

        return PublishBatchResult(
            published=len(published_ids),
            failed=failed,
            published_event_ids=tuple(published_ids),
        )

    def close(self) -> None:
        """Close underlying AMQP channel and connection cleanly."""
        if self.channel is not None and not getattr(self.channel, "is_closed", False):
            try:
                self.channel.close()
            except Exception:
                pass
        if self.connection is not None and not getattr(self.connection, "is_closed", False):
            try:
                self.connection.close()
            except Exception:
                pass
