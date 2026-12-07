"""Django management command to publish PENDING outbox events to RabbitMQ."""

import signal
import threading
from typing import Any  # Any: Django BaseCommand parser/options and signal frame

from django.core.management.base import BaseCommand

from outbox.publisher import OutboxPublisher


class Command(BaseCommand):
    """Relay PENDING outbox_event records to RabbitMQ exchange metro.events."""

    help = "Publish PENDING ticketing-service outbox events to RabbitMQ (FR-036, NFR-015)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--once",
            action="store_true",
            help="Publish one batch of pending events and exit.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=100,
            help="Maximum number of pending events per publish pass.",
        )
        parser.add_argument(
            "--poll-interval",
            type=float,
            default=1.0,
            help="Seconds to wait between passes in continuous mode.",
        )
        parser.add_argument(
            "--exchange",
            type=str,
            default=None,
            help="Override RabbitMQ topic exchange name.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        batch_size = int(options.get("batch_size") or 100)
        poll_interval = float(options.get("poll_interval") or 1.0)
        exchange = options.get("exchange")
        publisher = OutboxPublisher(exchange=exchange) if exchange else OutboxPublisher()

        if options.get("once"):
            try:
                result = publisher.publish_pending(batch_size=batch_size)
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Outbox publish complete: published={result.published}, failed={result.failed}."
                    )
                )
            finally:
                publisher.close()
            return

        stop_event = threading.Event()

        def _stop(_signum: int, _frame: Any) -> None:
            stop_event.set()

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)

        self.stdout.write("Starting ticketing-service outbox publisher...")
        try:
            while not stop_event.is_set():
                result = publisher.publish_pending(batch_size=batch_size)
                # Failed pending rows must not cause a tight publish/retry loop.
                if result.published == 0 or result.failed:
                    stop_event.wait(timeout=poll_interval)
        finally:
            publisher.close()
            self.stdout.write(self.style.SUCCESS("Outbox publisher stopped cleanly."))
