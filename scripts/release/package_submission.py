"""Modular final source code and engineering artefact packager for DEL-01 (MET-188)."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import zipfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REQUIRED_ARTEFACT_GROUPS = (
    "AGENTS.md",
    "README.md",
    "apps/",
    "packages/",
    "simulators/",
    "scripts/",
    "contracts/",
    "deploy/",
    ".github/workflows/",
    ".ai/",
    "docs/",
)

FORBIDDEN_EXACT_NAMES = {".env", ".env.local", ".env.prod", ".env.dev"}
FORBIDDEN_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx")
EXCLUDED_WALK_DIRS = {".git", "__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules"}


@dataclass(frozen=True)
class PackageManifest:
    """Structured manifest describing packaged artefacts, checks, and pending deliverables."""

    version_id: str
    total_files: int
    group_counts: dict[str, int]
    missing_groups: list[str]
    forbidden_paths: list[str]
    external_deliverables: list[dict[str, str]]
    archive_path: str | None
    archive_sha256: str | None


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the DEL-01 final submission packager."""
    parser = argparse.ArgumentParser(description="Package and verify final source code and engineering artefacts (DEL-01).")
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--version-id", default=None, help="Explicit version identifier (defaults to git rev-parse).")
    parser.add_argument("--skip-git", action="store_true", help="List files via directory walk instead of git ls-files.")
    parser.add_argument("--out-md", type=Path, default=None, help="Output Markdown manifest path.")
    parser.add_argument("--out-json", type=Path, default=None, help="Output JSON manifest path.")
    parser.add_argument("--out-zip", type=Path, default=None, help="Optional output zip archive path.")
    parser.add_argument("--report-ref", default=None, help="Reference or path to the final DEL-03 report.")
    parser.add_argument("--video-url", default=None, help="Link to the DEL-04 ten-minute demonstration video.")
    parser.add_argument("--prod-version", default=None, help="Final deployed production version / commit SHA (DEL-02).")
    parser.add_argument("--submission-url", default=None, help="Course submission receipt or upload link.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if required artefact groups are missing or forbidden paths are present.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def resolve_version_id(repo_root: Path, explicit_version: str | None) -> str:
    """Resolve the repository version identifier from CLI or git HEAD."""
    if explicit_version:
        return explicit_version
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() or "unknown"


def list_candidate_files(repo_root: Path, *, skip_git: bool = False) -> list[str]:
    """List repository relative file paths using git ls-files or a filtered directory walk."""
    if not skip_git:
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return sorted(line.strip() for line in proc.stdout.splitlines() if line.strip())

    paths: list[str] = []
    for item in repo_root.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(repo_root).as_posix()
        if any(part in EXCLUDED_WALK_DIRS for part in item.relative_to(repo_root).parts):
            continue
        paths.append(rel)
    return sorted(paths)


def is_forbidden_secret_path(relative_path: str) -> bool:
    """Return True if a relative path matches credential, secret, or private key patterns."""
    normalized = relative_path.replace("\\", "/").strip("/")
    parts = normalized.split("/")
    filename = parts[-1]
    if filename.endswith(".env.example"):
        return False
    if "secrets" in parts:
        return True
    if filename in FORBIDDEN_EXACT_NAMES:
        return True
    return filename.endswith(FORBIDDEN_SUFFIXES)


def scan_forbidden_paths(relative_paths: Sequence[str]) -> list[str]:
    """Return sorted relative paths that match forbidden credential or secret patterns."""
    return sorted(path for path in relative_paths if is_forbidden_secret_path(path))


def filter_package_files(relative_paths: Sequence[str]) -> list[str]:
    """Filter out forbidden secret paths so only safe artefacts are packaged."""
    return [path for path in relative_paths if not is_forbidden_secret_path(path)]


def check_required_artefact_groups(relative_paths: Sequence[str]) -> list[str]:
    """Return any required deliverable groups that have no matching file in relative_paths."""
    missing: list[str] = []
    for group in REQUIRED_ARTEFACT_GROUPS:
        if group.endswith("/"):
            present = any(path.startswith(group) for path in relative_paths)
        else:
            present = group in relative_paths
        if not present:
            missing.append(group)
    return missing


def summarize_group_counts(relative_paths: Sequence[str]) -> dict[str, int]:
    """Count packaged files per required deliverable group."""
    counts: Counter[str] = Counter()
    for group in REQUIRED_ARTEFACT_GROUPS:
        if group.endswith("/"):
            counts[group] = sum(1 for path in relative_paths if path.startswith(group))
        else:
            counts[group] = sum(1 for path in relative_paths if path == group)
    return dict(counts)


def compute_file_sha256(file_path: Path) -> str:
    """Compute the hexadecimal SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_submission_archive(
    repo_root: Path,
    *,
    relative_paths: Sequence[str],
    out_zip: Path,
) -> tuple[int, str]:
    """Create a deterministic zip archive of vetted relative_paths and return (count, sha256)."""
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in sorted(relative_paths):
            full_path = repo_root / rel
            if not full_path.is_file():
                continue
            info = zipfile.ZipInfo(rel, date_time=(2026, 12, 9, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, full_path.read_bytes())
            written += 1
    return written, compute_file_sha256(out_zip)


def check_pending_external_deliverables(
    *,
    report_ref: str | None,
    video_url: str | None,
    prod_version: str | None,
    submission_url: str | None,
) -> list[dict[str, str]]:
    """Build status entries for external deliverables without fabricating missing receipts."""
    items = [
        ("DEL-03 Final Report", report_ref),
        ("DEL-04 10-Minute Demo Video", video_url),
        ("DEL-02 Production Deployed Version", prod_version),
        ("DEL-01 Course Submission Receipt", submission_url),
    ]
    return [
        {
            "item": name,
            "status": "Recorded" if value else "Pending",
            "reference": value or "Pending",
        }
        for name, value in items
    ]


def format_package_manifest_markdown(manifest: PackageManifest) -> str:
    """Render the DEL-01 package manifest and verification checklist as Markdown."""
    lines = [
        "# Final Source Code & Engineering Artefacts Package Manifest (DEL-01)",
        "",
        f"- **Linear Issue:** [MET-188](https://linear.app/metroisjustabus-ase/issue/MET-188)",
        f"- **Version Identifier:** `{manifest.version_id}`",
        f"- **Total Packaged Files:** {manifest.total_files}",
        f"- **Archive:** `{manifest.archive_path}`" if manifest.archive_path else "- **Archive:** Not generated (manifest-only run)",
        f"- **Archive SHA-256:** `{manifest.archive_sha256}`" if manifest.archive_sha256 else "- **Archive SHA-256:** N/A",
        "",
        "---",
        "",
        "## 1. Deliverable Categories Included",
        "",
        "| Category | Files | Status |",
        "|---|---|---|",
    ]
    for group, count in manifest.group_counts.items():
        status = "Present" if count > 0 else "Missing"
        lines.append(f"| `{group}` | {count} | {status} |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 2. Build, Test & Operational Entrypoints",
            "",
            "- **Build & CI Gates:** `scripts/ci-check.sh`, `.github/workflows/ci.yml`",
            "- **Deployment & Host Setup:** `deploy/stack/dev.yml`, `scripts/infra/setup-dev-host.sh`, `docs/deploy/dev-host-setup.md`, `docs/deploy/dev-environment.md`",
            "- **Interface Contracts:** `contracts/` (OpenAPI & AsyncAPI schemas)",
            "- **Evidence & Traceability:** `docs/ai-evidence/log.csv`, `docs/ai-evidence/analysis-01.md`, `docs/release/rel-01-release-candidate-review.md`",
            "",
            "---",
            "",
            "## 3. Credential & Secret Path Check",
            "",
            f"- **Forbidden credential/secret paths detected:** {len(manifest.forbidden_paths)}",
        ]
    )
    if manifest.forbidden_paths:
        for path in manifest.forbidden_paths:
            lines.append(f"  - `{path}`")
    else:
        lines.append("  - None (all `.env.example` templates preserved; no `.env`, `.pem`, `.key`, or `secrets/` paths included).")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. External Deliverables & Submission Reconciliation",
            "",
            "| Deliverable | Status | Reference |",
            "|---|---|---|",
        ]
    )
    for item in manifest.external_deliverables:
        lines.append(f"| {item['item']} | {item['status']} | {item['reference']} |")
    lines.append("")
    return "\n".join(lines)


def manifest_to_dict(manifest: PackageManifest) -> dict[str, Any]:
    """Serialize a PackageManifest instance to a JSON-friendly dictionary."""
    return {
        "versionId": manifest.version_id,
        "totalFiles": manifest.total_files,
        "groupCounts": manifest.group_counts,
        "missingGroups": manifest.missing_groups,
        "forbiddenPaths": manifest.forbidden_paths,
        "externalDeliverables": manifest.external_deliverables,
        "archivePath": manifest.archive_path,
        "archiveSha256": manifest.archive_sha256,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the DEL-01 packaging check and write requested manifest and archive outputs."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    version_id = resolve_version_id(repo_root, args.version_id)
    candidate_files = list_candidate_files(repo_root, skip_git=args.skip_git)
    forbidden_paths = scan_forbidden_paths(candidate_files)
    vetted_files = filter_package_files(candidate_files)
    missing_groups = check_required_artefact_groups(vetted_files)
    group_counts = summarize_group_counts(vetted_files)
    external_deliverables = check_pending_external_deliverables(
        report_ref=args.report_ref,
        video_url=args.video_url,
        prod_version=args.prod_version,
        submission_url=args.submission_url,
    )

    archive_path_str: str | None = None
    archive_sha256: str | None = None
    packaged_count = len(vetted_files)
    if args.out_zip is not None:
        packaged_count, archive_sha256 = build_submission_archive(
            repo_root,
            relative_paths=vetted_files,
            out_zip=args.out_zip,
        )
        archive_path_str = args.out_zip.as_posix()

    manifest = PackageManifest(
        version_id=version_id,
        total_files=packaged_count,
        group_counts=group_counts,
        missing_groups=missing_groups,
        forbidden_paths=forbidden_paths,
        external_deliverables=external_deliverables,
        archive_path=archive_path_str,
        archive_sha256=archive_sha256,
    )

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(format_package_manifest_markdown(manifest), encoding="utf-8")
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(manifest_to_dict(manifest), indent=2) + "\n", encoding="utf-8")

    if args.check and (missing_groups or forbidden_paths):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
