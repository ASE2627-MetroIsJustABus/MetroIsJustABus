"""Unit tests for the REL-01 release candidate and requirement coverage reviewer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.release.review_candidate import (
    CoverageSummary,
    DecisionRecord,
    OptionalDisposition,
    ReleaseVerdict,
    classify_optional_disposition,
    evaluate_release_readiness,
    format_release_review_markdown,
    main,
    scan_decision_records,
    scan_evidence_documents,
    scan_req_marked_tests,
)


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_scan_req_marked_tests_extracts_requirement_ids(tmp_path: Path) -> None:
    """Verify test scanner maps @pytest.mark.req IDs to relative test file paths."""
    test_file = tmp_path / "apps" / "ticketing-service" / "tickets" / "tests" / "test_sample.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        '@pytest.mark.req("FR-041")\n@pytest.mark.req("NFR-030")\ndef test_example():\n    pass\n',
        encoding="utf-8",
    )

    mapping = scan_req_marked_tests(tmp_path)

    assert "FR-041" in mapping
    assert "NFR-030" in mapping
    assert mapping["FR-041"] == ["apps/ticketing-service/tickets/tests/test_sample.py"]


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_scan_decision_records_detects_a_xx_files(tmp_path: Path) -> None:
    """Verify decision scanner locates A-xx markdown files across steering and docs."""
    steering = tmp_path / ".ai" / "steering" / "decisions"
    steering.mkdir(parents=True)
    (steering / "A-04-simulated-payment-scope.md").write_text("# A-04\n", encoding="utf-8")
    docs_dec = tmp_path / "docs" / "decisions"
    docs_dec.mkdir(parents=True)
    (docs_dec / "a05-a13-validation-input-context.md").write_text("# A-05 A-13\n", encoding="utf-8")

    records = scan_decision_records(tmp_path)
    by_id = {record.decision_id: record for record in records}

    assert by_id["A-04"].recorded is True
    assert by_id["A-05"].recorded is True
    assert by_id["A-13"].recorded is True
    assert by_id["A-10"].recorded is False


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_scan_evidence_documents_finds_requirement_references(tmp_path: Path) -> None:
    """Verify evidence scanner indexes FR/NFR/A references across docs directories."""
    testing_dir = tmp_path / "docs" / "testing"
    testing_dir.mkdir(parents=True)
    (testing_dir / "nfr-030-ticket-validation-consistency.md").write_text(
        "Covers NFR-030 and FR-046.\n",
        encoding="utf-8",
    )

    evidence = scan_evidence_documents(tmp_path)

    assert evidence["NFR-030"] == ["docs/testing/nfr-030-ticket-validation-consistency.md"]
    assert evidence["FR-046"] == ["docs/testing/nfr-030-ticket-validation-consistency.md"]


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_classify_optional_disposition_preserves_should_and_could_statuses() -> None:
    """Verify Should/Could classification returns Implemented, Deferred, or Excluded."""
    assert (
        classify_optional_disposition("S", has_tests=True, has_evidence=True, is_excluded=False)
        == OptionalDisposition.IMPLEMENTED
    )
    assert (
        classify_optional_disposition("C", has_tests=False, has_evidence=False, is_excluded=True)
        == OptionalDisposition.EXCLUDED
    )
    assert (
        classify_optional_disposition("S", has_tests=False, has_evidence=False, is_excluded=False)
        == OptionalDisposition.DEFERRED
    )


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_evaluate_release_readiness_blocks_on_open_blockers_or_missing_musts() -> None:
    """Verify release gate returns BLOCKED whenever Must gaps or open blockers exist."""
    summary_with_gaps = CoverageSummary(
        total_req_tests=50,
        total_evidence_docs=20,
        recorded_decisions=10,
        total_decisions=14,
        must_pending_count=3,
    )
    verdict, reasons = evaluate_release_readiness(
        summary_with_gaps,
        open_blockers=["MET-173 traceability matrix not yet merged"],
    )
    assert verdict == ReleaseVerdict.BLOCKED
    assert len(reasons) == 2

    clean_summary = CoverageSummary(
        total_req_tests=113,
        total_evidence_docs=40,
        recorded_decisions=14,
        total_decisions=14,
        must_pending_count=0,
    )
    verdict_ok, reasons_ok = evaluate_release_readiness(clean_summary, open_blockers=[])
    assert verdict_ok == ReleaseVerdict.READY_FOR_TEAM_REVIEW
    assert reasons_ok == []


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_cli_generates_markdown_and_json_and_check_exits_nonzero_when_blocked(tmp_path: Path) -> None:
    """Verify CLI writes markdown/JSON reports and exits 1 under --check when blocked."""
    decisions_dir = tmp_path / ".ai" / "steering" / "decisions"
    decisions_dir.mkdir(parents=True)
    (decisions_dir / "A-01-schedule-variants.md").write_text("# A-01\n", encoding="utf-8")

    out_md = tmp_path / "rel-01.md"
    out_json = tmp_path / "rel-01.json"
    exit_code = main(
        [
            "--repo-root",
            str(tmp_path),
            "--candidate-sha",
            "deadbeef",
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
            "--check",
        ]
    )

    assert exit_code == 1
    assert out_md.exists()
    assert out_json.exists()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["candidateSha"] == "deadbeef"
    assert payload["verdict"] == ReleaseVerdict.BLOCKED.value
    markdown = format_release_review_markdown(
        candidate_sha="deadbeef",
        summary=CoverageSummary(0, 0, 1, 14, 0),
        decisions=[DecisionRecord("A-01", True, [".ai/steering/decisions/A-01-schedule-variants.md"])],
        open_blockers=["Pending decisions"],
        verdict=ReleaseVerdict.BLOCKED,
        blocker_reasons=["Pending decisions"],
        journey_evidence=[],
    )
    assert "REL-01" in markdown
    assert "BLOCKED" in markdown
