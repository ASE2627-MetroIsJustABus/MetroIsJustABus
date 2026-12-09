"""Full-system pipeline gate (NFR-090), run by the `pipeline-gate` job of .github/workflows/ci.yml.

Reads the results of the jobs it needs from NEEDS (`toJSON(needs)`) and the triggering event from EVENT_NAME.
Passes only when every job succeeded. The one allowed `skipped` is a pull-request-only job outside a pull request.
Standard library only, so the job needs no install step.
"""

import json
import os
import sys
from typing import Any

# Jobs that run on pull requests only (`if: github.event_name == 'pull_request'` in ci.yml).
PR_ONLY_JOBS = frozenset({"commit-trailers"})


def problems(needs: dict[str, dict[str, Any]], event_name: str) -> list[str]:
    """Return one 'job: result' line per job that blocks the pipeline; empty when it may proceed."""
    if not needs:
        return ["no jobs to check"]
    found = []
    for name in sorted(needs):
        result = needs[name].get("result")
        if result == "success":
            continue
        if result == "skipped" and name in PR_ONLY_JOBS and event_name != "pull_request":
            continue
        found.append(f"{name}: {result}")
    return found


def main() -> int:
    needs = json.loads(os.environ.get("NEEDS") or "{}")
    event_name = os.environ.get("EVENT_NAME", "")
    blocking = problems(needs, event_name)
    for name in sorted(needs):
        print(f"{name}: {needs[name].get('result')}")
    if blocking:
        print("::error title=Full-system pipeline gate::Blocked by " + ", ".join(blocking))
        return 1
    print(f"All {len(needs)} jobs passed; the complete system was built and tested.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
