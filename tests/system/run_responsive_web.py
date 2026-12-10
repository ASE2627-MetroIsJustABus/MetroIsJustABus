# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5", "pillow>=11"]
# ///
"""NFR-060 / MET-121: run the passenger web browser/viewport matrix on the MET-83 stack.

Reuses run_distributed_architecture.demonstrate() unchanged: it builds the images from an allowlisted snapshot of the
working tree, starts the stack, runs the NFR-001 browser purchase, and then calls `on_stack`, which runs
`npm run test:responsive` (apps/web/playwright.config.ts: desktop-chromium, tablet-chromium, mobile-chromium,
mobile-webkit) in the same browser image against the same web container, before teardown.

Writes to --out: summary.json (flow x project), checks.json (per page and project), one compressed PNG per page and
project. The stack evidence of the NFR-001 run goes to --stack-evidence (a new path, outside the repository).

    uv run tests/system/run_responsive_web.py --out docs/testing/nfr-060-responsive --stack-evidence <tmp>/met83.json
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any  # Any: Playwright JSON report

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_distributed_architecture import demonstrate  # noqa: E402

PROJECTS = ("desktop-chromium", "tablet-chromium", "mobile-chromium", "mobile-webkit")
FLOWS = {"account": "NFR-060 account", "purchase": "NFR-060 purchase", "notifications": "NFR-060 notifications"}


def summarise(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Flow x project -> status, duration and the first line of any error, from Playwright's JSON reporter."""
    table: dict[str, dict[str, Any]] = {flow: {} for flow in FLOWS}

    def walk(suite: dict[str, Any]) -> None:
        for spec in suite.get("specs", []):
            flow = next((f for f, prefix in FLOWS.items() if spec["title"].startswith(prefix)), None)
            for case in spec.get("tests", []):
                result = (case.get("results") or [{}])[-1]
                error = (result.get("error") or {}).get("message", "")
                if flow:
                    table[flow][case["projectName"]] = {
                        "status": result.get("status", "not run"),
                        "seconds": round(result.get("duration", 0) / 1000, 1),
                        "error": error.splitlines()[0][:240] if error else None,
                    }
        for child in suite.get("suites", []):
            walk(child)

    for suite in report.get("suites", []):
        walk(suite)
    return table


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stack-evidence", type=Path, required=True)
    args = parser.parse_args()
    outcome: dict[str, Any] = {}

    def on_stack(project: str, dc: Any) -> None:
        raw = Path(tempfile.mkdtemp(prefix="nfr060-"))
        raw.chmod(0o777)
        try:
            log = dc(
                "run",
                "--rm",
                "-T",
                "-v",
                f"{raw.as_posix()}:/responsive",
                "-e",
                "RESPONSIVE_OUT=/responsive",
                "-e",
                "PLAYWRIGHT_JSON_OUTPUT_NAME=/responsive/results.json",
                "browser",
                "npm",
                "run",
                "test:responsive",
                "--",
                "--reporter=list,json",
                check=False,
                timeout=1800,
            )
            report = json.loads((raw / "results.json").read_text(encoding="utf-8"))
            outcome["summary"] = summarise(report)
            outcome["stats"] = report.get("stats", {})
            outcome["log_tail"] = log.splitlines()[-40:]
            from PIL import Image

            args.out.mkdir(parents=True, exist_ok=True)
            checks = []
            for page in sorted(raw.glob("*.json")):
                if page.name != "results.json":
                    checks.append(
                        {"project": page.stem.rsplit("-", 1)[0], **json.loads(page.read_text(encoding="utf-8"))}
                    )
            (args.out / "checks.json").write_text(json.dumps(checks, indent=2) + "\n", encoding="utf-8")
            for png in sorted(raw.glob("*.png")):
                # Small evidence: at most 800 px wide, 24-colour palette without dithering (flat UI colours).
                image = Image.open(png).convert("RGB")
                if image.width > 800:
                    image = image.resize((800, round(image.height * 800 / image.width)), Image.Resampling.LANCZOS)
                image.quantize(colors=24, dither=Image.Dither.NONE).save(args.out / png.name, optimize=True)
        finally:
            shutil.rmtree(raw, ignore_errors=True)

    try:
        demonstrate(args.stack_evidence.resolve(), on_stack=on_stack)
    except Exception as exc:  # noqa: BLE001 - recorded in summary.json, then the run fails
        outcome["error"] = f"{type(exc).__name__}: {str(exc)[:2000]}"
        print(f"[ERROR] {outcome['error']}", file=sys.stderr)
    stats = outcome.get("stats", {})
    summary = {
        "requirement": "NFR-060",
        "ticket": "MET-121",
        "environment": "MET-83 disposable Docker Compose stack; Playwright browser image; NOT shared dev",
        "projects": list(PROJECTS),
        "result": "pass"
        if stats and not stats.get("unexpected") and not stats.get("flaky") and "error" not in outcome
        else "fail",
        "error": outcome.get("error"),
        "stats": stats,
        "flows": outcome.get("summary", {}),
        "log_tail": outcome.get("log_tail", []),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"NFR-060 {summary['result']}: {json.dumps(stats)}")
    return 0 if summary["result"] == "pass" else 1


if __name__ == "__main__":
    if not sys.flags.utf8_mode:
        # Playwright prints non-ASCII marks; on Windows the default console code page cannot decode them.
        raise SystemExit(subprocess.run((sys.executable, "-X", "utf8", *sys.argv), check=False).returncode)
    raise SystemExit(main())
