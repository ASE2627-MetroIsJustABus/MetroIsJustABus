"""Modular release candidate and requirement coverage reviewer for REL-01 (MET-187)."""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

REQ_MARKER_RE = re.compile(r'@pytest\.mark\.req\(\s*["\']([A-Z]+-\d+)["\']\s*\)')
REQ_ID_RE = re.compile(r"\b(?:FR|NFR)-\d{3}\b|\bA-\d{2}\b")
DECISION_IDS = [f"A-{i:02d}" for i in range(1, 15)]


class OptionalDisposition(StrEnum):
    """Explicit disposition for Should (S) and Could (C) requirements."""

    IMPLEMENTED = "Implemented"
    DEFERRED = "Deferred"
    EXCLUDED = "Excluded"


class ReleaseVerdict(StrEnum):
    """Release readiness gate verdict."""

    BLOCKED = "BLOCKED"
    READY_FOR_TEAM_REVIEW = "READY_FOR_TEAM_REVIEW"


@dataclass(frozen=True)
class DecisionRecord:
    """Observed repository coverage for one A-01..A-14 assumption decision."""

    decision_id: str
    recorded: bool
    files: list[str]


@dataclass(frozen=True)
class CoverageSummary:
    """Aggregated counts of requirement tests, evidence documents, and decisions."""

    total_req_tests: int
    total_evidence_docs: int
    recorded_decisions: int
    total_decisions: int
    must_pending_count: int | None


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the REL-01 release candidate review script."""
    parser = argparse.ArgumentParser(description="Review release candidate readiness and requirement coverage (REL-01).")
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--candidate-sha", default=None, help="Candidate git commit SHA (defaults to HEAD).")
    parser.add_argument(
        "--matrix-csv",
        type=Path,
        default=None,
        help="Optional path to traceability matrix.csv (defaults to docs/traceability/matrix.csv if present).",
    )
    parser.add_argument("--out-md", type=Path, default=None, help="Optional output path for Markdown review report.")
    parser.add_argument("--out-json", type=Path, default=None, help="Optional output path for JSON summary report.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if the release candidate verdict is BLOCKED.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def resolve_candidate_sha(repo_root: Path, explicit_sha: str | None) -> str:
    """Resolve the candidate git commit SHA from CLI argument or git HEAD."""
    if explicit_sha:
        return explicit_sha
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() or "unknown"


def scan_req_marked_tests(repo_root: Path) -> dict[str, list[str]]:
    """Scan Python test files for @pytest.mark.req markers and map IDs to file paths."""
    mapping: dict[str, set[str]] = defaultdict(set)
    for top_dir in ("apps", "packages", "simulators", "tests"):
        base = repo_root / top_dir
        if not base.exists():
            continue
        for py_file in base.rglob("*.py"):
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            for match in REQ_MARKER_RE.finditer(content):
                mapping[match.group(1)].add(py_file.relative_to(repo_root).as_posix())
    return {req_id: sorted(paths) for req_id, paths in sorted(mapping.items())}


def scan_decision_records(repo_root: Path) -> list[DecisionRecord]:
    """Check which A-01..A-14 decisions have recorded markdown files in the repository."""
    candidate_dirs = [repo_root / ".ai" / "steering" / "decisions", repo_root / "docs" / "decisions"]
    decision_files: list[Path] = []
    for folder in candidate_dirs:
        if folder.exists():
            decision_files.extend(sorted(folder.glob("*.md")))

    records: list[DecisionRecord] = []
    for decision_id in DECISION_IDS:
        compact_id = decision_id.lower().replace("-", "")
        matched = [
            path.relative_to(repo_root).as_posix()
            for path in decision_files
            if decision_id.lower() in path.name.lower() or compact_id in path.name.lower()
        ]
        records.append(DecisionRecord(decision_id=decision_id, recorded=len(matched) > 0, files=matched))
    return records


def scan_evidence_documents(repo_root: Path) -> dict[str, list[str]]:
    """Index requirement IDs referenced inside verification, benchmark, and deploy docs."""
    mapping: dict[str, set[str]] = defaultdict(set)
    for rel_dir in ("docs/testing", "docs/benchmarks", "docs/deploy", "docs/architecture", "docs/decisions"):
        base = repo_root / rel_dir
        if not base.exists():
            continue
        for doc_file in base.rglob("*.md"):
            content = doc_file.read_text(encoding="utf-8", errors="ignore")
            for match in REQ_ID_RE.finditer(content):
                mapping[match.group(0)].add(doc_file.relative_to(repo_root).as_posix())
    return {req_id: sorted(paths) for req_id, paths in sorted(mapping.items())}


def scan_journey_evidence(repo_root: Path) -> list[str]:
    """List integrated E2E and system verification evidence files present in docs/testing."""
    testing_dir = repo_root / "docs" / "testing"
    if not testing_dir.exists():
        return []
    return sorted(
        path.relative_to(repo_root).as_posix()
        for path in testing_dir.glob("*.md")
        if path.name.startswith(("e2e-", "nfr-", "fr-", "data01-", "a12-"))
    )


def load_traceability_rows(matrix_csv_path: Path | None) -> list[dict[str, str]]:
    """Load rows from docs/traceability/matrix.csv when the matrix file is present."""
    if matrix_csv_path is None or not matrix_csv_path.exists():
        return []
    with matrix_csv_path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def count_pending_must_requirements(rows: Sequence[dict[str, str]]) -> int | None:
    """Count Must (M) requirements marked pending in the traceability matrix, if loaded."""
    if not rows:
        return None
    pending = 0
    for row in rows:
        pri = (row.get("pri") or row.get("Pri") or "").strip().upper()
        state = (row.get("state") or row.get("State") or "").strip().lower()
        if pri == "M" and state == "pending":
            pending += 1
    return pending


def classify_optional_disposition(
    priority: str,
    *,
    has_tests: bool,
    has_evidence: bool,
    is_excluded: bool,
) -> OptionalDisposition:
    """Classify a Should (S) or Could (C) requirement as Implemented, Deferred, or Excluded."""
    _ = priority  # Preserved for caller clarity; source priorities are never mutated.
    if is_excluded:
        return OptionalDisposition.EXCLUDED
    if has_tests or has_evidence:
        return OptionalDisposition.IMPLEMENTED
    return OptionalDisposition.DEFERRED


def collect_open_blockers(
    repo_root: Path,
    decisions: Sequence[DecisionRecord],
    matrix_csv_path: Path | None,
) -> list[str]:
    """Identify objective release-gate blockers from repository artefacts."""
    blockers: list[str] = []
    if matrix_csv_path is None or not matrix_csv_path.exists():
        blockers.append(
            "Traceability matrix (`docs/traceability/matrix.csv`, MET-173 / NFR-087) is not yet merged on this branch."
        )
    missing_decisions = [d.decision_id for d in decisions if not d.recorded]
    if missing_decisions:
        blockers.append(f"Unrecorded assumption decisions in repo: {', '.join(missing_decisions)}.")
    if not (repo_root / "docs" / "ai-evidence" / "log.csv").exists():
        blockers.append("Missing `docs/ai-evidence/log.csv`.")
    return blockers


def evaluate_release_readiness(
    summary: CoverageSummary,
    *,
    open_blockers: Sequence[str],
) -> tuple[ReleaseVerdict, list[str]]:
    """Compute the REL-01 release gate verdict and list all blocking reasons."""
    reasons = list(open_blockers)
    if summary.must_pending_count is not None and summary.must_pending_count > 0:
        reasons.append(f"{summary.must_pending_count} Must (M) requirement(s) remain pending in the traceability matrix.")
    if reasons:
        return ReleaseVerdict.BLOCKED, reasons
    return ReleaseVerdict.READY_FOR_TEAM_REVIEW, []


def format_release_review_markdown(
    *,
    candidate_sha: str,
    summary: CoverageSummary,
    decisions: Sequence[DecisionRecord],
    open_blockers: Sequence[str],
    verdict: ReleaseVerdict,
    blocker_reasons: Sequence[str],
    journey_evidence: Sequence[str],
) -> str:
    """Format the REL-01 release candidate review report as Markdown."""
    lines = [
        "# Final Release Candidate & Requirement Coverage Review (REL-01)",
        "",
        f"- **Linear Issue:** [MET-187](https://linear.app/metroisjustabus-ase/issue/MET-187)",
        f"- **Candidate Commit:** `{candidate_sha}`",
        f"- **Gate Verdict:** **{verdict.value}**",
        "",
        "---",
        "",
        "## 1. Requirement & Evidence Coverage Snapshot",
        "",
        f"- **Requirements with `@pytest.mark.req(...)` tests:** {summary.total_req_tests}",
        f"- **Requirements referenced in verification/benchmark/deploy docs:** {summary.total_evidence_docs}",
        f"- **Assumption decisions with repository records:** {summary.recorded_decisions} / {summary.total_decisions}",
        (
            f"- **Pending Must (M) requirements in traceability matrix:** {summary.must_pending_count}"
            if summary.must_pending_count is not None
            else "- **Pending Must (M) requirements in traceability matrix:** Pending (`docs/traceability/matrix.csv` not yet merged from MET-173)"
        ),
        "",
        "---",
        "",
        "## 2. Assumption Decisions (`A-01` to `A-14`)",
        "",
        "| Decision | Repo Record | Files |",
        "|---|---|---|",
    ]
    for record in decisions:
        status = "Recorded" if record.recorded else "Pending"
        files_text = ", ".join(f"`{f}`" for f in record.files) if record.files else "—"
        lines.append(f"| {record.decision_id} | {status} | {files_text} |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Integrated Journeys & Verification Evidence",
            "",
        ]
    )
    if journey_evidence:
        for path in journey_evidence:
            lines.append(f"- `{path}`")
    else:
        lines.append("- None found under `docs/testing/`.")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. Open Blockers & Release Outcome",
            "",
        ]
    )
    if blocker_reasons:
        for reason in blocker_reasons:
            lines.append(f"- **BLOCKER:** {reason}")
    elif open_blockers:
        for blocker in open_blockers:
            lines.append(f"- **BLOCKER:** {blocker}")
    else:
        lines.append("- No automated blockers detected; ready for final team sign-off.")
    lines.append("")
    return "\n".join(lines)


def build_release_report_dict(
    *,
    candidate_sha: str,
    summary: CoverageSummary,
    decisions: Sequence[DecisionRecord],
    verdict: ReleaseVerdict,
    blocker_reasons: Sequence[str],
    journey_evidence: Sequence[str],
) -> dict[str, Any]:
    """Serialize the REL-01 release candidate review into a JSON-friendly dictionary."""
    return {
        "candidateSha": candidate_sha,
        "verdict": verdict.value,
        "summary": {
            "totalReqTests": summary.total_req_tests,
            "totalEvidenceDocs": summary.total_evidence_docs,
            "recordedDecisions": summary.recorded_decisions,
            "totalDecisions": summary.total_decisions,
            "mustPendingCount": summary.must_pending_count,
        },
        "decisions": [
            {"id": d.decision_id, "recorded": d.recorded, "files": d.files} for d in decisions
        ],
        "blockerReasons": list(blocker_reasons),
        "journeyEvidence": list(journey_evidence),
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the REL-01 release candidate review and write requested Markdown/JSON reports."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    candidate_sha = resolve_candidate_sha(repo_root, args.candidate_sha)
    default_matrix = repo_root / "docs" / "traceability" / "matrix.csv"
    matrix_csv = args.matrix_csv if args.matrix_csv is not None else (default_matrix if default_matrix.exists() else None)

    req_tests = scan_req_marked_tests(repo_root)
    evidence_docs = scan_evidence_documents(repo_root)
    decisions = scan_decision_records(repo_root)
    journey_evidence = scan_journey_evidence(repo_root)
    matrix_rows = load_traceability_rows(matrix_csv)

    summary = CoverageSummary(
        total_req_tests=len(req_tests),
        total_evidence_docs=len(evidence_docs),
        recorded_decisions=sum(1 for d in decisions if d.recorded),
        total_decisions=len(decisions),
        must_pending_count=count_pending_must_requirements(matrix_rows),
    )
    open_blockers = collect_open_blockers(repo_root, decisions, matrix_csv)
    verdict, blocker_reasons = evaluate_release_readiness(summary, open_blockers=open_blockers)

    markdown = format_release_review_markdown(
        candidate_sha=candidate_sha,
        summary=summary,
        decisions=decisions,
        open_blockers=open_blockers,
        verdict=verdict,
        blocker_reasons=blocker_reasons,
        journey_evidence=journey_evidence,
    )
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(markdown, encoding="utf-8")

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        payload = build_release_report_dict(
            candidate_sha=candidate_sha,
            summary=summary,
            decisions=decisions,
            verdict=verdict,
            blocker_reasons=blocker_reasons,
            journey_evidence=journey_evidence,
        )
        args.out_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if args.check and verdict == ReleaseVerdict.BLOCKED:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
