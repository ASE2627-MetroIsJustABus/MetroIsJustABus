"""Django management command to run the NFR-041 validation latency benchmark."""

import json
from typing import Any

from django.core.management.base import BaseCommand

from tickets.benchmarks import ValidationLoadProfile, run_validation_latency_benchmark


class Command(BaseCommand):
    """Run the reproducible validation latency benchmark and report p95 and correctness (NFR-041)."""

    help = "Measure validation API p95 latency and correctness against the team-confirmed 1s target (NFR-041)."

    def add_arguments(self, parser: Any) -> None:
        """Register CLI flags for request count, p95 target, seed, and JSON output."""
        parser.add_argument(
            "--requests",
            type=int,
            default=100,
            help="Total number of validation requests in the 80/10/10 workload (default: 100).",
        )
        parser.add_argument(
            "--target",
            type=float,
            default=1.0,
            help="Team-confirmed p95 latency target in seconds (default: 1.0).",
        )
        parser.add_argument(
            "--seed",
            type=int,
            default=163,
            help="Random seed for deterministic workload ordering (default: 163).",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable JSON instead of human-readable summary text.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Execute the validation latency benchmark and write results to stdout."""
        profile = ValidationLoadProfile(
            total_requests=int(options["requests"]),
            target_p95_seconds=float(options["target"]),
            seed=int(options["seed"]),
        )
        result = run_validation_latency_benchmark(profile)

        if options["json"]:
            self.stdout.write(json.dumps(result.to_dict(), indent=2))
            return

        self.stdout.write(result.summary())
        if result.meets_p95_target and result.correctness_passed:
            self.stdout.write(
                self.style.SUCCESS(
                    f"PASSED: p95 ({result.p95_ms:.2f} ms) < {profile.target_p95_seconds:.2f}s ({result.target_status}) "
                    "and correctness checks passed."
                )
            )
        else:
            self.stdout.write(self.style.ERROR("FAILED: latency target or correctness checks did not pass."))
