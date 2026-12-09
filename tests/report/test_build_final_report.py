"""Unit tests for the DEL-03 final report builder and completeness checker (MET-190)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.report.build_final_report import (
    REQUIRED_REPORT_SECTIONS,
    check_report_completeness,
    collect_ai_evidence_metrics,
    collect_steering_and_decisions,
    collect_verification_evidence,
    main,
)


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_collect_steering_and_decisions_lists_sorted_markdown_files(tmp_path: Path) -> None:
    """Verify decision collector finds markdown files in .ai/steering/decisions and docs/decisions."""
    (tmp_path / ".ai" / "steering" / "decisions").mkdir(parents=True)
    (tmp_path / ".ai" / "steering" / "decisions" / "A-01-schedule-variants.md").write_text("# A-01\n", encoding="utf-8")
    (tmp_path / "docs" / "decisions").mkdir(parents=True)
    (tmp_path / "docs" / "decisions" / "nfr-030.md").write_text("# NFR-030\n", encoding="utf-8")

    files = collect_steering_and_decisions(tmp_path)

    assert files == [
        ".ai/steering/decisions/A-01-schedule-variants.md",
        "docs/decisions/nfr-030.md",
    ]


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_collect_verification_evidence_indexes_testing_benchmarks_deploy(tmp_path: Path) -> None:
    """Verify evidence collector gathers markdown artefacts from testing, benchmarks, and deploy."""
    (tmp_path / "docs" / "testing").mkdir(parents=True)
    (tmp_path / "docs" / "testing" / "nfr-055-security.md").write_text("# Security\n", encoding="utf-8")
    (tmp_path / "docs" / "benchmarks").mkdir(parents=True)
    (tmp_path / "docs" / "benchmarks" / "notification-latency.md").write_text("# Bench\n", encoding="utf-8")

    evidence = collect_verification_evidence(tmp_path)

    assert "docs/testing/nfr-055-security.md" in evidence["testing"]
    assert "docs/benchmarks/notification-latency.md" in evidence["benchmarks"]


@pytest.mark.unit
@pytest.mark.req("NFR-110")
def test_collect_ai_evidence_metrics_handles_missing_and_present_csv(tmp_path: Path) -> None:
    """Verify AI evidence collector summarizes log.csv rows without estimating unknowns."""
    missing = collect_ai_evidence_metrics(tmp_path / "missing.csv")
    assert missing["totalRows"] == 0

    csv_path = tmp_path / "log.csv"
    csv_path.write_text(
        "date,member,task_id,req_ids,activity,tool,model,delegated_task,autonomy,human_intervention,validation,validation_result,defects_found,rework_iterations,human_minutes,pr_or_commit,recorded,notes\n"
        "2026-12-09,Eevuskha,MET-190,NFR-087,docs,antigravity,gemini-4-hydrogen,report,L3,none,manual,partial,0,0,unknown,MET-190,live,draft\n",
        encoding="utf-8",
    )
    present = collect_ai_evidence_metrics(csv_path)
    assert present["totalRows"] == 1
    assert present["l3Rows"] == 1
    assert present["editedRows"] == 0


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_check_report_completeness_requires_all_sections() -> None:
    """Verify completeness checker flags missing sections and passes when all are present."""
    assert len(check_report_completeness("# Incomplete\n")) == len(REQUIRED_REPORT_SECTIONS)
    full_text = "\n".join(f"## {section}\nContent\n" for section in REQUIRED_REPORT_SECTIONS)
    assert check_report_completeness(full_text) == []


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_cli_generates_complete_report_and_json_under_check(tmp_path: Path) -> None:
    """Verify CLI generates DEL-03 Markdown and JSON and passes --check."""
    out_md = tmp_path / "del-03-final-report.md"
    out_json = tmp_path / "del-03-final-report.json"

    exit_code = main(
        [
            "--repo-root",
            str(tmp_path),
            "--version-sha",
            "548fb1b",
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
            "--check",
        ]
    )

    assert exit_code == 0
    assert out_md.exists()
    assert out_json.exists()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["versionSha"] == "548fb1b"
    assert payload["missingSections"] == []
