"""Django management command that completes PENDING purchases (design §6.3, OQ-02 resolved 2026-12-07)."""

import signal
import threading
from typing import Any  # Any: Django BaseCommand parser/options and signal frame

from django.conf import settings
from django.core.management.base import BaseCommand

from purchases.clients import get_payment_client
from purchases.services import reconcile_due_purchases


class Command(BaseCommand):
    """Replay the payment of due PENDING purchases with the same key and finalize them."""

    help = "Reconcile PENDING ticketing purchases with payment-sim (FR-033, NFR-015)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--once",
            action="store_true",
            help="Reconcile one batch of due purchases and exit.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=None,
            help="Maximum number of due purchases claimed per pass (default: PURCHASE_RECONCILE_BATCH_SIZE).",
        )
        parser.add_argument(
            "--poll-interval",
            type=float,
            default=None,
            help="Seconds to wait when nothing is due (default: PURCHASE_RECONCILE_POLL_INTERVAL_SECONDS).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        batch_size = int(options.get("batch_size") or settings.PURCHASE_RECONCILE_BATCH_SIZE)
        poll_interval = float(options.get("poll_interval") or settings.PURCHASE_RECONCILE_POLL_INTERVAL_SECONDS)
        payment_client = get_payment_client()

        if options.get("once"):
            result = reconcile_due_purchases(payment_client=payment_client, batch_size=batch_size)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Purchase reconciliation complete: claimed={result.claimed}, completed={result.completed}, "
                    f"failed={result.failed}, pending={result.pending}."
                )
            )
            return

        stop_event = threading.Event()

        def _stop(_signum: int, _frame: Any) -> None:
            stop_event.set()

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)

        self.stdout.write("Starting ticketing-service purchase reconciler...")
        while not stop_event.is_set():
            result = reconcile_due_purchases(payment_client=payment_client, batch_size=batch_size)
            # Purchases that stay PENDING were rescheduled into the future, so an idle wait is enough.
            if result.claimed == 0:
                stop_event.wait(timeout=poll_interval)
        self.stdout.write(self.style.SUCCESS("Purchase reconciler stopped cleanly."))
