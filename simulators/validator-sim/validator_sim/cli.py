"""Command-line interface for running the fixed entrance validator simulator."""

import argparse
import json
import sys
from collections.abc import Sequence

import structlog

from validator_sim.client import ValidatorSimClient
from validator_sim.config import ValidatorSimulatorSettings
from validator_sim.scenarios import run_entrance_validation_scenario


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser for validator-sim."""
    parser = argparse.ArgumentParser(
        prog="validator-sim",
        description="Simulate a fixed entrance validator calling ticketing-service (FR-040, A-05, A-13).",
    )
    parser.add_argument("--base-url", default=None, help="Ticketing service base URL.")
    parser.add_argument("--token", default=None, help="Validator device bearer token.")
    parser.add_argument("--correlation-id", default=None, help="Explicit X-Correlation-Id header.")

    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_cmd = subparsers.add_parser("validate", help="Send a single entrance validation request.")
    validate_cmd.add_argument("--ticket-id", required=True)
    validate_cmd.add_argument("--validator-id", required=True)
    validate_cmd.add_argument("--used-at", default=None)

    scenario_cmd = subparsers.add_parser(
        "run-scenario", help="Run valid, unknown-ticket, and unknown-validator checks."
    )
    scenario_cmd.add_argument("--ticket-id", required=True)
    scenario_cmd.add_argument("--validator-id", required=True)

    return parser


def resolve_token(
    args: argparse.Namespace, settings: ValidatorSimulatorSettings, parser: argparse.ArgumentParser
) -> str:
    """Resolve the validator bearer token or fail with a clear CLI error."""
    token = args.token or settings.resolve_token()
    if not token:
        parser.error("Validator token is required (--token, VALIDATOR_SIM_TOKEN, or VALIDATOR_SIM_TOKEN_FILE).")
    return str(token)


def main(argv: Sequence[str] | None = None, *, client: ValidatorSimClient | None = None) -> int:
    """Run the validator simulator CLI and write JSON output to stdout."""
    structlog.configure(logger_factory=structlog.PrintLoggerFactory(file=sys.stderr))
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    settings = ValidatorSimulatorSettings()

    base_url = args.base_url or settings.ticketing_service_url
    token = resolve_token(args, settings, parser) if client is None else (args.token or "injected-client")

    owned_client = client is None
    active_client = client or ValidatorSimClient(
        base_url,
        token=token,
        timeout=settings.validator_sim_timeout_seconds,
        correlation_id=args.correlation_id,
    )
    try:
        if args.command == "run-scenario":
            output: object = run_entrance_validation_scenario(
                active_client,
                ticket_id=args.ticket_id,
                validator_id=args.validator_id,
            ).to_dict()
        else:
            output = active_client.validate_ticket(
                ticket_id=args.ticket_id,
                validator_id=args.validator_id,
                used_at=args.used_at,
            )
    finally:
        if owned_client:
            active_client.close()

    sys.stdout.write(f"{json.dumps(output, indent=2)}\n")
    return 0
