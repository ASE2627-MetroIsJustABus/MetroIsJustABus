"""Guarded native DATA-01 fixtures; only this service's installed models are used."""

import json
from pathlib import Path
from typing import Any  # Any: Django management options and fixture observation JSON

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from metro_common.testdata import fixture_snapshot, require_target, seed_fixture

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/data01-v1.json"


class Command(BaseCommand):
    help = "Seed/inspect the versioned DATA-01 dataset on an explicitly disposable test target"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--target", required=True)
        parser.add_argument("--action", choices=("seed", "inspect", "mutate", "flow"), default="seed")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            require_target(options["target"], settings.DATA01_TARGET)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        action = options["action"]
        if action == "seed":
            result = seed_fixture(
                FIXTURE,
                target=options["target"],
                configured=settings.DATA01_TARGET,
                password=getattr(settings, "DATA01_PASSWORD", None),
            )
        elif action == "inspect":
            from subscriptions.data01 import inspect_dataset

            result = {"snapshot": fixture_snapshot(FIXTURE), "observations": inspect_dataset()}
        else:
            from subscriptions.data01 import run_action

            result = run_action(action)
        self.stdout.write("DATA01_JSON=" + json.dumps(result))
