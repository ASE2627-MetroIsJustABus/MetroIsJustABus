"""Recompute historical stop/line demand weights from attributed boarding history (FR-051, A-03 §2.3)."""

from datetime import datetime
from typing import Any  # Any: Django BaseCommand.handle options are untyped dicts

from django.core.management.base import BaseCommand, CommandParser

from occupancy import services


class Command(BaseCommand):
    help = "Refresh HistoricalDemandWeight buckets from recorded BoardingAttribution rows."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--since", type=str, default=None, help="Optional ISO-8601 UTC start timestamp.")
        parser.add_argument("--until", type=str, default=None, help="Optional ISO-8601 UTC end timestamp.")

    def handle(self, *args: Any, **options: Any) -> None:
        since = datetime.fromisoformat(options["since"]) if options.get("since") else None
        until = datetime.fromisoformat(options["until"]) if options.get("until") else None
        count = services.refresh_historical_demand_weights(since=since, until=until)
        self.stdout.write(f"Updated {count} historical demand weight bucket(s).")
