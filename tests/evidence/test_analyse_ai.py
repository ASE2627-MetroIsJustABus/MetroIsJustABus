"""Unit tests for the ANALYSIS-01 AI effectiveness and pipeline analyser (MET-175)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts.evidence.analyse_ai import (
    format_analysis_markdown,
    load_evidence_rows,
    main,
    parse_args,
    parse_optional_int,
    select_representative_cases,
    summarize_log_metrics,
)

LOG_HEADER = (
    "date,member,task_id,req_ids,activity,tool,model,delegated_task,autonomy,"
    "human_intervention,validation,validation_result,defects_found,"
    "rework_iterations,human_minutes,pr_or_commit,recorded,notes"
)


@pytest.mark.unit
@pytest.mark.req("NFR-114")
def test_parse_optional_int_never_estimates_unknowns() -> None:
    """Verify integer parser returns None for unknown/blank/non-digit values and ints for digits."""
    assert parse_optional_int("3") == 3
    assert parse_optional_int("0") == 0
    assert parse_optional_int("unknown") is None
    assert parse_optional_int("") is None
    assert parse_optional_int("-1") is None
    assert parse_optional_int("abc") is None


@pytest.mark.unit
@pytest.mark.req("NFR-114")
def test_summarize_log_metrics_tracks_known_and_unknown_counts(tmp_path: Path) -> None:
    """Verify log summarizer counts distributions and computes means only on known samples."""
    csv_path = tmp_path / "log.csv"
    row_1 = (
        "2026-12-07,xia,MET-41,FR-050,code+test,antigravity,gemini-4-carbon,"
        "impl,L3,edited,review,pass,6,2,62,PR #57,live,caught 6 defects"
    )
    row_2 = (
        "2026-12-08,Eevuskha,MET-195,FR-045,code,antigravity,gemini-4-hydrogen,"
        "fix,unknown,edited,ci,pass,unknown,unknown,unknown,PR #101,retroactive,merged"
    )
    csv_path.write_text("\n".join([LOG_HEADER, row_1, row_2]) + "\n", encoding="utf-8")

    rows = load_evidence_rows(csv_path)
    summary = summarize_log_metrics(rows)

    assert summary.total_rows == 2
    assert summary.min_date == "2026-12-07"
    assert summary.max_date == "2026-12-08"
    assert summary.autonomy_counts["L3"] == 1
    assert summary.autonomy_counts["unknown"] == 1
    assert summary.intervention_counts["edited"] == 2
    assert summary.known_defects_rows == 1
    assert summary.unknown_defects_rows == 1
    assert summary.total_defects_found == 6
    assert summary.known_rework_rows == 1
    assert summary.total_rework_iterations == 2
    assert summary.known_human_minutes_rows == 1
    assert summary.unknown_human_minutes_rows == 1
    assert summary.total_human_minutes == 62


@pytest.mark.unit
@pytest.mark.req("NFR-114")
def test_select_representative_cases_prioritizes_defect_and_partial_cases() -> None:
    """Verify case selector extracts concrete rows with linked PR/commit evidence."""
    rows = [
        {
            "date": "2026-12-07",
            "member": "xia",
            "task_id": "MET-41",
            "req_ids": "FR-050",
            "tool": "antigravity",
            "model": "gemini-4-carbon",
            "autonomy": "L3",
            "human_intervention": "edited",
            "validation": "review",
            "validation_result": "pass",
            "defects_found": "6",
            "rework_iterations": "2",
            "pr_or_commit": "PR #57",
            "notes": "PR review caught 6 defects.",
        },
        {
            "date": "2026-12-09",
            "member": "Eevuskha",
            "task_id": "MET-109",
            "req_ids": "NFR-041",
            "tool": "antigravity",
            "model": "gemini-4-hydrogen",
            "autonomy": "L3",
            "human_intervention": "none",
            "validation": "manual",
            "validation_result": "partial",
            "defects_found": "0",
            "rework_iterations": "0",
            "pr_or_commit": "MET-109",
            "notes": "Pending CI.",
        },
    ]

    cases = select_representative_cases(rows, limit=5)

    assert len(cases) == 2
    assert cases[0].task_id == "MET-41"
    assert cases[0].defects_found == 6


@pytest.mark.unit
@pytest.mark.req("NFR-114")
def test_cli_writes_markdown_and_json_reports(tmp_path: Path) -> None:
    """Verify CLI generates analysis-01 Markdown and JSON outputs without failing."""
    log_csv = tmp_path / "log.csv"
    row_1 = (
        "2026-12-08,xia,MET-145,NFR-097,infra+docs,antigravity,gemini-4-hydrogen,"
        "setup,L3,edited,tests+manual,pass,1,1,unknown,PR #87,live,verified"
    )
    log_csv.write_text("\n".join([LOG_HEADER, row_1]) + "\n", encoding="utf-8")
    out_md = tmp_path / "analysis-01.md"
    out_json = tmp_path / "analysis-01.json"

    exit_code = main(
        [
            "--repo-root",
            str(tmp_path),
            "--log-csv",
            str(log_csv),
            "--skip-git",
            "--head-sha",
            "abc1234",
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
        ]
    )

    assert exit_code == 0
    assert out_md.exists()
    assert out_json.exists()
    md_text = out_md.read_text(encoding="utf-8")
    assert "ANALYSIS-01" in md_text
    assert "Limitations" in md_text
    assert "| `human_minutes` | 0 | 1 | not recorded | not recorded |" in md_text
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["headSha"] == "abc1234"
    assert payload["logMetrics"]["totalRows"] == 1
    assert payload["logMetrics"]["totalHumanMinutes"] == 0
    assert format_analysis_markdown is not None


@pytest.mark.unit
@pytest.mark.req("NFR-114")
def test_parse_args_accepts_git_ref_and_cli_reports_known_human_minutes(tmp_path: Path) -> None:
    """Verify --git-ref parses and recorded human_minutes totals are reported without estimating unknowns."""
    args = parse_args(["--git-ref", "origin/main"])
    assert args.git_ref == "origin/main"

    log_csv = tmp_path / "log.csv"
    row_1 = (
        "2026-12-09,judigive-prog,MET-144,NFR-096,infra,claude-code,unknown,"
        "containerise,L3,none,tests,pass,0,0,62,commit dde6d14,live,verified"
    )
    row_2 = (
        "2026-12-09,Eevuskha,MET-175,NFR-114,docs,antigravity,gemini-4-hydrogen,"
        "analyse,L3,none,manual,partial,0,0,unknown,MET-175,live,pending"
    )
    log_csv.write_text("\n".join([LOG_HEADER, row_1, row_2]) + "\n", encoding="utf-8")
    out_md = tmp_path / "analysis-01.md"
    out_json = tmp_path / "analysis-01.json"

    exit_code = main(
        [
            "--repo-root",
            str(tmp_path),
            "--log-csv",
            str(log_csv),
            "--skip-git",
            "--head-sha",
            "def5678",
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
        ]
    )

    assert exit_code == 0
    md_text = out_md.read_text(encoding="utf-8")
    assert "| `human_minutes` | 1 | 1 | 62 | 62.00 |" in md_text
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["logMetrics"]["knownHumanMinutesRows"] == 1
    assert payload["logMetrics"]["unknownHumanMinutesRows"] == 1
    assert payload["logMetrics"]["totalHumanMinutes"] == 62
