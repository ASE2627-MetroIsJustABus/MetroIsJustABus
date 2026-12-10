"""Unit tests for the DEL-01 final source and artefact packager (MET-188)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from scripts.release.package_submission import (
    DOCUMENTED_ENTRYPOINTS,
    REQUIRED_ARTEFACT_GROUPS,
    build_submission_archive,
    check_pending_external_deliverables,
    check_required_artefact_groups,
    compute_file_sha256,
    is_allowed_synthetic_email,
    is_forbidden_secret_path,
    main,
    reconcile_production_version,
    scan_forbidden_paths,
    scan_sensitive_content,
    verify_documented_entrypoints,
)


def _create_complete_minimal_tree(root: Path) -> None:
    """Create minimal files satisfying all 11 required deliverable groups."""
    for rel in (
        "AGENTS.md",
        "README.md",
        "apps/core-backend/manage.py",
        "packages/metro_common/pyproject.toml",
        "simulators/validator-sim/README.md",
        "scripts/ci-check.sh",
        "contracts/README.md",
        "deploy/stack/dev.yml",
        ".github/workflows/ci.yml",
        ".ai/steering/product.md",
        "docs/process/working-agreement.md",
    ):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# ok\n", encoding="utf-8")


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
def test_scan_sensitive_content_flags_pii_and_keys_but_allows_synthetic_domains(tmp_path: Path) -> None:
    """Verify content scan flags personal emails, private key headers, and tokens while permitting synthetic ones."""
    synthetic_email = "passenger" + "@" + "example.com"
    invalid_email = "staff" + "@" + "example.invalid"
    local_email = "disruption-sim" + "@" + "metro.local"
    system_email = "notifications" + "@" + "metroisjustabus.pt"
    personal_project_email = "someone" + "@" + "metroisjustabus.pt"
    personal_email = "real.person" + "@" + "gmail.com"
    pem_header = "-----BEGIN RSA " + "PRIVATE KEY-----"
    aws_key = "AKIA" + "1234567890ABCDEF"

    (tmp_path / "safe.py").write_text(
        f'EMAIL = "{synthetic_email}"\nSTAFF = "{invalid_email}"\n'
        f'LOCAL = "{local_email}"\nSYS = "{system_email}"\n'
        r'DECORATOR = "@pytest.mark.req(\'FR-001\')\n@pytest.mark.req(\'NFR-030\')"' + "\n",
        encoding="utf-8",
    )
    (tmp_path / "leak.txt").write_text(
        f"contact: {personal_email}\nstaff: {personal_project_email}\n{pem_header}\ntoken={aws_key}\n",
        encoding="utf-8",
    )
    (tmp_path / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00" + personal_email.encode("utf-8"))

    assert is_allowed_synthetic_email("example.com") is True
    assert is_allowed_synthetic_email("example.invalid") is True
    assert is_allowed_synthetic_email(local_email) is True
    assert is_allowed_synthetic_email(system_email) is True
    assert is_allowed_synthetic_email(personal_project_email) is False
    assert is_allowed_synthetic_email("gmail.com") is False

    findings = scan_sensitive_content(tmp_path, ["image.png", "leak.txt", "safe.py"])
    assert [f["category"] for f in findings] == [
        "non_synthetic_email",
        "non_synthetic_email",
        "private_key_material",
        "aws_access_key",
    ]
    assert all(f["path"] == "leak.txt" for f in findings)
    assert "real.person" not in findings[0]["detail"]
    assert "@gmail.com" in findings[0]["detail"]
    assert "someone" not in findings[1]["detail"]
    assert "@metroisjustabus.pt" in findings[1]["detail"]


@pytest.mark.unit
@pytest.mark.req("NFR-097")
def test_verify_documented_entrypoints_and_production_reconciliation() -> None:
    """Verify entrypoint presence check and DEL-02 production version reconciliation."""
    assert verify_documented_entrypoints([]) == list(DOCUMENTED_ENTRYPOINTS)
    assert verify_documented_entrypoints(DOCUMENTED_ENTRYPOINTS) == []

    pending = reconcile_production_version("7e1c7d1", None)
    assert pending["status"] == "Pending"

    matched = reconcile_production_version("7e1c7d1", "7e1c7d1abcdef0123456789")
    assert matched["status"] == "Matched"

    mismatch = reconcile_production_version("7e1c7d1", "deadbeef1234")
    assert mismatch["status"] == "Mismatch"


@pytest.mark.unit
@pytest.mark.req("NFR-094")
def test_build_submission_archive_is_deterministic_and_computes_sha256(tmp_path: Path) -> None:
    """Verify archive builder packages approved relative files deterministically and computes SHA-256."""
    (tmp_path / "README.md").write_text("# MetroIsJustABus\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ci-check.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")

    out_zip_a = tmp_path / "dist" / "submission-a.zip"
    out_zip_b = tmp_path / "dist" / "submission-b.zip"
    count_a, sha_a = build_submission_archive(
        tmp_path,
        relative_paths=["README.md", "scripts/ci-check.sh"],
        out_zip=out_zip_a,
    )
    count_b, sha_b = build_submission_archive(
        tmp_path,
        relative_paths=["README.md", "scripts/ci-check.sh"],
        out_zip=out_zip_b,
    )

    assert count_a == count_b == 2
    assert sha_a == sha_b == compute_file_sha256(out_zip_a)
    with zipfile.ZipFile(out_zip_a, "r") as zf:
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
def test_cli_generates_manifest_and_flags_forbidden_paths_and_pii_under_check(tmp_path: Path) -> None:
    """Verify CLI generates manifest files and exits 1 under --check when secrets, PII, or gaps exist."""
    _create_complete_minimal_tree(tmp_path)
    out_md = tmp_path / "del-01.md"
    out_json = tmp_path / "del-01.json"

    clean_exit = main(
        [
            "--repo-root",
            str(tmp_path),
            "--version-id",
            "7e1c7d1",
            "--skip-git",
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
            "--check",
        ]
    )
    assert clean_exit == 0
    clean_payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert clean_payload["missingGroups"] == []
    assert clean_payload["sensitiveFindings"] == []
    assert clean_payload["productionReconciliation"]["status"] == "Pending"

    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / "docs" / "notes.md").write_text("owner: " + "person" + "@" + "gmail.com\n", encoding="utf-8")
    assert scan_forbidden_paths(["README.md", ".env"]) == [".env"]

    dirty_exit = main(
        [
            "--repo-root",
            str(tmp_path),
            "--version-id",
            "7e1c7d1",
            "--skip-git",
            "--prod-version",
            "deadbeef",
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
            "--check",
        ]
    )
    assert dirty_exit == 1
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["versionId"] == "7e1c7d1"
    assert ".env" in payload["forbiddenPaths"]
    assert len(payload["sensitiveFindings"]) == 1
    assert payload["productionReconciliation"]["status"] == "Mismatch"
