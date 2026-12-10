"""Unit tests for the REL-01 release candidate and requirement coverage reviewer."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from scripts.release.review_candidate import (
    CoverageSummary,
    DecisionRecord,
    OptionalDisposition,
    ReleaseVerdict,
    assess_technical_readiness,
    classify_optional_disposition,
    collect_build_artefacts_and_limitations,
    count_pending_must_requirements,
    evaluate_must_requirements,
    evaluate_optional_dispositions,
    evaluate_release_readiness,
    format_release_review_markdown,
    main,
    scan_decision_records,
    scan_evidence_documents,
    scan_req_marked_tests,
    verify_journey_evidence,
)

REAL_MATRIX_COLUMNS = [
    "id",
    "linear_issue",
    "linear_url",
    "title",
    "priority",
    "components",
    "linear_status",
    "design_links",
    "planned_verification",
    "tests_in_ci",
    "tests_not_in_ci",
    "commit_count",
    "latest_commit",
    "prs_or_merges",
    "evidence_docs",
    "build_artefact",
    "deployed_version",
    "state",
    "source_commit",
]


def _write_matrix_csv(path: Path, rows: list[dict[str, str]]) -> None:
    """Write a traceability matrix CSV matching the real docs/traceability/matrix.csv schema."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REAL_MATRIX_COLUMNS)
        writer.writeheader()
        for row in rows:
            full = {col: "" for col in REAL_MATRIX_COLUMNS}
            full.update(row)
            writer.writerow(full)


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
def test_count_pending_must_requirements_matches_real_matrix_schema() -> None:
    """Verify Must counting reads `priority` (`Must`/`M`) and treats non-complete states as pending."""
    rows = [
        {"id": "FR-004", "priority": "Must", "state": "Done-with-evidence"},
        {"id": "FR-001", "priority": "Must", "state": "Implemented-no-evidence"},
        {"id": "FR-003", "priority": "Must", "state": "Tests-only"},
        {"id": "FR-009", "priority": "Must", "state": "Pending"},
        {"id": "FR-007", "priority": "Should", "state": "Implemented-no-evidence"},
        {"id": "FR-076", "priority": "Could", "state": "Pending"},
        {"id": "A-08", "priority": "not labelled", "state": "Pending"},
        {"id": "NFR-001", "pri": "M", "state": "pending"},
    ]

    assert count_pending_must_requirements(rows) == 4
    assert count_pending_must_requirements([]) is None


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_evaluate_must_requirements_verifies_evidence_files_and_flags_gaps(tmp_path: Path) -> None:
    """Verify Must evaluation checks CI tests and existing evidence docs on disk."""
    test_file = tmp_path / "apps" / "core-backend" / "schedules" / "tests" / "test_fr004.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text('@pytest.mark.req("FR-004")\ndef test_ok():\n    pass\n', encoding="utf-8")
    ev_doc = tmp_path / "docs" / "testing" / "fr-004-published-schedules.md"
    ev_doc.parent.mkdir(parents=True)
    ev_doc.write_text("# FR-004\n", encoding="utf-8")

    rows = [
        {
            "id": "FR-004",
            "linear_issue": "MET-8",
            "title": "Show published schedules",
            "priority": "Must",
            "components": "core-backend",
            "linear_status": "Done",
            "tests_in_ci": "apps/core-backend/schedules/tests/test_fr004.py",
            "evidence_docs": "docs/testing/fr-004-published-schedules.md",
            "state": "Done-with-evidence",
        },
        {
            "id": "FR-001",
            "linear_issue": "MET-5",
            "title": "List all lines and stops",
            "priority": "Must",
            "components": "core-backend",
            "linear_status": "Done",
            "tests_in_ci": "apps/core-backend/network/tests/test_network.py",
            "evidence_docs": "",
            "state": "Implemented-no-evidence",
        },
    ]

    assessments, state_counts = evaluate_must_requirements(
        rows,
        repo_root=tmp_path,
        req_tests={"FR-004": ["apps/core-backend/schedules/tests/test_fr004.py"]},
        evidence_docs={"FR-004": ["docs/testing/fr-004-published-schedules.md"]},
    )

    by_id = {item.req_id: item for item in assessments}
    assert by_id["FR-004"].has_passing_evidence is True
    assert by_id["FR-001"].has_passing_evidence is False
    assert "evidence" in by_id["FR-001"].gap_reason.lower()
    assert state_counts["Done-with-evidence"] == 1
    assert state_counts["Implemented-no-evidence"] == 1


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
def test_evaluate_optional_dispositions_covers_should_and_could_with_rationale(tmp_path: Path) -> None:
    """Verify Should/Could dispositions record Implemented/Deferred/Excluded with rationale and impact."""
    (tmp_path / ".ai" / "steering").mkdir(parents=True)
    (tmp_path / ".ai" / "steering" / "product.md").write_text(
        "## Future Features (v2+)\n- Scheduled future-dated network changes\n",
        encoding="utf-8",
    )
    rows = [
        {
            "id": "FR-065",
            "priority": "Should",
            "title": "Expand subscriptions and deduplicate overlapping matches",
            "linear_status": "Done",
            "tests_in_ci": "apps/notification-service/notifications/tests/test_overlap_expansion.py",
            "evidence_docs": "docs/testing/e2e-05-subscriptions-disruptions-notifications.md",
            "state": "Done-with-evidence",
        },
        {
            "id": "FR-008",
            "priority": "Should",
            "title": "Search lines and stops by name or identifier",
            "linear_status": "Backlog",
            "state": "Pending",
        },
        {
            "id": "FR-076",
            "priority": "Could",
            "title": "Schedule changes to take effect in the future",
            "linear_status": "Backlog",
            "state": "Pending",
        },
    ]

    dispositions = evaluate_optional_dispositions(rows, repo_root=tmp_path, req_tests={}, evidence_docs={})
    by_id = {d.req_id: d for d in dispositions}

    assert by_id["FR-065"].disposition == OptionalDisposition.IMPLEMENTED
    assert by_id["FR-008"].disposition == OptionalDisposition.DEFERRED
    assert by_id["FR-076"].disposition == OptionalDisposition.EXCLUDED
    for record in dispositions:
        assert record.rationale
        assert record.impact


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_verify_journey_evidence_and_technical_review_extract_real_artefacts(tmp_path: Path) -> None:
    """Verify Criterion 3 & 4 scanners inspect JSON journey results, contracts, monitoring, and defects."""
    testing_dir = tmp_path / "docs" / "testing"
    testing_dir.mkdir(parents=True)
    (testing_dir / "nfr-020-component-isolation.md").write_text("# NFR-020\n", encoding="utf-8")
    (testing_dir / "nfr-020-component-isolation.json").write_text(
        json.dumps(
            {
                "requirement": "NFR-020",
                "result": "passed",
                "finished_at": "2026-12-09T12:47:02Z",
                "checks": [{"check": "outage", "result": "pass"}],
            }
        ),
        encoding="utf-8",
    )
    (testing_dir / "nfr-055-security.md").write_text(
        "| 3 | Review | Open | core | Free-text without max length | Deferred | Staff-only |\n",
        encoding="utf-8",
    )
    arch_dir = tmp_path / "docs" / "architecture"
    arch_dir.mkdir(parents=True)
    (arch_dir / "behaviour-models.md").write_text(
        "## 6. Code versus spec differences\n"
        "| 5 | Errors while a dependency is down | 503 | 500 INTERNAL_ERROR | ticketing |\n"
        "## 7. Open issues\n"
        "- **Defects to fix in code:** 500 instead of 503 during DB outage.\n",
        encoding="utf-8",
    )
    (arch_dir / "entity-ownership.json").write_text('{"entities": {}}\n', encoding="utf-8")
    (tmp_path / "contracts" / "openapi").mkdir(parents=True)
    (tmp_path / "contracts" / "openapi" / "ticketing.v1.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "observability" / "prometheus").mkdir(parents=True)
    (tmp_path / "observability" / "prometheus" / "alerts.yml").write_text("groups: []\n", encoding="utf-8")
    (tmp_path / "docs" / "operations").mkdir(parents=True)
    (tmp_path / "docs" / "operations" / "runbook.md").write_text("# Runbook\n## ServiceDown\n", encoding="utf-8")

    journeys = verify_journey_evidence(tmp_path)
    assert any(j.journey_id == "NFR-020" and j.outcome == "passed" for j in journeys)

    decisions = scan_decision_records(tmp_path)
    tech = assess_technical_readiness(tmp_path, [], decisions)
    assert len(tech.unresolved_defects) >= 1
    assert tech.monitoring_and_recovery["runbookPresent"] is True
    assert tech.contract_compatibility["openApiFiles"] == ["contracts/openapi/ticketing.v1.json"]


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_collect_build_artefacts_and_limitations_reads_ci_matrix(tmp_path: Path) -> None:
    """Verify Criterion 4 artefact inventory parses CI build-images matrix and matrix source commit."""
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(
        "jobs:\n"
        "  build-images:\n"
        "    needs:\n"
        "      - security\n"
        "    strategy:\n"
        "      matrix:\n"
        "        include:\n"
        "          - { name: core-backend, dockerfile: apps/core-backend/Dockerfile }\n"
        "          - { name: web, dockerfile: apps/web/Dockerfile, target: runner }\n"
        "    steps:\n"
        "      - name: Lowercase repository name\n"
        "        run: echo ok\n",
        encoding="utf-8",
    )
    (tmp_path / "deploy").mkdir(parents=True)
    (tmp_path / "deploy" / "promotion-gates.yml").write_text("required_gates: []\n", encoding="utf-8")

    inventory = collect_build_artefacts_and_limitations(
        tmp_path,
        "abc1234",
        [{"source_commit": "789c227fbd2b"}],
    )
    assert inventory.candidate_sha == "abc1234"
    assert inventory.matrix_source_commit == "789c227fbd2b"
    assert [img["component"] for img in inventory.images] == ["core-backend", "web"]
    assert inventory.promotion_gates_configured is True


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
def test_cli_generates_markdown_and_json_with_dispositions_and_blockers(tmp_path: Path) -> None:
    """Verify CLI invokes optional disposition classification and emits complete REL-01 reports."""
    decisions_dir = tmp_path / ".ai" / "steering" / "decisions"
    decisions_dir.mkdir(parents=True)
    (decisions_dir / "A-01-schedule-variants.md").write_text("# A-01\n", encoding="utf-8")

    matrix_path = tmp_path / "docs" / "traceability" / "matrix.csv"
    _write_matrix_csv(
        matrix_path,
        [
            {
                "id": "FR-001",
                "linear_issue": "MET-5",
                "title": "List all lines and stops",
                "priority": "Must",
                "linear_status": "Done",
                "state": "Implemented-no-evidence",
                "source_commit": "789c227fbd2b",
            },
            {
                "id": "FR-065",
                "linear_issue": "MET-53",
                "title": "Expand subscriptions",
                "priority": "Should",
                "linear_status": "Done",
                "tests_in_ci": "apps/notification-service/notifications/tests/test_overlap_expansion.py",
                "evidence_docs": "docs/testing/e2e-05-subscriptions-disruptions-notifications.md",
                "state": "Done-with-evidence",
                "source_commit": "789c227fbd2b",
            },
        ],
    )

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
    assert payload["summary"]["mustPendingCount"] == 1
    assert len(payload["optionalDispositions"]) == 1
    assert payload["optionalDispositions"][0]["id"] == "FR-065"
    assert payload["optionalDispositions"][0]["disposition"] == OptionalDisposition.IMPLEMENTED.value

    md_text = out_md.read_text(encoding="utf-8")
    assert "Should & Could Dispositions" in md_text
    assert "FR-065" in md_text
    assert "Implemented" in md_text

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
