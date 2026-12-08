# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-055 / MET-118: passive OWASP ZAP baseline scan of the disposable MET-83 stack.

Reuses run_distributed_architecture.demonstrate() to build, start and tear down the stack, and runs
zap-baseline.py from a digest-pinned image on the stack's network through the web app's same-origin
proxy (nginx sets Host: localhost, which the APIs accept). Reports are written to --report-dir.

    uv run tests/system/zap_baseline.py --report-dir docs/testing/nfr-055-zap
"""

import argparse
import subprocess
from pathlib import Path

from run_distributed_architecture import demonstrate, require

ZAP_IMAGE = "zaproxy/zap-stable@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c"
TARGETS = {
    "web": "http://web:8080/",
    "core-api": "http://web:8080/api/core/v1/lines",
    "ticketing-api": "http://web:8080/api/ticketing/v1/ticket-types",
    "notification-api": "http://web:8080/api/notifications/v1/inbox",
}


def scan(report_dir: Path, project: str) -> None:
    """Run one passive baseline per target; exit codes 0-2 are results (pass/warn/fail), 3 is a ZAP error."""
    for name, url in TARGETS.items():
        result = subprocess.run(
            (
                "docker", "run", "--rm", "--network", f"{project}_default",
                "-v", f"{report_dir.as_posix()}:/zap/wrk:rw",
                ZAP_IMAGE, "zap-baseline.py", "-t", url, "-m", "1",
                "-J", f"zap-{name}.json", "-r", f"zap-{name}.html", "-w", f"zap-{name}.md",
            ),
            capture_output=True,
            text=True,
            timeout=900,
        )  # fmt: skip
        print(f"ZAP baseline {name}: exit {result.returncode}", flush=True)
        require(result.returncode in (0, 1, 2), f"ZAP baseline for {name} errored:\n{result.stdout[-3000:]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", required=True, type=Path)
    report_dir = parser.parse_args().report_dir.resolve()
    report_dir.mkdir(parents=True, exist_ok=True)
    demonstrate(report_dir / "stack-evidence.json", after=lambda project: scan(report_dir, project))
