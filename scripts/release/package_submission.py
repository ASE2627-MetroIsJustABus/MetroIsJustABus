"""Modular final source code and engineering artefact packager for DEL-01 (MET-188)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import zipfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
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

DOCUMENTED_ENTRYPOINTS = (
    "scripts/ci-check.sh",
    ".github/workflows/ci.yml",
    ".github/workflows/promote-prod.yml",
    "deploy/promotion-gates.yml",
    "deploy/compose/compose.yml",
    "deploy/stack/dev.yml",
    "deploy/stack/prod.override.yml",
    "docs/deploy/dev-host-setup.md",
    "docs/deploy/dev-environment.md",
    "docs/deploy/production-promotion.md",
    "docs/architecture/behaviour-models.md",
    "docs/architecture/data-lifecycles.json",
    "docs/architecture/entity-ownership.json",
    "docs/ai-evidence/README.md",
    "docs/ai-evidence/log.csv",
    "docs/ai-evidence/analysis-01.md",
    "docs/traceability/matrix.md",
    "docs/release/rel-01-release-candidate-review.md",
)

FORBIDDEN_EXACT_NAMES = {".env", ".env.local", ".env.prod", ".env.dev"}
FORBIDDEN_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx")
EXCLUDED_WALK_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
}
BINARY_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".svgz",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".zip",
    ".tar",
    ".gz",
    ".whl",
    ".pyc",
    ".pyo",
    ".sqlite3",
    ".db",
    ".pdf",
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}|localhost)")
PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{20,})\b")),
)
ALLOWED_SYSTEM_EMAILS = {"notifications@metroisjustabus.pt"}
ALLOWED_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "localhost",
    "users.noreply.github.com",
}
ALLOWED_EMAIL_DOMAIN_SUFFIXES = (
    ".invalid",
    ".example",
    ".test",
    ".local",
    ".localhost",
    ".example.com",
    ".example.org",
    ".example.net",
    ".users.noreply.github.com",
)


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
    sensitive_findings: list[dict[str, Any]] = field(default_factory=list)
    missing_entrypoints: list[str] = field(default_factory=list)
    production_reconciliation: dict[str, str] = field(default_factory=dict)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the DEL-01 final submission packager."""
    parser = argparse.ArgumentParser(
        description="Package and verify final source code and engineering artefacts (DEL-01)."
    )
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--version-id", default=None, help="Explicit version identifier (defaults to git rev-parse).")
    parser.add_argument(
        "--skip-git", action="store_true", help="List files via directory walk instead of git ls-files."
    )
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
        help=(
            "Exit non-zero if required artefact groups, forbidden paths, sensitive content, "
            "or production-version mismatches are present."
        ),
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
            return sorted({line.strip() for line in proc.stdout.splitlines() if line.strip()})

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


def is_allowed_synthetic_email(email_or_domain: str) -> bool:
    """Return True when an email address or domain is a reserved synthetic, system sender, or noreply placeholder."""
    lowered = email_or_domain.lower().strip(".")
    if lowered in ALLOWED_SYSTEM_EMAILS:
        return True
    domain = lowered.split("@", 1)[1] if "@" in lowered else lowered
    return domain in ALLOWED_EMAIL_DOMAINS or domain.endswith(ALLOWED_EMAIL_DOMAIN_SUFFIXES)


def is_probably_text_file(file_path: Path) -> bool:
    """Return True when file_path exists, has a non-binary suffix, and contains no null bytes."""
    if not file_path.is_file() or file_path.suffix.lower() in BINARY_SUFFIXES:
        return False
    try:
        sample = file_path.read_bytes()[:4096]
    except OSError:
        return False
    return b"\x00" not in sample


def scan_sensitive_content(repo_root: Path, relative_paths: Sequence[str]) -> list[dict[str, Any]]:
    """Scan packaged text files for non-synthetic personal emails, private key headers, or token patterns."""
    findings: list[dict[str, Any]] = []
    for rel in sorted(relative_paths):
        full_path = repo_root / rel
        if not is_probably_text_file(full_path):
            continue
        try:
            lines = full_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue

        for line_no, raw_line in enumerate(lines, start=1):
            line = raw_line.replace("\\n", " ").replace("\\r", " ").replace("\\t", " ")
            for match in EMAIL_RE.finditer(line):
                matched_email = match.group(0).lower()
                domain = match.group(1).lower()
                if not is_allowed_synthetic_email(matched_email):
                    findings.append(
                        {
                            "path": rel,
                            "line": line_no,
                            "category": "non_synthetic_email",
                            "detail": f"Redacted email address at domain @{domain}",
                        }
                    )
            if PRIVATE_KEY_HEADER_RE.search(line):
                findings.append(
                    {
                        "path": rel,
                        "line": line_no,
                        "category": "private_key_material",
                        "detail": "PEM private key header detected",
                    }
                )
            for category, pattern in TOKEN_PATTERNS:
                if pattern.search(line):
                    findings.append(
                        {
                            "path": rel,
                            "line": line_no,
                            "category": category,
                            "detail": f"Potential {category} credential token detected",
                        }
                    )
    return findings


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


def verify_documented_entrypoints(relative_paths: Sequence[str]) -> list[str]:
    """Return documented build, test, model, deployment, and evidence entrypoints missing from relative_paths."""
    present = set(relative_paths)
    return [path for path in DOCUMENTED_ENTRYPOINTS if path not in present]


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


