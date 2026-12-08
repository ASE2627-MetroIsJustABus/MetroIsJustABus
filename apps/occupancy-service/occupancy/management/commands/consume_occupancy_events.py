"""Foreground AMQP consumer role for occupancy-service (FR-051, FR-055, tech-stack.md)."""

import signal
import threading
from typing import Any  # Any: Django BaseCommand.handle signature uses heterogeneous options

import structlog
from django.core.management.base import BaseCommand, CommandParser

from occupancy.events.consumer import OccupancyEventConsumer

logger = structlog.get_logger(__name__)


class Command(BaseCommand):
    help = "Run the continuous occupancy-service RabbitMQ event consumer role (or drain once with --once)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--once", action="store_true", help="Drain currently queued messages once and exit.")
        parser.add_argument("--max-messages", type=int, default=100, help="Batch limit when --once is used.")
        parser.add_argument(
            "--reconnect-delay",
            type=float,
            default=2.0,
            help="Seconds to wait before reconnecting after a broker connection error.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if options.get("once"):
            consumer = OccupancyEventConsumer()
            try:
                count = consumer.drain_available(max_messages=int(options["max_messages"]))
                self.stdout.write(f"Processed {count} event(s).")
            finally:
                consumer.close()
            return

        stop_event = threading.Event()
        active_holder: list[OccupancyEventConsumer] = []

        def _request_stop(_signum: int, _frame: Any) -> None:
            stop_event.set()
            if active_holder:
                active_holder[0].stop()

        signal.signal(signal.SIGINT, _request_stop)
        signal.signal(signal.SIGTERM, _request_stop)

        reconnect_delay = max(0.1, float(options.get("reconnect_delay", 2.0)))
        while not stop_event.is_set():
            consumer = OccupancyEventConsumer()
            active_holder[:] = [consumer]
            try:
                consumer.start_consuming()
            except Exception:
                if stop_event.is_set():
                    break
                logger.exception("occupancy_consumer_connection_lost_retrying")
                stop_event.wait(timeout=reconnect_delay)
            finally:
                consumer.close()
