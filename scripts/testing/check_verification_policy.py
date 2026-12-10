"""Modular NFR-086 coverage threshold and verification policy checker."""

from __future__ import annotations

import argparse
import configparser
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
POLICY_REL = Path("docs/testing/nfr-086-policy.json")
COVERAGERC_REL = Path(".coveragerc")
WORKFLOW_REL = Path(".github/workflows/ci.yml")

PYTHON_TEST_JOBS = (
    "test-metro-common",
    "test-disruption-sim",
    "test-validator-sim",
    "test-payment-sim",
    "test-ticketing",
    "test-core",
    "test-notification",
    "test-occupancy",
)
REQ_ID_RE = re.compile(r"^(?:FR|NFR)-\d{3}$|^A-\d{2}$")


@dataclass(frozen=True)
class PolicyReport:
    """Result of evaluating NFR-086 policy configuration and CI enforcement."""

    passed: bool
    min_line_coverage_percent: int | None
    techniques_count: int
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the policy report to a JSON-compatible dictionary."""
        return {
            "passed": self.passed,
            "min_line_coverage_percent": self.min_line_coverage_percent,
            "techniques_count": self.techniques_count,
            "errors": self.errors,
        }


def load_policy(policy_path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Load and parse the JSON verification policy file."""
    if not policy_path.is_file():
        return None, [f"missing policy file: {policy_path}"]
    try:
        data = json.loads(policy_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return None, [f"invalid JSON in {policy_path}: {exc}"]
    if not isinstance(data, dict):
        return None, [f"policy root in {policy_path} must be a JSON object"]
    return data, []


def validate_policy_metadata(policy: dict[str, Any]) -> tuple[int | None, list[str]]:
    """Validate threshold settings and brief-honesty metadata in the policy."""
    errors: list[str] = []
    if policy.get("requirement") != "NFR-086":
        errors.append("policy requirement must be 'NFR-086'")
    if policy.get("issue") != "MET-135":
        errors.append("policy issue must be 'MET-135'")
    if policy.get("course_brief_imposed") is not False:
        errors.append("course_brief_imposed must be false (brief fixes no coverage percentage)")
    if policy.get("target_status") != "provisional":
        errors.append("target_status must be 'provisional'")
    rationale = policy.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        errors.append("policy rationale must be a non-empty string")

    threshold = policy.get("min_line_coverage_percent")
    if isinstance(threshold, bool) or not isinstance(threshold, int) or not 1 <= threshold <= 100:
        errors.append("min_line_coverage_percent must be an integer between 1 and 100")
        return None, errors
    return threshold, errors


def validate_techniques(policy: dict[str, Any], root: Path) -> tuple[int, list[str]]:
    """Validate mapped additional verification techniques and repository entrypoints."""
    techniques = policy.get("additional_verification_techniques")
    if not isinstance(techniques, list) or not techniques:
        return 0, ["additional_verification_techniques must be a non-empty list"]

    errors: list[str] = []
    for idx, entry in enumerate(techniques):
        if not isinstance(entry, dict):
            errors.append(f"technique[{idx}] must be an object")
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"technique[{idx}] missing non-empty name")
        reqs = entry.get("requirements")
        if not isinstance(reqs, list) or not reqs or not all(isinstance(r, str) and REQ_ID_RE.match(r) for r in reqs):
            errors.append(f"technique[{idx}] ({name or 'unnamed'}) must map valid requirement IDs")
        rationale = entry.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            errors.append(f"technique[{idx}] ({name or 'unnamed'}) missing rationale")
        entrypoint = entry.get("entrypoint")
        if not isinstance(entrypoint, str) or not entrypoint.strip():
            errors.append(f"technique[{idx}] ({name or 'unnamed'}) missing entrypoint")
        elif not (root / entrypoint).exists():
            errors.append(f"technique[{idx}] ({name or 'unnamed'}) entrypoint not found: {entrypoint}")
    return len(techniques), errors


def validate_coveragerc(coveragerc_path: Path) -> list[str]:
    """Validate that .coveragerc exists and excludes tests and migrations."""
    if not coveragerc_path.is_file():
        return [f"missing coverage config: {coveragerc_path}"]
    parser = configparser.ConfigParser()
    parser.read(coveragerc_path, encoding="utf-8")
    if not parser.has_section("run"):
        return [".coveragerc must define a [run] section"]
    omit_raw = parser.get("run", "omit", fallback="")
    omit_lines = {line.strip() for line in omit_raw.splitlines() if line.strip()}
    missing = [pattern for pattern in ("*/tests/*", "*/migrations/*") if pattern not in omit_lines]
    return [f".coveragerc [run].omit missing {pattern}" for pattern in missing]