def reconcile_production_version(package_version: str, prod_version: str | None) -> dict[str, str]:
    """Compare the packaged revision against the deployed DEL-02 production version when supplied."""
    normalized_pkg = package_version.strip()
    if not prod_version or not prod_version.strip():
        return {
            "status": "Pending",
            "packageVersion": normalized_pkg,
            "productionVersion": "Pending",
            "detail": "DEL-02 production deployment is pending (no deployed production version supplied).",
        }

    normalized_prod = prod_version.strip()
    shorter = min(len(normalized_pkg), len(normalized_prod))
    matches = normalized_pkg == normalized_prod or (
        shorter >= 7 and (normalized_pkg.startswith(normalized_prod) or normalized_prod.startswith(normalized_pkg))
    )
    if matches:
        return {
            "status": "Matched",
            "packageVersion": normalized_pkg,
            "productionVersion": normalized_prod,
            "detail": "Packaged version matches the deployed DEL-02 production version.",
        }
    return {
        "status": "Mismatch",
        "packageVersion": normalized_pkg,
        "productionVersion": normalized_prod,
        "detail": f"Packaged version '{normalized_pkg}' does not match production version '{normalized_prod}'.",
    }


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
    archive_line = (
        f"- **Archive:** `{manifest.archive_path}`"
        if manifest.archive_path
        else "- **Archive:** Not generated (manifest-only run)"
    )
    sha_line = (
        f"- **Archive SHA-256:** `{manifest.archive_sha256}`"
        if manifest.archive_sha256
        else "- **Archive SHA-256:** N/A"
    )
    lines = [
        "# Final Source Code & Engineering Artefacts Package Manifest (DEL-01)",
        "",
        "- **Linear Issue:** [MET-188](https://linear.app/metroisjustabus-ase/issue/MET-188)",
        f"- **Version Identifier:** `{manifest.version_id}`",
        f"- **Total Packaged Files:** {manifest.total_files}",
        archive_line,
        sha_line,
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
            "## 2. Build, Test, Model & Operational Entrypoints",
            "",
            "- **Build & CI Gates:** `scripts/ci-check.sh`, `.github/workflows/ci.yml`, "
            "`.github/workflows/promote-prod.yml`, `deploy/promotion-gates.yml`",
            "- **Deployment & Host Setup:** `deploy/compose/compose.yml`, `deploy/stack/dev.yml`, "
            "`deploy/stack/prod.override.yml`, `scripts/infra/setup-dev-host.sh`, "
            "`docs/deploy/dev-host-setup.md`, `docs/deploy/dev-environment.md`, "
            "`docs/deploy/production-promotion.md`",
            "- **Architecture & Behaviour Models:** `docs/architecture/behaviour-models.md`, "
            "`docs/architecture/data-lifecycles.json`, `docs/architecture/entity-ownership.json`",
            "- **Interface Contracts:** `contracts/` (OpenAPI & AsyncAPI schemas)",
            "- **Evidence & Traceability:** `docs/ai-evidence/README.md`, `docs/ai-evidence/log.csv`, "
            "`docs/ai-evidence/analysis-01.md`, `docs/traceability/matrix.md`, "
            "`docs/release/rel-01-release-candidate-review.md`",
            f"- **Missing Documented Entrypoints:** {len(manifest.missing_entrypoints)}",
        ]
    )
    for entry in manifest.missing_entrypoints:
        lines.append(f"  - `{entry}`")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Credential, Secret Path & Personal Data (PII) Check",
            "",
            f"- **Forbidden credential/secret paths detected:** {len(manifest.forbidden_paths)}",
        ]
    )
    if manifest.forbidden_paths:
        for path in manifest.forbidden_paths:
            lines.append(f"  - `{path}`")
    else:
        lines.append(
            "  - None (all `.env.example` templates preserved; no `.env`, `.pem`, `.key`, or `secrets/` paths included)."
        )

    lines.append(f"- **Sensitive content / PII findings detected:** {len(manifest.sensitive_findings)}")
    if manifest.sensitive_findings:
        for finding in manifest.sensitive_findings:
            lines.append(f"  - `{finding['path']}:{finding['line']}` [{finding['category']}] {finding['detail']}")
    else:
        lines.append(
            "  - None (no non-synthetic personal emails, private key headers, or hardcoded cloud/GitHub tokens found)."
        )

    reconcile = manifest.production_reconciliation or {
        "status": "Pending",
        "detail": "DEL-02 production deployment is pending.",
    }
    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. External Deliverables & Production Reconciliation",
            "",
            f"- **Production Version Reconciliation:** `{reconcile['status']}` — {reconcile['detail']}",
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
        "missingEntrypoints": manifest.missing_entrypoints,
        "forbiddenPaths": manifest.forbidden_paths,
        "sensitiveFindings": manifest.sensitive_findings,
        "productionReconciliation": manifest.production_reconciliation,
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
    sensitive_findings = scan_sensitive_content(repo_root, vetted_files)
    missing_groups = check_required_artefact_groups(vetted_files)
    missing_entrypoints = verify_documented_entrypoints(vetted_files)
    group_counts = summarize_group_counts(vetted_files)
    production_reconciliation = reconcile_production_version(version_id, args.prod_version)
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
        sensitive_findings=sensitive_findings,
        missing_entrypoints=missing_entrypoints,
        production_reconciliation=production_reconciliation,
    )

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(format_package_manifest_markdown(manifest), encoding="utf-8")
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(manifest_to_dict(manifest), indent=2) + "\n", encoding="utf-8")

    has_check_failure = bool(
        missing_groups or forbidden_paths or sensitive_findings or production_reconciliation.get("status") == "Mismatch"
    )
    if args.check and has_check_failure:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
