"""Unit tests for the DEL-01 final source and artefact packager (MET-188)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from scripts.release.package_submission import (
    REQUIRED_ARTEFACT_GROUPS,
    build_submission_archive,
    check_pending_external_deliverables,
    check_required_artefact_groups,
    compute_file_sha256,
    is_forbidden_secret_path,
    main,
    scan_forbidden_paths,
)


@pytest.mark.unit
@pytest.mark.req("NFR-094")
def test_is_forbidden_secret_path_blocks_secrets_but_allows_env_example() -> None:
    """Verify secret path filter blocks .env/keys/secrets while allowing .env.example."""
    assert is_forbidden_secret_path(".env") is True
    assert is_forbidden_secret_path("apps/ticketing-service/.env") is True
    assert is_forbidden_secret_path("secrets/db_password.txt") is True
    assert is_forbidden_secret_path("certs/dev.pem") is True
    assert is_forbidden_secret_path("certs/dev.key") is True
    assert is_forbidden_secret_path("apps/ticketing-service/.env.example") is False
    assert is_forbidden_secret_path("apps/ticketing-service/manage.py") is False


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_check_required_artefact_groups_detects_missing_groups() -> None:
    """Verify required deliverable group checker flags any absent artefact categories."""
    present_files = [
        "AGENTS.md",
        "README.md",
        "apps/ticketing-service/manage.py",
        "packages/metro_common/pyproject.toml",
        "simulators/validator-sim/README.md",
        "scripts/ci-check.sh",
        "contracts/README.md",
        "deploy/stack/dev.yml",
        ".github/workflows/ci.yml",
        ".ai/steering/product.md",
    ]
    missing = check_required_artefact_groups(present_files)
    assert missing == ["docs/"]

    complete_files = [*present_files, "docs/process/working-agreement.md"]
    assert check_required_artefact_groups(complete_files) == []
    assert len(REQUIRED_ARTEFACT_GROUPS) == 11


@pytest.mark.unit
@pytest.mark.req("NFR-094")
def test_build_submission_archive_creates_deterministic_zip_and_sha256(tmp_path: Path) -> None:
    """Verify archive builder packages only approved relative files and computes SHA-256."""
    (tmp_path / "README.md").write_text("# MetroIsJustABus\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ci-check.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")

    out_zip = tmp_path / "dist" / "submission.zip"
    file_count, archive_sha = build_submission_archive(
        tmp_path,
        relative_paths=["README.md", "scripts/ci-check.sh"],
        out_zip=out_zip,
    )

    assert file_count == 2
    assert out_zip.exists()
    assert archive_sha == compute_file_sha256(out_zip)
    with zipfile.ZipFile(out_zip, "r") as zf:
        assert sorted(zf.namelist()) == ["README.md", "scripts/ci-check.sh"]


@pytest.mark.unit
@pytest.mark.req("NFR-087")
def test_check_pending_external_deliverables_marks_unprovided_items_pending() -> None:
    """Verify external deliverables remain Pending unless explicitly supplied."""
    pending = check_pending_external_deliverables(
        report_ref=None,
        video_url=None,
        prod_version=None,
        submission_url=None,
    )
    assert len(pending) == 4
    assert all(item["status"] == "Pending" for item in pending)


@pytest.mark.unit
@pytest.mark.req("NFR-094")
def test_cli_generates_manifest_and_flags_forbidden_paths_under_check(tmp_path: Path) -> None:
    """Verify CLI generates manifest files and exits 1 under --check when secrets or gaps exist."""
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")

    assert scan_forbidden_paths(["README.md", ".env"]) == [".env"]

    out_md = tmp_path / "del-01.md"
    out_json = tmp_path / "del-01.json"
    exit_code = main(
        [
            "--repo-root",
            str(tmp_path),
            "--version-id",
            "2ac2715",
            "--skip-git",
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
    assert payload["versionId"] == "2ac2715"
    assert ".env" in payload["forbiddenPaths"]