def extract_ci_job_blocks(workflow_text: str) -> dict[str, str]:
    """Extract top-level job blocks from .github/workflows/ci.yml using stdlib parsing."""
    lines = workflow_text.splitlines()
    jobs_start = next((i + 1 for i, line in enumerate(lines) if line.strip() == "jobs:"), None)
    if jobs_start is None:
        return {}

    blocks: dict[str, list[str]] = {}
    current_job: str | None = None
    job_header_re = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
    for line in lines[jobs_start:]:
        if line and not line.startswith(" ") and not line.startswith("#"):
            break
        match = job_header_re.match(line)
        if match:
            current_job = match.group(1)
            blocks[current_job] = [line]
        elif current_job is not None:
            blocks[current_job].append(line)
    return {name: "\n".join(body) for name, body in blocks.items()}


def _job_needs_contains(job_block: str, target: str) -> bool:
    """Return True if a CI job block declares `target` in its `needs` list."""
    needs_match = re.search(r"^    needs:\s*(?:\[(.*?)\]|(?:\n(?:      -\s*[^\n]+\n?)+))", job_block, re.MULTILINE)
    if not needs_match:
        return False
    return bool(re.search(rf"\b{re.escape(target)}\b", needs_match.group(0)))


def validate_ci_enforcement(workflow_path: Path, threshold: int) -> list[str]:
    """Validate that CI enforces the coverage threshold and runs the policy gate."""
    if not workflow_path.is_file():
        return [f"missing workflow file: {workflow_path}"]
    blocks = extract_ci_job_blocks(workflow_path.read_text(encoding="utf-8"))
    if not blocks:
        return [f"no jobs found in {workflow_path}"]

    errors: list[str] = []
    expected_flag = f"--cov-fail-under={threshold}"
    for job_name in PYTHON_TEST_JOBS:
        block = blocks.get(job_name)
        if block is None:
            errors.append(f"CI job '{job_name}' missing from {workflow_path.name}")
            continue
        if expected_flag not in block:
            errors.append(f"CI job '{job_name}' missing {expected_flag}")
        if "--cov-config=../../.coveragerc" not in block:
            errors.append(f"CI job '{job_name}' missing --cov-config=../../.coveragerc")

    policy_block = blocks.get("verification-policy")
    if policy_block is None:
        errors.append("CI job 'verification-policy' missing from workflow")
    else:
        if "scripts.testing.check_verification_policy" not in policy_block:
            errors.append("CI job 'verification-policy' does not run scripts.testing.check_verification_policy")
        if "tests/testing/test_verification_policy.py" not in policy_block:
            errors.append("CI job 'verification-policy' does not run tests/testing/test_verification_policy.py")

    for gate_job in ("build-images", "pipeline-gate"):
        gate_block = blocks.get(gate_job)
        if gate_block is None or not _job_needs_contains(gate_block, "verification-policy"):
            errors.append(f"CI job '{gate_job}' must list verification-policy in needs")

    return errors


def evaluate_policy(root: Path = ROOT) -> PolicyReport:
    """Run all NFR-086 verification policy checks against the repository at `root`."""
    policy, load_errors = load_policy(root / POLICY_REL)
    if policy is None:
        return PolicyReport(passed=False, min_line_coverage_percent=None, techniques_count=0, errors=load_errors)

    threshold, meta_errors = validate_policy_metadata(policy)
    techniques_count, tech_errors = validate_techniques(policy, root)
    cov_errors = validate_coveragerc(root / COVERAGERC_REL)
    ci_errors = validate_ci_enforcement(root / WORKFLOW_REL, threshold) if threshold is not None else []

    errors = [*meta_errors, *tech_errors, *cov_errors, *ci_errors]
    return PolicyReport(
        passed=not errors,
        min_line_coverage_percent=threshold,
        techniques_count=techniques_count,
        errors=errors,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for NFR-086 policy verification."""
    parser = argparse.ArgumentParser(description="Verify NFR-086 coverage threshold and verification policy.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if policy checks fail.")
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root directory.")
    args = parser.parse_args(argv)

    report = evaluate_policy(args.root)
    print(json.dumps(report.to_dict(), indent=2))
    if args.check and not report.passed:
        return 1
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
