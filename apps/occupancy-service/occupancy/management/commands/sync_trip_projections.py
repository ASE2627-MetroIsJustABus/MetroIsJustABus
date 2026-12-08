"""Sync dated scheduled trip projections from core-backend into occupancy-service (FR-050)."""

import signal
import threading
from datetime import date
from typing import Any  # Any: Django BaseCommand.handle options are untyped dicts

import structlog
from django.core.management.base import BaseCommand, CommandParser

from occupancy import services
from occupancy.exceptions import CoreDependencyUnavailableError

logger = structlog.get_logger(__name__)


class Command(BaseCommand):
    help = "Ingest dated scheduled trip projections from core-backend (--once or continuous periodic sync)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--service-date", type=str, default=None, help="ISO service date (YYYY-MM-DD).")
        parser.add_argument("--once", action="store_true", help="Run a single sync pass and exit.")
        parser.add_argument(
            "--interval-seconds",
            type=float,
            default=300.0,
            help="Polling interval in seconds when running continuously (default: 300).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        explicit_date = date.fromisoformat(options["service_date"]) if options.get("service_date") else None
        run_once = bool(options.get("once"))
        interval = max(1.0, float(options.get("interval_seconds", 300.0)))

        if run_once:
            synced = services.ingest_core_schedules_for_date(service_date=explicit_date)
            self.stdout.write(f"Synced {len(synced)} trip projection(s).")
            return

        stop_event = threading.Event()

        def _request_stop(_signum: int, _frame: Any) -> None:
            stop_event.set()

        signal.signal(signal.SIGINT, _request_stop)
        signal.signal(signal.SIGTERM, _request_stop)

        while not stop_event.is_set():
            try:
                synced = services.ingest_core_schedules_for_date(service_date=explicit_date)
                logger.info("occupancy_trip_projections_synced", count=len(synced))
            except CoreDependencyUnavailableError:
                logger.warning("occupancy_core_schedule_sync_unavailable")
            stop_event.wait(timeout=interval)
