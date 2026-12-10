"""AMQP consumer for occupancy-service on RabbitMQ metro.events (FR-051, FR-055, NFR-014, NFR-016)."""

from collections.abc import Callable, Sequence
from typing import Any  # Any: pika BlockingConnection and BlockingChannel objects or test doubles

import pika
import structlog
from django.conf import settings
from django.db import close_old_connections
from metro_common.dead_letter import confirmed_publish, copy_properties, failure_headers, with_original_route
from metro_common.events import TicketValidatedV1

from common.clock import Clock, default_clock
from occupancy.events.handler import PoisonEventError, handle_event_message

logger = structlog.get_logger(__name__)

DEFAULT_EXCHANGE = "metro.events"
DEFAULT_QUEUE = "occupancy-service.events"
DEFAULT_RETRY_EXCHANGE = "metro.events.retry"
DEFAULT_DLX = "metro.events.dlx"
DEFAULT_DLQ = "occupancy-service.events.dlq"
DEFAULT_ROUTING_KEYS = (TicketValidatedV1.ROUTING_KEY, "core.trip.#", "core.schedule.#")
DEFAULT_RETRY_DELAYS_MS: tuple[int, ...] = (1000, 5000, 15000)


def _is_closed(resource: Any) -> bool:
    return getattr(resource, "is_closed", False) is True


