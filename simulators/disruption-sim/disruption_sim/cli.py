"""Command-line interface for running the disruption simulator against core-backend."""

import argparse
import json
import sys
from collections.abc import Sequence

import structlog

from disruption_sim.client import DisruptionScopeInput, DisruptionSimClient
from disruption_sim.config import SimulatorSettings
from disruption_sim.scenarios import run_disruption_lifecycle_scenario


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="disruption-sim",
        description="Simulate disruptions through the core-backend staff API (FR-096).",
    )
    parser.add_argument("--base-url", default=None, help="Core backend base URL (overrides CORE_BACKEND_URL).")
    parser.add_argument("--email", default=None, help="Staff email (overrides DISRUPTION_SIM_STAFF_EMAIL).")
    parser.add_argument("--password", default=None, help="Staff password (overrides DISRUPTION_SIM_STAFF_PASSWORD).")
    parser.add_argument("--correlation-id", default=None, help="Explicit X-Correlation-Id header for all calls.")

    subparsers = parser.add_subparsers(dest="command", required=True)

    scenario = subparsers.add_parser("run-scenario", help="Run create -> update -> extend -> close lifecycle.")
    scenario.add_argument("--line-id", action="append", default=[], dest="line_ids")
    scenario.add_argument("--stop-id", action="append", default=[], dest="stop_ids")
    scenario.add_argument("--trip-id", action="append", default=[], dest="trip_ids")
    scenario.add_argument("--duration-minutes", type=int, default=30)

    create = subparsers.add_parser("create", help="Create a simulated disruption.")
    create.add_argument("--type", default="DELAY", choices=["DELAY", "CANCELLATION", "DIVERSION", "OTHER"])
    create.add_argument("--title", required=True)
    create.add_argument("--description", default="")
    create.add_argument("--delay-minutes", type=int, default=None)
    create.add_argument("--effective-from", default=None)
    create.add_argument("--effective-to", default=None)
    create.add_argument("--line-id", action="append", default=[], dest="line_ids")
    create.add_argument("--stop-id", action="append", default=[], dest="stop_ids")
    create.add_argument("--trip-id", action="append", default=[], dest="trip_ids")

    update = subparsers.add_parser("update", help="Update an existing disruption.")
    update.add_argument("disruption_id")
    update.add_argument("--title", default=None)
    update.add_argument("--description", default=None)
    update.add_argument("--delay-minutes", type=int, default=None)

    extend = subparsers.add_parser("extend", help="Extend an existing disruption end time.")
    extend.add_argument("disruption_id")
    extend.add_argument("--effective-to", required=True)

    close = subparsers.add_parser("close", help="Close an existing disruption.")
    close.add_argument("disruption_id")

    return parser


def main(argv: Sequence[str] | None = None, *, client: DisruptionSimClient | None = None) -> int:
    # Keep JSON output on stdout clean for piping and tests by routing structured logs to stderr.
    structlog.configure(logger_factory=structlog.PrintLoggerFactory(file=sys.stderr))
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    settings = SimulatorSettings()

    base_url = args.base_url or settings.core_backend_url
    email = args.email or settings.disruption_sim_staff_email
    if not email:
        parser.error("Staff email is required (--email or DISRUPTION_SIM_STAFF_EMAIL).")
    password = args.password or settings.resolve_staff_password()

    owned_client = client is None
    active_client = client or DisruptionSimClient(
        base_url,
        timeout=settings.disruption_sim_timeout_seconds,
        correlation_id=args.correlation_id,
    )
    try:
        if args.command == "run-scenario":
            report = run_disruption_lifecycle_scenario(
                active_client,
                email=email,
                password=password,
                line_ids=tuple(args.line_ids),
                stop_ids=tuple(args.stop_ids),
                trip_ids=tuple(args.trip_ids),
                duration_minutes=args.duration_minutes,
            )
            output: object = report.to_dict()
        else:
            active_client.login(email=email, password=password)
            if args.command == "create":
                output = active_client.create_disruption(
                    disruption_type=args.type,
                    title=args.title,
                    description=args.description,
                    delay_minutes=args.delay_minutes,
                    effective_from=args.effective_from,
                    effective_to=args.effective_to,
                    scope=DisruptionScopeInput(
                        line_ids=tuple(args.line_ids),
                        stop_ids=tuple(args.stop_ids),
                        trip_ids=tuple(args.trip_ids),
                    ),
                )
            elif args.command == "update":
                output = active_client.update_disruption(
                    args.disruption_id,
                    title=args.title,
                    description=args.description,
                    delay_minutes=args.delay_minutes,
                )
            elif args.command == "extend":
                output = active_client.extend_disruption(args.disruption_id, effective_to=args.effective_to)
            else:
                output = active_client.close_disruption(args.disruption_id)
    finally:
        if owned_client:
            active_client.close()

    sys.stdout.write(f"{json.dumps(output, indent=2)}\n")
    return 0
