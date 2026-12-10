"""Unit tests and negative controls for the NFR-086 verification policy (MET-135)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from scripts.testing.check_verification_policy import ROOT, evaluate_policy

pytestmark = pytest.mark.req("NFR-086")


@pytest.fixture
def repo_copy(tmp_path: Path) -> Path:
    """Create an isolated copy of policy, coverage, CI workflow, and mapped entrypoints."""
    policy_data = json.loads((ROOT / "docs/testing/nfr-086-policy.json").read_text(encoding="utf-8"))
    for rel in (
        "docs/testing/nfr-086-policy.json",
        ".coveragerc",
        ".github/workflows/ci.yml",
        *(t["entrypoint"] for t in policy_data["additional_verification_techniques"]),
    ):
        src = ROOT / rel
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return tmp_path


def test_repository_policy_passes() -> None:
    report = evaluate_policy(ROOT)
    assert report.passed, report.errors
    assert report.min_line_coverage_percent == 80
    assert report.techniques_count == 6
    assert report.errors == []


def test_cli_check_passes_on_repository() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "scripts.testing.check_verification_policy", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["passed"] is True
    assert payload["min_line_coverage_percent"] == 80


def test_control_rejects_claiming_course_brief_imposed_percentage(repo_copy: Path) -> None:
    policy_path = repo_copy / "docs/testing/nfr-086-policy.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    policy["course_brief_imposed"] = True
    policy_path.write_text(json.dumps(policy), encoding="utf-8")

    report = evaluate_policy(repo_copy)
    assert not report.passed
    assert any("course_brief_imposed" in err for err in report.errors)


def test_control_rejects_missing_mapped_entrypoint(repo_copy: Path) -> None:
    policy_path = repo_copy / "docs/testing/nfr-086-policy.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    policy["additional_verification_techniques"][0]["entrypoint"] = "docs/testing/does-not-exist.md"
    policy_path.write_text(json.dumps(policy), encoding="utf-8")

    report = evaluate_policy(repo_copy)
    assert not report.passed
    assert any("entrypoint not found" in err for err in report.errors)


def test_control_rejects_dropped_ci_coverage_threshold(repo_copy: Path) -> None:
    ci_path = repo_copy / ".github/workflows/ci.yml"
    ci_text = ci_path.read_text(encoding="utf-8").replace("--cov-fail-under=80", "--cov-fail-under=50", 1)
    ci_path.write_text(ci_text, encoding="utf-8")

    report = evaluate_policy(repo_copy)
    assert not report.passed
    assert any("--cov-fail-under=80" in err for err in report.errors)


def test_control_rejects_missing_coveragerc(repo_copy: Path) -> None:
    (repo_copy / ".coveragerc").unlink()

    report = evaluate_policy(repo_copy)
    assert not report.passed
    assert any(".coveragerc" in err for err in report.errors)


def test_control_cli_exits_nonzero_on_failure(repo_copy: Path) -> None:
    (repo_copy / "docs/testing/nfr-086-policy.json").unlink()
    result = subprocess.run(
        [sys.executable, "-m", "scripts.testing.check_verification_policy", "--check", "--root", str(repo_copy)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["passed"] is False
    assert payload["errors"]
