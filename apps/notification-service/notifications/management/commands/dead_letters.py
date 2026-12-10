"""Inspect and replay notification-service dead-lettered events (NFR-016).

Operator procedure: docs/operations/runbook.md#deadletterretained.
"""

import json
from typing import Any  # Any: Django BaseCommand.handle signature uses heterogeneous options

import pika
import structlog
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone
from metro_common.dead_letter import DeadLetterQueue

from notifications.events.consumer import NotificationEventConsumer

logger = structlog.get_logger(__name__)


class Command(BaseCommand):
    help = (
        "List the events retained in notification-service's dead-letter queue without removing them, or replay "
        "selected ones into its consumer queue with a fresh retry budget."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--queue", default=None, help="Consumer queue override; its dead-letter queue is '<queue>.dlq'."
        )
        sub = parser.add_subparsers(dest="action", required=True)
        listing = sub.add_parser("list", help="Show retained events and their failure context; nothing is removed.")
        listing.add_argument("--limit", type=int, default=50, help="Most messages to inspect (default 50).")
        listing.add_argument(
            "--show-payload", action="store_true", help="Include each message body (may hold passenger data)."
        )
        replay = sub.add_parser("replay", help="Move selected events back to the consumer queue.")
        selector = replay.add_mutually_exclusive_group(required=True)
        selector.add_argument(
            "--event-id", action="append", dest="event_ids", default=[], help="eventId or AMQP message id; repeatable."
        )
        selector.add_argument("--all", action="store_true", dest="replay_all", help="Replay every inspected message.")
        replay.add_argument("--limit", type=int, default=50, help="Most messages to inspect (default 50).")

    def handle(self, *args: Any, **options: Any) -> None:
        limit = int(options["limit"])
        if limit < 1:
            raise CommandError("--limit must be at least 1")
        queue = options.get("queue")
        consumer = NotificationEventConsumer(queue=queue, dlq=f"{queue}.dlq") if queue else NotificationEventConsumer()
        try:
            consumer.connect()
            assert consumer.channel is not None
            # Passive declares change nothing on the broker; they fail if the consumer topology is missing.
            for name in (consumer.dlq, consumer.queue):
                try:
                    consumer.channel.queue_declare(queue=name, passive=True)
                except pika.exceptions.ChannelClosedByBroker as exc:
                    raise CommandError(f"Queue {name} does not exist; start the consumer once to declare it.") from exc
            dlq = DeadLetterQueue(
                consumer.channel, consumer.dlq, properties_factory=pika.BasicProperties, clock=timezone.now
            )
            if options["action"] == "list":
                entries = dlq.inspect(limit=limit)
                for entry in entries:
                    self.stdout.write(json.dumps(entry.to_dict(include_payload=bool(options["show_payload"]))))
                self.stderr.write(f"{len(entries)} message(s) inspected in {consumer.dlq}; none removed.")
                return
            result = dlq.replay(
                consumer.queue, keys=options["event_ids"], replay_all=bool(options["replay_all"]), limit=limit
            )
            for entry in result.replayed:
                logger.info("notification_dead_letter_replayed", event_id=entry.event_id, message_id=entry.message_id)
                self.stdout.write(json.dumps({"replayed": entry.to_dict()}))
            for entry in result.failed:
                logger.error("notification_dead_letter_replay_unconfirmed", event_id=entry.event_id)
                self.stdout.write(json.dumps({"failed": entry.to_dict()}))
            self.stderr.write(
                f"{len(result.replayed)} replayed to {consumer.queue}, {len(result.failed)} failed and kept, "
                f"{result.kept} not selected and kept in {consumer.dlq}."
            )
            if result.failed:
                raise CommandError("Some messages could not be replayed; they remain in the dead-letter queue.")
        finally:
            consumer.stop()
