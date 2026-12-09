"""Unit tests for the DEL-06 individual defence preparation builder (MET-193)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.report.build_defence_guide import (
    REQUIRED_QA_THEMES,
    REQUIRED_TOPICS,
    build_core_defence_qa,
    build_cross_component_topic_matrix,
    check_defence_guide_completeness,
    load_member_handles,
    main,
)


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_load_member_handles_deduplicates_handles_without_emails(tmp_path: Path) -> None:
    """Verify member handle loader extracts unique GitHub handles from author-handles.json."""
    handles_file = tmp_path / "docs" / "ai-evidence" / "author-handles.json"
    handles_file.parent.mkdir(parents=True)
    handles_file.write_text(
        json.dumps({"_comment": "Ignore me", "Xia": "jpx2026", "jpx2026": "jpx2026", "Kokkonen": "Eevuskha"}),
        encoding="utf-8",
    )

    handles = load_member_handles(tmp_path)

    assert {"Eevuskha", "jpx2026"}.issubset(handles)
    assert all("Ignore me" not in h and "@" not in h for h in handles)


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_topic_matrix_and_qa_cover_all_required_themes() -> None:
    """Verify all 9 system topics and 4 defence Q&A themes are present with evidence."""
    topics = build_cross_component_topic_matrix()
    qa_items = build_core_defence_qa()

    assert [t.topic for t in topics] == list(REQUIRED_TOPICS)
    assert all(t.evidence_paths for t in topics)
    assert [q.theme for q in qa_items] == list(REQUIRED_QA_THEMES)
    assert all(q.answer and q.evidence_paths for q in qa_items)


@pytest.mark.unit
@pytest.mark.req("NFR-114")
def test_cli_generates_defence_guide_and_passes_check(tmp_path: Path) -> None:
    """Verify CLI writes DEL-06 Markdown and JSON and passes --check."""
    handles_file = tmp_path / "docs" / "ai-evidence" / "author-handles.json"
    handles_file.parent.mkdir(parents=True)
    handles_file.write_text(json.dumps({"Eevuskha": "Eevuskha"}), encoding="utf-8")

    out_md = tmp_path / "del-06.md"
    out_json = tmp_path / "del-06.json"
    exit_code = main(
        [
            "--repo-root",
            str(tmp_path),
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
    assert check_defence_guide_completeness(out_md.read_text(encoding="utf-8")) == []
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert "Eevuskha" in payload["members"]
    assert payload["missingItems"] == []
