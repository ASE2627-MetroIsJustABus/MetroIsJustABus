"""Unit tests for the DEL-03 final report builder and completeness checker (MET-190)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts.report.build_final_report import (
    REQUIRED_REPORT_SECTIONS,
    check_report_completeness,
    collect_ai_evidence_metrics,
    collect_analysis_and_contributions,
    collect_decision_coverage,
    collect_release_and_traceability_summary,
    collect_steering_and_decisions,
    collect_verification_evidence,
    determine_report_status,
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
def test_collect_decision_coverage_identifies_recorded_and_pending_assumptions(tmp_path: Path) -> None:
    """Verify A-01..A-14 coverage detects recorded steering/decision files and flags missing ones."""
    (tmp_path / ".ai" / "steering" / "decisions").mkdir(parents=True)
    (tmp_path / ".ai" / "steering" / "decisions" / "A-01-schedule-variants.md").write_text("# A-01\n", encoding="utf-8")
    (tmp_path / "docs" / "decisions").mkdir(parents=True)
    (tmp_path / "docs" / "decisions" / "a05-a13-validation-input-context.md").write_text(
        "# A-05 A-13\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "decisions" / "nfr-011-communication-protocols.md").write_text("# NFR-011\n", encoding="utf-8")

    coverage = collect_decision_coverage(tmp_path)

    assert coverage["recorded"] == ["A-01", "A-05", "A-13"]
    assert "A-08" in coverage["pending"]
    assert "A-09" in coverage["pending"]
    assert coverage["technicalAdrs"] == ["docs/decisions/nfr-011-communication-protocols.md"]


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_collect_verification_evidence_indexes_testing_benchmarks_deploy(tmp_path: Path) -> None:
    """Verify evidence collector gathers markdown artefacts from testing, benchmarks, deploy, and operations."""
    (tmp_path / "docs" / "testing").mkdir(parents=True)
    (tmp_path / "docs" / "testing" / "nfr-055-security.md").write_text("# Security\n", encoding="utf-8")
    (tmp_path / "docs" / "benchmarks").mkdir(parents=True)
    (tmp_path / "docs" / "benchmarks" / "notification-latency.md").write_text("# Bench\n", encoding="utf-8")
    (tmp_path / "docs" / "operations").mkdir(parents=True)
    (tmp_path / "docs" / "operations" / "runbook.md").write_text("# Runbook\n", encoding="utf-8")

    evidence = collect_verification_evidence(tmp_path)

    assert "docs/testing/nfr-055-security.md" in evidence["testing"]
    assert "docs/benchmarks/notification-latency.md" in evidence["benchmarks"]
    assert "docs/operations/runbook.md" in evidence["operations"]


@pytest.mark.unit
@pytest.mark.req("NFR-110")
def test_collect_ai_evidence_metrics_handles_missing_and_present_csv(tmp_path: Path) -> None:
    """Verify AI evidence collector summarizes log.csv rows, tools/models, and known numeric totals."""
    missing = collect_ai_evidence_metrics(tmp_path / "missing.csv")
    assert missing["totalRows"] == 0
    assert missing["toolCounts"] == {}

    csv_path = tmp_path / "log.csv"
    header = (
        "date,member,task_id,req_ids,activity,tool,model,delegated_task,autonomy,"
        "human_intervention,validation,validation_result,defects_found,rework_iterations,"
        "human_minutes,pr_or_commit,recorded,notes\n"
    )
    row1 = (
        "2026-12-09,Eevuskha,MET-190,NFR-087,docs,antigravity,gemini-4-hydrogen,report,L3,"
        "none,manual,partial,0,0,unknown,MET-190,live,draft\n"
    )
    row2 = (
        "2026-12-10,xia,MET-144,NFR-096,infra,claude-code,claude-opus-5-5,fix,L3,"
        "edited,tests,pass,2,1,62,PR #99,live,checked\n"
    )
    csv_path.write_text(header + row1 + row2, encoding="utf-8")

    present = collect_ai_evidence_metrics(csv_path)
    assert present["totalRows"] == 2
    assert present["l3Rows"] == 2
    assert present["editedRows"] == 1
    assert present["toolCounts"] == {"antigravity": 1, "claude-code": 1}
    assert present["toolModelCounts"] == {
        "antigravity/gemini-4-hydrogen": 1,
        "claude-code/claude-opus-5-5": 1,
    }
    assert present["knownDefectsRows"] == 2
    assert present["totalDefectsFound"] == 2
    assert present["knownHumanMinutesRows"] == 1
    assert present["totalHumanMinutes"] == 62


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_check_report_completeness_rejects_missing_empty_and_placeholder_sections() -> None:
    """Verify completeness checker flags missing, empty, and placeholder-only sections."""
    assert len(check_report_completeness("# Incomplete\n")) == len(REQUIRED_REPORT_SECTIONS)

    full_text = "\n".join(f"## {section}\nSubstantive content for {section}.\n" for section in REQUIRED_REPORT_SECTIONS)
    assert check_report_completeness(full_text) == []

    empty_section_text = "\n".join(
        f"## {section}\n" + ("" if idx == 0 else "Substantive content.\n")
        for idx, section in enumerate(REQUIRED_REPORT_SECTIONS)
    )
    assert check_report_completeness(empty_section_text) == [REQUIRED_REPORT_SECTIONS[0]]

    placeholder_text = "\n".join(
        f"## {section}\n" + ("- Pending\n---\n" if idx == 2 else "Substantive content.\n")
        for idx, section in enumerate(REQUIRED_REPORT_SECTIONS)
    )
    assert check_report_completeness(placeholder_text) == [REQUIRED_REPORT_SECTIONS[2]]


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_collect_release_and_contributions_and_draft_status(tmp_path: Path) -> None:
    """Verify release/traceability/contributions collectors and DRAFT vs FINAL status rules."""
    (tmp_path / "docs" / "release").mkdir(parents=True)
    (tmp_path / "docs" / "release" / "rel-01-release-candidate-review.json").write_text(
        json.dumps(
            {
                "candidateSha": "789c227",
                "verdict": "BLOCKED",
                "summary": {
                    "totalFrNfr": 149,
                    "mustTotalCount": 113,
                    "mustStateCounts": {"Done-with-evidence": 45, "Pending": 10},
                    "optionalDispositionCounts": {"Implemented": 20, "Deferred": 15, "Excluded": 1},
                },
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "docs" / "ai-evidence").mkdir(parents=True)
    (tmp_path / "docs" / "ai-evidence" / "contributions.md").write_text(
        "# Contributions snapshot (LOG-01)\n\n"
        "- Source commit: [`b958ae14c712`](https://example.com) (2026-12-08)\n\n"
        "## Per member\n\n"
        "| Member (GitHub handle) | Commits (non-merge) | First | Last | PRs merged (authored) "
        "| log.csv rows | Recorded effort (human_minutes) | Estimated effort | PR reviews given |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| jpx2026 | 75 | 2026-10-13 | 2026-12-08 | 31 | 15 | not recorded | — | see doc |\n",
        encoding="utf-8",
    )

    rel_summary = collect_release_and_traceability_summary(tmp_path)
    contrib_summary = collect_analysis_and_contributions(tmp_path)

    assert rel_summary["rel01"]["verdict"] == "BLOCKED"
    assert len(contrib_summary["members"]) == 1
    assert contrib_summary["members"][0]["member"] == "jpx2026"

    status_draft, blockers = determine_report_status(
        prod_version=None,
        decision_coverage={"recorded": ["A-01"], "pending": ["A-08", "A-09"]},
        release_summary=rel_summary,
    )
    assert status_draft == "DRAFT"
    assert len(blockers) >= 2

    status_final, no_blockers = determine_report_status(
        prod_version="abc1234",
        decision_coverage={"recorded": ["A-01"], "pending": []},
        release_summary={"rel01": {"available": True, "verdict": "PASS"}},
    )
    assert status_final == "FINAL"
    assert no_blockers == []


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_cli_generates_complete_report_and_json_under_check_and_require_final(tmp_path: Path) -> None:
    """Verify CLI generates DEL-03 Markdown/JSON, passes --check on drafts, and fails --require-final when blocked."""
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
    assert payload["reportStatus"] == "DRAFT"
    assert payload["missingSections"] == []

    strict_exit = main(
        [
            "--repo-root",
            str(tmp_path),
            "--version-sha",
            "548fb1b",
            "--require-final",
        ]
    )
    assert strict_exit == 1
