"""NFR-095 / NFR-081 (MET-143): fail unless every JUnit report ran tests with no failure, error or skip.

    python3 scripts/ci/junit_gate.py <report.xml> [...]

A skipped integration test means a real dependency was missing, so it is not passing integration evidence.
"""

import sys
import xml.etree.ElementTree as ET  # nosec B405: parses JUnit reports written by this job's own pytest runs
from pathlib import Path

KEYS = ("tests", "failures", "errors", "skipped")


def counts(report: Path) -> dict[str, int]:
    root = ET.parse(report).getroot()  # nosec B314: same trusted, job-local input as above
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    return {key: sum(int(suite.get(key, 0)) for suite in suites) for key in KEYS}


def passed(result: dict[str, int]) -> bool:
    return result["tests"] > 0 and result["failures"] == result["errors"] == result["skipped"] == 0


def main(paths: list[str]) -> int:
    if not paths:
        print("FAIL no JUnit report given")
        return 1
    ok = True
    for name in sorted(paths):
        report = Path(name)
        if not report.is_file():
            print(f"FAIL {report.stem}: report missing")
            ok = False
            continue
        result = counts(report)
        ok &= passed(result)
        summary = ", ".join(f"{key} {value}" for key, value in result.items())
        print(f"{'ok  ' if passed(result) else 'FAIL'} {report.stem}: {summary}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