class OccupancyEventConsumer:
    """Durable AMQP consumer with bounded TTL retry queues, isolated DLQ routing, and post-commit acks."""

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        user: str | None = None,
        password: str | None = None,
        exchange: str = DEFAULT_EXCHANGE,
        queue: str = DEFAULT_QUEUE,
        retry_exchange: str = DEFAULT_RETRY_EXCHANGE,
        retry_delays_ms: Sequence[int] = DEFAULT_RETRY_DELAYS_MS,
        dlx: str = DEFAULT_DLX,
        dlq: str = DEFAULT_DLQ,
        routing_keys: Sequence[str] = DEFAULT_ROUTING_KEYS,
        connection: Any | None = None,
        channel: Any | None = None,
        message_handler: Callable[[bytes | str], dict[str, Any]] = handle_event_message,
        clock: Clock = default_clock,
    ) -> None:
        self.host = host or str(getattr(settings, "RABBITMQ_HOST", "localhost"))
        self.port = port or int(getattr(settings, "RABBITMQ_PORT", 5672))
        self.user = user or str(getattr(settings, "RABBITMQ_USER", "guest"))
        self.password = password or str(getattr(settings, "RABBITMQ_PASSWORD", ""))
        self.exchange = exchange
        self.queue = queue
        self.retry_exchange = retry_exchange
        self.retry_delays_ms = tuple(int(ms) for ms in retry_delays_ms)
        self.dlx = dlx
        self.dlq = dlq
        self.routing_keys = tuple(routing_keys)
        self.connection = connection
        self.channel = channel
        self.message_handler = message_handler
        self.clock = clock
        self._is_consuming = False
        self._returned = False
        self._confirms_enabled = False

    def connect(self) -> None:
        if self.connection is None or _is_closed(self.connection):
            credentials = pika.PlainCredentials(self.user, self.password)
            params = pika.ConnectionParameters(
                host=self.host,
                port=self.port,
                credentials=credentials,
                heartbeat=60,
                blocked_connection_timeout=300,
            )
            self.connection = pika.BlockingConnection(params)
        if self.channel is None or _is_closed(self.channel):
            self.channel = self.connection.channel()

    def _on_return(self, *_args: Any) -> None:
        self._returned = True

    def setup_topology(self) -> None:
        if self.channel is None or _is_closed(self.channel):
            self.connect()
        assert self.channel is not None

        # 1. Dead-letter exchange and queue bound strictly to its own routing key (never '#').
        self.channel.exchange_declare(exchange=self.dlx, exchange_type="topic", durable=True)
        self.channel.queue_declare(queue=self.dlq, durable=True)
        self.channel.queue_bind(queue=self.dlq, exchange=self.dlx, routing_key=self.dlq)
        queue_unbind = getattr(self.channel, "queue_unbind", None)
        if callable(queue_unbind) and self.dlq != "#":
            queue_unbind(queue=self.dlq, exchange=self.dlx, routing_key="#")

        # 2. Main exchange and durable consumer queue.
        self.channel.exchange_declare(exchange=self.exchange, exchange_type="topic", durable=True)
        self.channel.queue_declare(
            queue=self.queue,
            durable=True,
            arguments={"x-dead-letter-exchange": self.dlx, "x-dead-letter-routing-key": self.dlq},
        )
        for key in self.routing_keys:
            self.channel.queue_bind(queue=self.queue, exchange=self.exchange, routing_key=key)

        # 3. Retry exchange and bounded TTL retry queues dead-lettering exclusively back into self.queue.
        self.channel.exchange_declare(exchange=self.retry_exchange, exchange_type="direct", durable=True)
        self.channel.queue_bind(queue=self.queue, exchange=self.retry_exchange, routing_key=self.queue)
        for idx, delay_ms in enumerate(self.retry_delays_ms, start=1):
            retry_queue = f"{self.queue}.retry.{idx}"
            self.channel.queue_declare(
                queue=retry_queue,
                durable=True,
                arguments={
                    "x-message-ttl": delay_ms,
                    "x-dead-letter-exchange": self.retry_exchange,
                    "x-dead-letter-routing-key": self.queue,
                },
            )
            self.channel.queue_bind(queue=retry_queue, exchange=self.retry_exchange, routing_key=retry_queue)

        confirm_delivery = getattr(self.channel, "confirm_delivery", None)
        if callable(confirm_delivery) and not self._confirms_enabled:
            confirm_delivery()
            self._confirms_enabled = True
        add_return_cb = getattr(self.channel, "add_on_return_callback", None)
        if callable(add_return_cb):
            add_return_cb(self._on_return)

    def _current_retry_count(self, properties: Any) -> int:
        headers = getattr(properties, "headers", None)
        if isinstance(headers, dict):
            raw = headers.get("x-retry-count", 0)
            try:
                return max(0, int(raw))
            except (TypeError, ValueError):
                return 0
        return 0

    def _publish_to_retry_queue(
        self, retry_step: int, properties: Any, body: bytes | str, method_frame: Any = None
    ) -> bool:
        assert self.channel is not None
        basic_publish = getattr(self.channel, "basic_publish", None)
        if not callable(basic_publish):
            return False

        existing_headers = getattr(properties, "headers", None)
        headers: dict[str, Any] = dict(existing_headers) if isinstance(existing_headers, dict) else {}
        headers["x-retry-count"] = retry_step
        # Keep the producer's route for dead-letter inspection; the retry hop replaces the delivered routing key.
        with_original_route(
            headers,
            exchange=getattr(method_frame, "exchange", None),
            routing_key=getattr(method_frame, "routing_key", None),
        )
        retry_props = pika.BasicProperties(
            delivery_mode=2,
            content_type=getattr(properties, "content_type", None) or "application/json",
            message_id=getattr(properties, "message_id", None),
            correlation_id=getattr(properties, "correlation_id", None),
            type=getattr(properties, "type", None),
            headers=headers,
        )
        raw_bytes = body.encode("utf-8") if isinstance(body, str) else body
        retry_queue = f"{self.queue}.retry.{retry_step}"
        self._returned = False
        try:
            confirmed = basic_publish(
                exchange=self.retry_exchange,
                routing_key=retry_queue,
                body=raw_bytes,
                properties=retry_props,
                mandatory=True,
            )
        except Exception:
            logger.exception("occupancy_retry_publish_failed", retry_queue=retry_queue)
            return False
        return confirmed is not False and not self._returned

    def _dead_letter(
        self, channel: Any, method_frame: Any, properties: Any, body: bytes | str, exc: BaseException, retries: int
    ) -> None:
        """Retain a failed delivery in the DLQ with its error context, never losing it (NFR-016).

        On a confirm-mode channel the copy is published to the DLX with diagnostic headers and the original is
        acknowledged only after the broker confirms it. Without confirms, or if that publish fails, the delivery is
        rejected without requeue so the queue's own dead-letter arguments still retain the unchanged message.
        """
        delivery_tag = method_frame.delivery_tag
        if self._confirms_enabled and callable(getattr(channel, "basic_publish", None)):
            headers = failure_headers(
                properties,
                exc=exc,
                queue=self.queue,
                exchange=getattr(method_frame, "exchange", None),
                routing_key=getattr(method_frame, "routing_key", None),
                retries=retries,
                failed_at=self.clock.now(),
            )
            raw = body.encode("utf-8") if isinstance(body, str) else body
            self._returned = False
            published = confirmed_publish(
                channel,
                exchange=self.dlx,
                routing_key=self.dlq,
                body=raw,
                properties=copy_properties(properties, headers, pika.BasicProperties),
            )
            if published and not self._returned:
                channel.basic_ack(delivery_tag=delivery_tag)
                return
            logger.error("occupancy_dead_letter_publish_unconfirmed_rejecting", dlq=self.dlq)
        channel.basic_nack(delivery_tag=delivery_tag, requeue=False)

    def _process_delivery(self, channel: Any, method_frame: Any, properties: Any, body: bytes | str) -> bool:
        """Handle one AMQP delivery with post-commit ack, bounded TTL retry, and DLQ routing."""
        delivery_tag = method_frame.delivery_tag
        close_old_connections()
        try:
            self.message_handler(body)
            channel.basic_ack(delivery_tag=delivery_tag)
            return True
        except PoisonEventError as exc:
            logger.warning(
                "occupancy_poison_message_dead_lettered",
                message_id=getattr(properties, "message_id", None),
                error_type=type(exc).__name__,
            )
            self._dead_letter(channel, method_frame, properties, body, exc, self._current_retry_count(properties))
            return False
        except Exception as exc:
            retry_count = self._current_retry_count(properties)
            if retry_count < len(self.retry_delays_ms):
                next_step = retry_count + 1
                if self._publish_to_retry_queue(next_step, properties, body, method_frame):
                    logger.warning("occupancy_transient_error_scheduled_for_retry", retry_step=next_step)
                    channel.basic_ack(delivery_tag=delivery_tag)
                else:
                    logger.exception("occupancy_retry_transfer_unconfirmed_requeued")
                    channel.basic_nack(delivery_tag=delivery_tag, requeue=True)
            else:
                logger.exception(
                    "occupancy_retries_exhausted_dead_lettered",
                    retries=retry_count,
                    message_id=getattr(properties, "message_id", None),
                    error_type=type(exc).__name__,
                )
                self._dead_letter(channel, method_frame, properties, body, exc, retry_count)
            return False
        finally:
            close_old_connections()

    def drain_available(self, max_messages: int = 100) -> int:
        self.setup_topology()
        assert self.channel is not None
        processed = 0
        inspected = 0
        while inspected < max_messages:
            method_frame, props, body = self.channel.basic_get(queue=self.queue, auto_ack=False)
            if method_frame is None:
                break
            inspected += 1
            if self._process_delivery(self.channel, method_frame, props, body):
                processed += 1
        return processed

    def _on_consume_message(self, channel: Any, method: Any, properties: Any, body: bytes) -> None:
        self._process_delivery(channel, method, properties, body)

    def start_consuming(self) -> None:
        """Run continuous foreground consumption role (conventions.md, tech-stack.md)."""
        self.setup_topology()
        assert self.channel is not None
        basic_qos = getattr(self.channel, "basic_qos", None)
        if callable(basic_qos):
            basic_qos(prefetch_count=10)
        self.channel.basic_consume(queue=self.queue, on_message_callback=self._on_consume_message, auto_ack=False)
        self._is_consuming = True
        logger.info("occupancy_consumer_started", queue=self.queue)
        try:
            self.channel.start_consuming()
        finally:
            self._is_consuming = False

    def stop(self) -> None:
        if self._is_consuming and self.channel is not None and not _is_closed(self.channel):
            stop_consuming = getattr(self.channel, "stop_consuming", None)
            if callable(stop_consuming):
                stop_consuming()
        self._is_consuming = False
        self.close()

    def close(self) -> None:
        if self.channel is not None and not _is_closed(self.channel):
            try:
                self.channel.close()
            except Exception:
                pass
        if self.connection is not None and not _is_closed(self.connection):
            try:
                self.connection.close()
            except Exception:
                pass
