"""Modular release candidate and requirement coverage reviewer for REL-01 (MET-187)."""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

REQ_MARKER_RE = re.compile(r'@pytest\.mark\.req\(\s*["\']([A-Z]+-\d+)["\']\s*\)')
REQ_ID_RE = re.compile(r"\b(?:FR|NFR)-\d{3}\b|\bA-\d{2}\b")
DECISION_IDS = [f"A-{i:02d}" for i in range(1, 15)]
COMPLETE_MUST_STATES = {"done-with-evidence"}

JOURNEY_SPECS: tuple[tuple[str, str, str, str | None], ...] = (
    (
        "E2E-05",
        "normal",
        "docs/testing/e2e-05-subscriptions-disruptions-notifications.md",
        None,
    ),
    (
        "E2E-06",
        "failure",
        "docs/testing/e2e-06-notification-outage-recovery.md",
        None,
    ),
    (
        "E2E-07",
        "security",
        "docs/testing/e2e-07-staff-auth-and-passenger-isolation.md",
        None,
    ),
    (
        "DATA-01",
        "failure",
        "docs/testing/data01-deterministic-fixtures.md",
        "docs/testing/data01-final.json",
    ),
    (
        "NFR-001",
        "normal",
        "docs/testing/nfr-001-distributed-architecture.md",
        None,
    ),
    (
        "NFR-002",
        "normal",
        "docs/testing/nfr-002-component-boundaries.md",
        "docs/testing/nfr-002-review-fixed-verified.json",
    ),
    (
        "NFR-003",
        "deployment",
        "docs/testing/nfr-003-independent-components.md",
        "docs/testing/nfr-003-independent-components/results.json",
    ),
    (
        "NFR-004",
        "security",
        "docs/testing/nfr-004-private-interfaces.md",
        "docs/testing/nfr-004-local.json",
    ),
    (
        "NFR-010",
        "normal",
        "docs/testing/nfr-010-sync-async.md",
        "docs/testing/nfr-010-sync-async/results.json",
    ),
    (
        "NFR-012",
        "failure",
        "docs/testing/nfr-012-timeouts.md",
        "docs/testing/nfr-012-timeouts/final/results.json",
    ),
    (
        "NFR-013",
        "failure",
        "docs/testing/nfr-013-retry-safety.md",
        None,
    ),
    (
        "NFR-014",
        "failure",
        "docs/testing/nfr-014-message-ordering.md",
        None,
    ),
    (
        "NFR-015",
        "failure",
        "docs/testing/nfr-015-consistency.md",
        "docs/testing/nfr-015-consistency/results.json",
    ),
    (
        "NFR-020",
        "failure",
        "docs/testing/nfr-020-component-isolation.md",
        "docs/testing/nfr-020-component-isolation.json",
    ),
    (
        "NFR-022",
        "failure",
        "docs/testing/nfr-022-duplicate-effects.md",
        "docs/testing/met98-worktree-validation.json",
    ),
    (
        "NFR-053",
        "security",
        "docs/testing/nfr-053-service-authentication.md",
        "docs/testing/nfr-053-final.json",
    ),
    (
        "NFR-071",
        "normal",
        "docs/testing/nfr-071-health-metrics.md",
        "docs/testing/nfr-071-health-metrics/results.json",
    ),
    (
        "NFR-072",
        "failure",
        "docs/testing/nfr-072-failure-detection.md",
        "docs/testing/nfr-072-failure-detection/final/results.json",
    ),
    (
        "NFR-083",
        "normal",
        "docs/testing/nfr-083-interface-contracts.md",
        "docs/testing/nfr-083-final.json",
    ),
    (
        "NFR-096",
        "deployment",
        "docs/testing/nfr-096-containerisation.md",
        "docs/testing/nfr-096-containerisation.json",
    ),
)

OPTIONAL_SCOPE_NOTES: dict[str, dict[str, Any]] = {
    "FR-022": {
        "force_deferred": True,
        "rationale": (
            "Only decision A-14 is recorded; docs/testing/nfr-055-security.md notes the passenger profile "
            "endpoint is not implemented in core-backend yet."
        ),
        "impact": "Passengers cannot view or edit contact profile details via API/UI in this candidate.",
    },
    "FR-023": {
        "force_deferred": True,
        "rationale": (
            "A-14 records identity edit constraints and A-09 (history retention) remains open; no deletion "
            "endpoint or automated test exists."
        ),
        "impact": "Self-service account deletion and cross-service anonymisation remain unavailable.",
    },
    "FR-053": {
        "force_deferred": True,
        "rationale": (
            "ADR A-11 approves the coarse public crowding policy, but docs/testing/a11-public-crowding-review.md "
            "states historical algorithm, rules, and API/UI implementation remain prerequisites."
        ),
        "impact": "Passengers and visitors do not receive historical expected-crowding levels on public views.",
    },
    "FR-076": {
        "is_excluded": True,
        "rationale": (
            "Listed under 'Future Features (v2+)' ('Scheduled future-dated network changes') in "
            ".ai/steering/product.md; no implementation or tests exist in v1."
        ),
        "impact": "Staff network/schedule changes apply directly; future-dated cutovers are out of v1 scope.",
    },
    "NFR-040": {
        "force_deferred": True,
        "rationale": (
            "A-10 defines the dataset and offered-load profile (tests/performance/test_a10_profile.py), but "
            "docs/benchmarks/a10-review.md records that read latency targets and benchmarks remain open."
        ),
        "impact": "Read latency p95 (<500 ms proposed) is not yet benchmarked under A-10 load.",
    },
    "NFR-043": {
        "force_deferred": True,
        "rationale": (
            "A-10 defines the offered-load profile, but docs/benchmarks/a10-review.md states peak-load "
            "targets and compliance remain unverified."
        ),
        "impact": "System behaviour and headroom under peak-load saturation are unverified.",
    },
    "NFR-062": {
        "force_deferred": True,
        "rationale": (
            "Portuguese localisation is listed under 'Future Features (v2+)' in .ai/steering/product.md; "
            "only English i18n conventions are defined without automated verification."
        ),
        "impact": "Multi-language UI switching is deferred beyond v1; UI stays English-only.",
    },
}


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
    status: str = ""
    matrix_state: str = ""


@dataclass(frozen=True)
class MustRequirementAssessment:
    """Verification status of one Must (M) requirement against the traceability matrix and repo files."""

    req_id: str
    linear_issue: str
    title: str
    components: list[str]
    linear_status: str
    matrix_state: str
    tests_in_ci: list[str]
    tests_not_in_ci: list[str]
    evidence_docs: list[str]
    has_passing_evidence: bool
    scope_conflict_resolved: bool = False
    gap_reason: str = ""


@dataclass(frozen=True)
class OptionalDispositionRecord:
    """Explicit Implemented/Deferred/Excluded disposition with rationale and impact for Should/Could items."""

    req_id: str
    priority: str
    title: str
    linear_status: str
    matrix_state: str
    disposition: OptionalDisposition
    rationale: str
    impact: str


@dataclass(frozen=True)
class JourneyVerificationRecord:
    """Observed verification outcome for an integrated normal, failure, security, or deployment journey."""

    journey_id: str
    kind: str
    doc_path: str
    result_path: str | None
    outcome: str
    details: str


@dataclass(frozen=True)
class TechnicalReviewAssessment:
    """Structured Criterion 3 assessment across decisions, architecture, contracts, ops, and defects."""

    decisions_summary: dict[str, Any]
    architecture_tradeoffs: list[dict[str, str]]
    original_brief_obligations: dict[str, Any]
    contract_compatibility: dict[str, Any]
    secrets_and_persistence: dict[str, Any]
    monitoring_and_recovery: dict[str, Any]
    unresolved_defects: list[dict[str, str]]


@dataclass(frozen=True)
class BuildArtefactInventory:
    """Recorded candidate commit, container image artefacts, and accepted release limitations."""

    candidate_sha: str
    matrix_source_commit: str
    images: list[dict[str, str]]
    promotion_gates_configured: bool
    accepted_limitations: list[str]


@dataclass(frozen=True)
class CoverageSummary:
    """Aggregated counts of requirement tests, evidence documents, and decisions."""

    total_req_tests: int
    total_evidence_docs: int
    recorded_decisions: int
    total_decisions: int
    must_pending_count: int | None
    total_fr_nfr: int = 0
    must_total_count: int = 0
    must_done_count: int = 0
    must_state_counts: dict[str, int] = field(default_factory=dict)
    optional_disposition_counts: dict[str, int] = field(default_factory=dict)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the REL-01 release candidate review script."""
    parser = argparse.ArgumentParser(
        description="Review release candidate readiness and requirement coverage (REL-01)."
    )
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--candidate-sha", default=None, help="Candidate git commit SHA (defaults to HEAD).")
    parser.add_argument(
        "--matrix-csv",
        type=Path,
        default=None,
        help="Optional path to traceability matrix.csv (defaults to docs/traceability/matrix.csv if present).",
    )
    parser.add_argument(
        "--refresh-matrix",
        action="store_true",
        help="Regenerate docs/traceability/matrix.csv and matrix.md via build_matrix.py before reviewing.",
    )
    parser.add_argument(
        "--matrix-commit",
        default="origin/main",
        help="Git ref passed to scripts/traceability/build_matrix.py when --refresh-matrix is set.",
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


def refresh_traceability_matrix(repo_root: Path, commit_ref: str = "origin/main") -> None:
    """Regenerate docs/traceability/matrix.md and matrix.csv using scripts/traceability/build_matrix.py."""
    script = repo_root / "scripts" / "traceability" / "build_matrix.py"
    if not script.exists():
        raise FileNotFoundError(f"Traceability generator not found: {script}")
    subprocess.run(
        [sys.executable, str(script), "--commit", commit_ref],
        cwd=repo_root,
        check=True,
    )


def normalize_priority(raw: str) -> str:
    """Normalise legacy (`M`/`S`/`C`) and matrix (`Must`/`Should`/`Could`) priority labels."""
    cleaned = raw.strip()
    upper = cleaned.upper()
    if upper in {"M", "MUST"}:
        return "Must"
    if upper in {"S", "SHOULD"}:
        return "Should"
    if upper in {"C", "COULD"}:
        return "Could"
    return cleaned or "not labelled"


def split_semicolon_field(raw: str | None) -> list[str]:
    """Split semicolon-delimited matrix cell values, preserving order and dropping blanks."""
    if not raw:
        return []
    return [part.strip() for part in raw.split(";") if part.strip()]


def _row_priority(row: dict[str, str]) -> str:
    raw = row.get("priority") or row.get("Priority") or row.get("pri") or row.get("Pri") or ""
    return normalize_priority(raw)


def _row_state(row: dict[str, str]) -> str:
    return (row.get("state") or row.get("State") or "").strip()


def _row_id(row: dict[str, str]) -> str:
    return (row.get("id") or row.get("ID") or "").strip()


def _is_fr_or_nfr(req_id: str) -> bool:
    return req_id.startswith(("FR-", "NFR-"))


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


def enrich_decision_records(
    decisions: Sequence[DecisionRecord],
    matrix_rows: Sequence[dict[str, str]],
) -> list[DecisionRecord]:
    """Attach Linear status and matrix state from docs/traceability/matrix.csv to A-01..A-14 records."""
    by_id = {_row_id(row): row for row in matrix_rows if _row_id(row).startswith("A-")}
    enriched: list[DecisionRecord] = []
    for record in decisions:
        row = by_id.get(record.decision_id, {})
        enriched.append(
            DecisionRecord(
                decision_id=record.decision_id,
                recorded=record.recorded,
                files=record.files,
                status=(row.get("linear_status") or ("Recorded" if record.recorded else "Pending")).strip(),
                matrix_state=_row_state(row),
            )
        )
    return enriched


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
        if path.name.startswith(("e2e-", "nfr-", "fr-", "data01-", "a11-", "a12-"))
    )


def _summarize_json_result(result_file: Path) -> tuple[str, str]:
    """Extract verification outcome and summary details from a JSON evidence artefact."""
    try:
        payload = json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return "failed", f"Unreadable JSON artefact: {exc}"

    if not isinstance(payload, dict):
        return "documented", f"Recorded in {result_file.name}"

    raw_result = str(payload.get("result") or payload.get("status") or "").strip().lower()
    checks = payload.get("checks")
    finished = payload.get("finished_at") or payload.get("started_at") or ""
    suffix = f" ({finished})" if finished else ""

    if raw_result in {"passed", "pass", "converged", "ok"}:
        if isinstance(checks, list):
            passed = sum(
                1
                for c in checks
                if isinstance(c, dict)
                and (c.get("passed") is True or str(c.get("result") or "").strip().lower() in {"pass", "passed", "ok"})
            )
            return "passed", f"{raw_result}; {passed}/{len(checks)} checks passed{suffix}"
        return "passed", f"result={raw_result}{suffix}"
    if raw_result in {"failed", "fail", "error"}:
        return "failed", f"result={raw_result}{suffix}"

    # Structured multi-scenario JSON files (e.g., nfr-010, nfr-012, nfr-071) without top-level result
    scenario_keys = [k for k in payload if k not in {"started_at", "finished_at", "project", "requirement"}]
    return "documented", f"Recorded {len(scenario_keys)} scenario section(s){suffix}"


def verify_journey_evidence(repo_root: Path) -> list[JourneyVerificationRecord]:
    """Verify integrated normal, failure, security, and deployment journey artefacts and results."""
    records: list[JourneyVerificationRecord] = []
    seen_docs: set[str] = set()

    for journey_id, kind, doc_rel, json_rel in JOURNEY_SPECS:
        doc_path = repo_root / doc_rel
        json_path = (repo_root / json_rel) if json_rel else None
        if not doc_path.exists() and (json_path is None or not json_path.exists()):
            continue
        seen_docs.add(doc_rel)
        if json_path is not None and json_path.exists():
            outcome, details = _summarize_json_result(json_path)
            records.append(
                JourneyVerificationRecord(
                    journey_id=journey_id,
                    kind=kind,
                    doc_path=doc_rel,
                    result_path=json_rel,
                    outcome=outcome,
                    details=details,
                )
            )
        else:
            content = doc_path.read_text(encoding="utf-8", errors="ignore")
            outcome = "passed" if "100% passed" in content.lower() else "documented"
            records.append(
                JourneyVerificationRecord(
                    journey_id=journey_id,
                    kind=kind,
                    doc_path=doc_rel,
                    result_path=None,
                    outcome=outcome,
                    details="Markdown scenario & test references recorded (no standalone JSON artefact).",
                )
            )

    for rel in scan_journey_evidence(repo_root):
        if rel not in seen_docs:
            records.append(
                JourneyVerificationRecord(
                    journey_id=Path(rel).stem.upper(),
                    kind="normal",
                    doc_path=rel,
                    result_path=None,
                    outcome="documented",
                    details="Verification report present in docs/testing/.",
                )
            )
    return records


def load_traceability_rows(matrix_csv_path: Path | None) -> list[dict[str, str]]:
    """Load rows from docs/traceability/matrix.csv when the matrix file is present."""
    if matrix_csv_path is None or not matrix_csv_path.exists():
        return []
    with matrix_csv_path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def count_pending_must_requirements(rows: Sequence[dict[str, str]]) -> int | None:
    """Count Must (M) requirements that have not reached Done-with-evidence in the matrix."""
    if not rows:
        return None
    pending = 0
    for row in rows:
        req_id = _row_id(row)
        if req_id and not _is_fr_or_nfr(req_id):
            continue
        if _row_priority(row) == "Must" and _row_state(row).lower() not in COMPLETE_MUST_STATES:
            pending += 1
    return pending


def _describe_must_gap(
    matrix_state: str,
    existing_ci_tests: Sequence[str],
    not_ci_tests: Sequence[str],
    existing_evidence: Sequence[str],
) -> str:
    state_lower = matrix_state.lower()
    if state_lower == "pending" and not existing_ci_tests and not not_ci_tests:
        return "Pending implementation and automated tests"
    if not existing_ci_tests and not_ci_tests:
        return "Tests exist outside CI; missing CI test execution and/or evidence doc"
    if not existing_ci_tests and not existing_evidence:
        return "Missing CI tests and docs/testing evidence"
    if not existing_evidence:
        return f"{matrix_state or 'Incomplete'}: missing docs/testing evidence"
    if not existing_ci_tests:
        return f"{matrix_state or 'Incomplete'}: missing CI test coverage"
    return f"Matrix state is {matrix_state or 'Pending'}"


def evaluate_must_requirements(
    rows: Sequence[dict[str, str]],
    *,
    repo_root: Path,
    req_tests: dict[str, list[str]],
    evidence_docs: dict[str, list[str]],
) -> tuple[list[MustRequirementAssessment], dict[str, int]]:
    """Evaluate every Must (M) FR/NFR row in the traceability matrix against repository artefacts."""
    assessments: list[MustRequirementAssessment] = []
    state_counts: Counter[str] = Counter()

    for row in rows:
        req_id = _row_id(row)
        if not req_id or not _is_fr_or_nfr(req_id) or _row_priority(row) != "Must":
            continue

        matrix_state = _row_state(row) or "Pending"
        state_counts[matrix_state] += 1

        tests_ci = split_semicolon_field(row.get("tests_in_ci"))
        if not tests_ci and req_id in req_tests:
            tests_ci = list(req_tests[req_id])
        tests_not_ci = split_semicolon_field(row.get("tests_not_in_ci"))

        ev_docs = split_semicolon_field(row.get("evidence_docs"))
        if not ev_docs and req_id in evidence_docs:
            ev_docs = [p for p in evidence_docs[req_id] if p.startswith("docs/testing/")]

        existing_ci = [p for p in tests_ci if (repo_root / p).exists()]
        existing_ev = [p for p in ev_docs if (repo_root / p).exists()]
        has_passing = matrix_state.lower() in COMPLETE_MUST_STATES and len(existing_ci) > 0 and len(existing_ev) > 0
        gap_reason = "" if has_passing else _describe_must_gap(matrix_state, existing_ci, tests_not_ci, existing_ev)

        assessments.append(
            MustRequirementAssessment(
                req_id=req_id,
                linear_issue=(row.get("linear_issue") or "").strip(),
                title=(row.get("title") or "").strip(),
                components=split_semicolon_field(row.get("components")),
                linear_status=(row.get("linear_status") or "").strip(),
                matrix_state=matrix_state,
                tests_in_ci=tests_ci,
                tests_not_in_ci=tests_not_ci,
                evidence_docs=ev_docs,
                has_passing_evidence=has_passing,
                scope_conflict_resolved=False,
                gap_reason=gap_reason,
            )
        )

    return assessments, dict(sorted(state_counts.items()))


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


def _optional_rationale_and_impact(
    req_id: str,
    priority: str,
    disposition: OptionalDisposition,
    *,
    title: str,
    components: Sequence[str],
    tests_ci: Sequence[str],
    evidence_docs: Sequence[str],
    linear_status: str,
    note: dict[str, Any] | None,
) -> tuple[str, str]:
    if note and "rationale" in note and "impact" in note:
        return str(note["rationale"]), str(note["impact"])

    comp_text = ", ".join(components) if components else "cross-cutting"
    if disposition == OptionalDisposition.IMPLEMENTED:
        if tests_ci and evidence_docs:
            rationale = (
                f"{len(tests_ci)} CI test file(s) and {len(evidence_docs)} evidence doc(s) "
                f"(Linear: {linear_status or 'Done'})."
            )
            impact = f"Delivered and verified in {comp_text}; enhances v1 capability without scope drift."
        else:
            rationale = (
                f"{len(tests_ci)} CI test file(s) present (Linear: {linear_status or 'Done'}); "
                "standalone docs/testing evidence file pending."
            )
            impact = f"Functionality implemented and tested in CI for {comp_text}; low residual documentation risk."
        return rationale, impact

    if disposition == OptionalDisposition.EXCLUDED:
        return (
            f"Explicitly excluded from v1 release scope ({priority}).",
            f"{title} is omitted from v1 ({comp_text}).",
        )

    return (
        f"No automated tests or runtime implementation verified (Linear: {linear_status or 'Backlog'}).",
        f"{title} ({priority}) is unavailable in this candidate for {comp_text}; no mandatory obligation breached.",
    )


def evaluate_optional_dispositions(
    rows: Sequence[dict[str, str]],
    *,
    repo_root: Path,
    req_tests: dict[str, list[str]],
    evidence_docs: dict[str, list[str]],
) -> list[OptionalDispositionRecord]:
    """Evaluate all Should and Could requirements with Implemented/Deferred/Excluded rationale and impact."""
    product_md = repo_root / ".ai" / "steering" / "product.md"
    product_text = product_md.read_text(encoding="utf-8", errors="ignore") if product_md.exists() else ""
    future_v2_section = (
        product_text.split("## Future Features (v2+)", 1)[-1] if "## Future Features (v2+)" in product_text else ""
    )

    records: list[OptionalDispositionRecord] = []
    for row in rows:
        req_id = _row_id(row)
        priority = _row_priority(row)
        if not req_id or priority not in {"Should", "Could"}:
            continue

        note = OPTIONAL_SCOPE_NOTES.get(req_id)
        tests_ci = split_semicolon_field(row.get("tests_in_ci")) or list(req_tests.get(req_id, []))
        tests_not_ci = split_semicolon_field(row.get("tests_not_in_ci"))
        ev_docs = split_semicolon_field(row.get("evidence_docs")) or [
            p for p in evidence_docs.get(req_id, []) if p.startswith("docs/testing/")
        ]
        matrix_state = _row_state(row) or "Pending"
        linear_status = (row.get("linear_status") or "").strip()
        title = (row.get("title") or "").strip()
        components = split_semicolon_field(row.get("components"))

        is_excluded = bool(note and note.get("is_excluded")) or (
            req_id == "FR-076" and "future-dated network changes" in future_v2_section.lower()
        )
        force_deferred = bool(note and note.get("force_deferred"))
        has_tests = not force_deferred and bool(tests_ci or tests_not_ci)
        has_evidence = not force_deferred and (matrix_state.lower() in COMPLETE_MUST_STATES)

        disposition = classify_optional_disposition(
            priority,
            has_tests=has_tests,
            has_evidence=has_evidence,
            is_excluded=is_excluded,
        )
        rationale, impact = _optional_rationale_and_impact(
            req_id,
            priority,
            disposition,
            title=title,
            components=components,
            tests_ci=tests_ci,
            evidence_docs=ev_docs,
            linear_status=linear_status,
            note=note,
        )
        records.append(
            OptionalDispositionRecord(
                req_id=req_id,
                priority=priority,
                title=title,
                linear_status=linear_status,
                matrix_state=matrix_state,
                disposition=disposition,
                rationale=rationale,
                impact=impact,
            )
        )
    return records


def _extract_unresolved_defects(repo_root: Path) -> list[dict[str, str]]:
    """Extract documented code-vs-spec differences and open security/operational defects."""
    defects: list[dict[str, str]] = []
    beh_path = repo_root / "docs" / "architecture" / "behaviour-models.md"
    if beh_path.exists():
        content = beh_path.read_text(encoding="utf-8", errors="ignore")
        if "## 6. Code versus spec differences" in content:
            sec6 = content.split("## 6. Code versus spec differences", 1)[1].split("## 7.", 1)[0]
            for line in sec6.splitlines():
                if line.startswith("|") and not line.startswith(("| #", "|---")):
                    parts = [p.strip() for p in line.strip("|").split("|")]
                    if len(parts) >= 5:
                        defects.append(
                            {
                                "source": "docs/architecture/behaviour-models.md",
                                "topic": parts[1],
                                "detail": f"Spec: {parts[2]} | Code: {parts[3]} ({parts[4]})",
                            }
                        )
        if "## 7. Open issues" in content:
            sec7 = content.split("## 7. Open issues", 1)[1]
            bullets: list[str] = []
            for raw_line in sec7.splitlines():
                if raw_line.startswith("- "):
                    bullets.append(raw_line[2:].strip())
                elif bullets and raw_line.startswith("  ") and raw_line.strip():
                    bullets[-1] = f"{bullets[-1]} {raw_line.strip()}"
            for bullet in bullets:
                if "Defects to fix in code:" in bullet or "Not implemented:" in bullet:
                    defects.append(
                        {
                            "source": "docs/architecture/behaviour-models.md",
                            "topic": "Open implementation / defect item",
                            "detail": bullet,
                        }
                    )

    sec_path = repo_root / "docs" / "testing" / "nfr-055-security.md"
    if sec_path.exists():
        for line in sec_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("|") and (
                "Deferred" in line or "Accepted, follow-up" in line or "Recorded, follow-up" in line
            ):
                parts = [p.strip() for p in line.strip("|").split("|")]
                if len(parts) >= 7:
                    defects.append(
                        {
                            "source": "docs/testing/nfr-055-security.md",
                            "topic": f"{parts[1]} ({parts[2]}) — {parts[3]}",
                            "detail": f"{parts[4]} [{parts[5]}]",
                        }
                    )
    return defects


def assess_technical_readiness(
    repo_root: Path,
    matrix_rows: Sequence[dict[str, str]],
    decisions: Sequence[DecisionRecord],
) -> TechnicalReviewAssessment:
    """Perform Criterion 3 review of decisions, architecture, contracts, secrets/persistence, ops, and defects."""
    assumptions_path = repo_root / ".ai" / "sdd" / "specs" / "domain-data-ownership" / "assumptions.md"
    assumptions_present = assumptions_path.exists()
    missing_decisions = [d.decision_id for d in decisions if not d.recorded]
    open_subitems = [
        "A-03: boarding attribution formula/weights remain unchosen for live trip occupancy.",
        "A-08: ticket validity scope (network-wide vs zone/line constraints) has no dedicated ADR.",
        "A-09: history retention TTL, purge, and anonymisation period remain undecided.",
        "A-10: dataset/load profile approved, but latency/error SLA thresholds remain unconfirmed.",
        "A-11: public historical crowding policy approved, but algorithm/freshness/UI remain open.",
    ]
    decisions_summary = {
        "recordedCount": sum(1 for d in decisions if d.recorded),
        "totalCount": len(decisions),
        "missingDecisionFiles": missing_decisions,
        "assumptionsRegisterPresent": assumptions_present,
        "openDecisionItems": open_subitems,
    }

    tradeoffs: list[dict[str, str]] = []
    if (repo_root / "docs" / "decisions" / "nfr-011-communication-protocols.md").exists():
        tradeoffs.append(
            {
                "area": "Communication protocols (NFR-011)",
                "summary": "Synchronous REST/JSON over HTTP for user queries/commands; asynchronous RabbitMQ topic exchange (metro.events) for domain events.",
                "source": "docs/decisions/nfr-011-communication-protocols.md",
            }
        )
    if (repo_root / "docs" / "testing" / "nfr-015-consistency.md").exists():
        tradeoffs.append(
            {
                "area": "Cross-component consistency (NFR-015)",
                "summary": "Transactional outbox + idempotent inbox tables per service instead of 2PC/sagas; strong consistency inside validation/purchase DBs, eventual consistency across consumers.",
                "source": "docs/testing/nfr-015-consistency.md",
            }
        )
    if (repo_root / "docs" / "architecture" / "entity-ownership.json").exists():
        tradeoffs.append(
            {
                "area": "Private data ownership (NFR-004, NFR-032)",
                "summary": "Dedicated PostgreSQL databases per service with UUID-only cross-service references; no shared schemas or foreign keys.",
                "source": "docs/architecture/entity-ownership.json",
            }
        )

    fr_nfr_rows = [r for r in matrix_rows if _is_fr_or_nfr(_row_id(r))]
    fr_count = sum(1 for r in fr_nfr_rows if _row_id(r).startswith("FR-"))
    nfr_count = sum(1 for r in fr_nfr_rows if _row_id(r).startswith("NFR-"))
    decision_count = sum(1 for r in matrix_rows if _row_id(r).startswith("A-"))
    must_rows = [r for r in fr_nfr_rows if _row_priority(r) == "Must"]
    must_done = sum(1 for r in must_rows if _row_state(r).lower() in COMPLETE_MUST_STATES)
    obligations = {
        "frCount": fr_count,
        "nfrCount": nfr_count,
        "totalFrNfr": len(fr_nfr_rows),
        "expectedFrNfr": 149,
        "decisionCount": decision_count,
        "expectedDecisions": 14,
        "mustTotal": len(must_rows),
        "mustDoneWithEvidence": must_done,
        "mustWithGaps": len(must_rows) - must_done,
        "waiverAllowed": False,
        "note": "Unresolved mandatory obligations cannot be waived; A-12 excludes optional v2 extensions only.",
    }

    openapi_files = (
        sorted(p.relative_to(repo_root).as_posix() for p in (repo_root / "contracts" / "openapi").glob("*.json"))
        if (repo_root / "contracts" / "openapi").exists()
        else []
    )
    event_schemas = (
        sorted(p.relative_to(repo_root).as_posix() for p in (repo_root / "contracts" / "events").glob("*.json"))
        if (repo_root / "contracts" / "events").exists()
        else []
    )
    contract_gaps: list[str] = []
    nfr011_doc = repo_root / "docs" / "decisions" / "nfr-011-communication-protocols.md"
    if nfr011_doc.exists():
        text = nfr011_doc.read_text(encoding="utf-8", errors="ignore")
        if "core" in text.lower() and "openapi" in text.lower():
            contract_gaps.append(
                "core-backend and notification-service OpenAPI schemas are served dynamically rather than committed as static files."
            )
    if (repo_root / "docs" / "testing" / "nfr-055-security.md").exists():
        contract_gaps.append(
            "payment-sim error responses use its contracted shape rather than the platform correlationId envelope."
        )
    contract_compat = {
        "openApiFiles": openapi_files,
        "eventContractFiles": event_schemas,
        "consistencyContractPresent": (repo_root / "contracts" / "events" / "consistency.md").exists(),
        "knownGaps": contract_gaps,
    }

    compose_exists = (repo_root / "deploy" / "compose" / "compose.yml").exists()
    dev_stack_exists = (repo_root / "deploy" / "stack" / "dev.yml").exists()
    prod_override_exists = (repo_root / "deploy" / "stack" / "prod.override.yml").exists()
    env_doc = repo_root / "docs" / "deploy" / "environments.md"
    prod_provisioned = False
    if env_doc.exists():
        env_text = env_doc.read_text(encoding="utf-8", errors="ignore").lower()
        prod_provisioned = (
            "prod environment is not provisioned" not in env_text and "prod does not exist yet" not in env_text
        )
    secrets_persistence = {
        "composeDefined": compose_exists,
        "devStackDefined": dev_stack_exists,
        "prodOverrideDefined": prod_override_exists,
        "gitleaksConfigured": (repo_root / ".gitleaks.toml").exists(),
        "prodEnvironmentProvisioned": prod_provisioned,
        "secretPattern": "*_FILE / Swarm & Compose file secrets (no plaintext secrets in git)",
        "persistenceVolumes": [
            "core-db-data",
            "ticketing-db-data",
            "notification-db-data",
            "occupancy-db-data",
            "payment-sim-data",
            "rabbitmq-data",
        ],
        "knownGaps": [
            "Production VM/Swarm is not provisioned yet (NFR-095 / MET-141).",
            "Only ticketing-service runs migrations as a pre-deploy job; other DB services migrate on container startup.",
        ],
    }

    alerts_path = repo_root / "observability" / "prometheus" / "alerts.yml"
    runbook_path = repo_root / "docs" / "operations" / "runbook.md"
    alert_names: list[str] = []
    if alerts_path.exists():
        alert_names = re.findall(r"alert:\s*([A-Za-z0-9_]+)", alerts_path.read_text(encoding="utf-8", errors="ignore"))
    monitoring_recovery = {
        "prometheusConfigured": (repo_root / "observability" / "prometheus" / "prometheus.yml").exists(),
        "alertsConfigured": sorted(set(alert_names)),
        "runbookPresent": runbook_path.exists(),
        "knownGaps": [
            "No centralised log aggregation (e.g., Loki); operators inspect per-container logs by correlation_id.",
            "payment-sim does not log X-Correlation-Id (docs/operations/runbook.md).",
            "No automated stack-wide rollback (only Swarm per-service rollback on update failure).",
        ],
    }

    return TechnicalReviewAssessment(
        decisions_summary=decisions_summary,
        architecture_tradeoffs=tradeoffs,
        original_brief_obligations=obligations,
        contract_compatibility=contract_compat,
        secrets_and_persistence=secrets_persistence,
        monitoring_and_recovery=monitoring_recovery,
        unresolved_defects=_extract_unresolved_defects(repo_root),
    )


def collect_build_artefacts_and_limitations(
    repo_root: Path,
    candidate_sha: str,
    matrix_rows: Sequence[dict[str, str]],
) -> BuildArtefactInventory:
    """Collect container image targets from CI config, traceability source SHA, and accepted limitations."""
    ci_path = repo_root / ".github" / "workflows" / "ci.yml"
    images: list[dict[str, str]] = []
    security_in_build_needs = False
    if ci_path.exists():
        lines = ci_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        in_build_images = False
        in_matrix_include = False
        for line in lines:
            if line.startswith("  build-images:"):
                in_build_images = True
                continue
            if in_build_images and re.match(r"^  [a-zA-Z0-9_-]+:", line):
                break
            if in_build_images:
                if line.strip() == "- security":
                    security_in_build_needs = True
                if re.match(r"^\s+include:\s*$", line):
                    in_matrix_include = True
                    continue
                if in_matrix_include and re.match(r"^\s+steps:\s*$", line):
                    in_matrix_include = False
                    continue
                if not in_matrix_include:
                    continue
                match = re.search(
                    r"-\s*(?:\{[^}]*\b(?:name|component):\s*|(?:name|component):\s*)([a-zA-Z0-9_-]+)", line
                )
                if match:
                    comp = match.group(1)
                    images.append(
                        {
                            "component": comp,
                            "image": f"ghcr.io/ase2627-metroisjustabus/metroisjustabus/{comp}:{candidate_sha}",
                            "status": "Defined in ci.yml build-images (built on CI push/PR)",
                        }
                    )

    source_commits = sorted({(r.get("source_commit") or "").strip() for r in matrix_rows if r.get("source_commit")})
    matrix_source_commit = source_commits[0] if source_commits else "unknown"

    limitations = [
        "A-04: Payment processing uses payment-sim rather than a real payment gateway.",
        "A-06: External notifications use sandboxed Mailpit SMTP; SMTP delivery is at-least-once and not guaranteed deduplicated after uncertain send.",
        "A-10: Academic dataset and load profile approved, but latency/error thresholds and peak-load compliance remain unconfirmed.",
        "A-11: Public coarse historical crowding policy approved, but algorithm/freshness rules and public API/UI remain incomplete.",
        "A-12: Issued-ticket transfers/gifting, business refunds, beneficiary purchase, and new interchange features are excluded from academic v1 scope.",
        "Production VM/Swarm is not yet provisioned; deployment verification covers local Compose and dev Swarm host exercise only.",
    ]
    if ci_path.exists() and not security_in_build_needs:
        limitations.append("CI security job (bandit/Trivy) is not currently wired into build-images.needs.")

    return BuildArtefactInventory(
        candidate_sha=candidate_sha,
        matrix_source_commit=matrix_source_commit,
        images=images,
        promotion_gates_configured=(repo_root / "deploy" / "promotion-gates.yml").exists(),
        accepted_limitations=limitations,
    )


def collect_open_blockers(
    repo_root: Path,
    decisions: Sequence[DecisionRecord],
    matrix_csv_path: Path | None,
    *,
    matrix_rows: Sequence[dict[str, str]] = (),
    must_assessments: Sequence[MustRequirementAssessment] = (),
    technical_review: TechnicalReviewAssessment | None = None,
) -> list[str]:
    """Identify objective release-gate blockers from repository artefacts."""
    blockers: list[str] = []
    if matrix_csv_path is None or not matrix_csv_path.exists():
        blockers.append(
            "Traceability matrix (`docs/traceability/matrix.csv`, MET-173 / NFR-087) is not yet present on this branch."
        )
    elif not matrix_rows:
        blockers.append("Traceability matrix (`docs/traceability/matrix.csv`) is empty.")
    else:
        fr_nfr_count = sum(1 for r in matrix_rows if _is_fr_or_nfr(_row_id(r)))
        decision_count = sum(1 for r in matrix_rows if _row_id(r).startswith("A-"))
        if fr_nfr_count != 149:
            blockers.append(f"Traceability matrix contains {fr_nfr_count} FR/NFR rows instead of the expected 149.")
        if decision_count != 14:
            blockers.append(f"Traceability matrix contains {decision_count} A-xx decision rows instead of 14.")

    missing_decisions = [d.decision_id for d in decisions if not d.recorded]
    if missing_decisions:
        blockers.append(f"Unrecorded assumption decisions in repo: {', '.join(missing_decisions)}.")
    if not (repo_root / "docs" / "ai-evidence" / "log.csv").exists():
        blockers.append("Missing `docs/ai-evidence/log.csv`.")

    if must_assessments:
        lacking = [m.req_id for m in must_assessments if not m.has_passing_evidence and not m.scope_conflict_resolved]
        if lacking:
            blockers.append(
                f"{len(lacking)} Must (M) requirement(s) lack verified Done-with-evidence coverage (examples: {', '.join(lacking[:8])})."
            )

    if technical_review is not None:
        if not technical_review.secrets_and_persistence.get("prodEnvironmentProvisioned", False):
            blockers.append("Production environment/VM is not yet provisioned (NFR-093 / NFR-095).")
        if technical_review.unresolved_defects:
            blockers.append(
                f"{len(technical_review.unresolved_defects)} unresolved code-vs-spec / security follow-up item(s) recorded."
            )

    return blockers


def evaluate_release_readiness(
    summary: CoverageSummary,
    *,
    open_blockers: Sequence[str],
) -> tuple[ReleaseVerdict, list[str]]:
    """Compute the REL-01 release gate verdict and list all blocking reasons."""
    reasons = list(open_blockers)
    if (
        summary.must_pending_count is not None
        and summary.must_pending_count > 0
        and not any("Must (M) requirement(s)" in reason for reason in reasons)
    ):
        reasons.append(
            f"{summary.must_pending_count} Must (M) requirement(s) remain non-complete in the traceability matrix."
        )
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
    must_assessments: Sequence[MustRequirementAssessment] = (),
    optional_dispositions: Sequence[OptionalDispositionRecord] = (),
    journey_verifications: Sequence[JourneyVerificationRecord] = (),
    technical_review: TechnicalReviewAssessment | None = None,
    artefacts: BuildArtefactInventory | None = None,
) -> str:
    """Format the REL-01 release candidate review report as Markdown."""
    lines = [
        "# Final Release Candidate & Requirement Coverage Review (REL-01)",
        "",
        "- **Linear Issue:** [MET-187](https://linear.app/metroisjustabus-ase/issue/MET-187)",
        f"- **Candidate Commit:** `{candidate_sha}`",
    ]
    if artefacts is not None:
        lines.append(f"- **Traceability Matrix Source Commit:** `{artefacts.matrix_source_commit}`")
    lines.extend(
        [
            f"- **Gate Verdict:** **{verdict.value}**",
            "",
            "---",
            "",
            "## 1. Requirement & Evidence Coverage Snapshot (Criterion 1)",
            "",
            f"- **Original FR/NFR rows in traceability matrix:** {summary.total_fr_nfr} (expected 149)",
            f"- **Requirements with `@pytest.mark.req(...)` tests:** {summary.total_req_tests}",
            f"- **Requirements referenced in verification/benchmark/deploy docs:** {summary.total_evidence_docs}",
            f"- **Assumption decisions with repository records:** {summary.recorded_decisions} / {summary.total_decisions}",
            f"- **Must (M) requirements total:** {summary.must_total_count}",
            f"- **Must (M) requirements verified with CI tests + evidence docs:** {summary.must_done_count}",
            (
                f"- **Must (M) requirements lacking full `Done-with-evidence`:** {summary.must_pending_count}"
                if summary.must_pending_count is not None
                else "- **Must (M) requirements lacking full `Done-with-evidence`:** Pending (`docs/traceability/matrix.csv` absent)"
            ),
        ]
    )
    if summary.must_state_counts:
        breakdown = ", ".join(f"{state}: {count}" for state, count in summary.must_state_counts.items())
        lines.append(f"- **Must (M) state breakdown:** {breakdown}")

    must_gaps = [m for m in must_assessments if not m.has_passing_evidence]
    if must_gaps:
        lines.extend(
            [
                "",
                "### Must (M) Requirements Without Full Passing Evidence",
                "",
                "| ID | Linear | State | CI Tests | Evidence Docs | Gap |",
                "|---|---|---|---|---|---|",
            ]
        )
        for item in must_gaps:
            ci_count = str(len(item.tests_in_ci))
            ev_count = str(len(item.evidence_docs))
            lines.append(
                f"| {item.req_id} | {item.linear_issue or '—'} | {item.matrix_state} | {ci_count} | {ev_count} | {item.gap_reason} |"
            )

    lines.extend(
        [
            "",
            "---",
            "",
            "## 2. Should & Could Dispositions (Criterion 2)",
            "",
        ]
    )
    if optional_dispositions:
        disp_summary = ", ".join(f"{k}: {v}" for k, v in summary.optional_disposition_counts.items())
        if disp_summary:
            lines.append(f"- **Optional disposition totals ({len(optional_dispositions)} total):** {disp_summary}")
            lines.append("")
        lines.extend(
            [
                "| ID | Priority | Title | Matrix State | Disposition | Rationale | Impact |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for rec in optional_dispositions:
            safe_title = rec.title.replace("|", "\\|")
            safe_rat = rec.rationale.replace("|", "\\|")
            safe_imp = rec.impact.replace("|", "\\|")
            lines.append(
                f"| {rec.req_id} | {rec.priority} | {safe_title} | {rec.matrix_state} | **{rec.disposition.value}** | {safe_rat} | {safe_imp} |"
            )
    else:
        lines.append("- No Should/Could rows loaded from traceability matrix.")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Assumption Decisions (`A-01` to `A-14`) & Technical Review (Criterion 3)",
            "",
            "| Decision | Repo Record | Linear / Matrix | Files |",
            "|---|---|---|---|",
        ]
    )
    for record in decisions:
        status = "Recorded" if record.recorded else "Pending"
        lin_state = f"{record.status or '—'} / {record.matrix_state or '—'}"
        files_text = ", ".join(f"`{f}`" for f in record.files) if record.files else "—"
        lines.append(f"| {record.decision_id} | {status} | {lin_state} | {files_text} |")

    if technical_review is not None:
        lines.extend(["", "### Architecture Trade-offs & Original-Brief Obligations", ""])
        for item in technical_review.architecture_tradeoffs:
            lines.append(f"- **{item['area']}** (`{item['source']}`): {item['summary']}")
        ob = technical_review.original_brief_obligations
        lines.append(
            f"- **Original brief coverage:** {ob['frCount']} FR + {ob['nfrCount']} NFR = {ob['totalFrNfr']} / "
            f"{ob['expectedFrNfr']} requirements; {ob['mustDoneWithEvidence']} / {ob['mustTotal']} Musts at `Done-with-evidence`. "
            f"{ob['note']}"
        )

        lines.extend(["", "### Contract Compatibility, Secrets/Persistence & Monitoring/Recovery", ""])
        cc = technical_review.contract_compatibility
        lines.append(
            f"- **Contracts:** {len(cc['openApiFiles'])} OpenAPI spec(s), {len(cc['eventContractFiles'])} event contract file(s), "
            f"consistency rules present={cc['consistencyContractPresent']}."
        )
        for gap in cc["knownGaps"]:
            lines.append(f"  - Contract gap: {gap}")
        sp = technical_review.secrets_and_persistence
        lines.append(
            f"- **Secrets & Persistence:** compose={sp['composeDefined']}, dev_stack={sp['devStackDefined']}, "
            f"prod_override={sp['prodOverrideDefined']}, gitleaks={sp['gitleaksConfigured']}, "
            f"prod_provisioned={sp['prodEnvironmentProvisioned']}; pattern: {sp['secretPattern']}."
        )
        for gap in sp["knownGaps"]:
            lines.append(f"  - Env/persistence gap: {gap}")
        mr = technical_review.monitoring_and_recovery
        lines.append(
            f"- **Monitoring & Recovery:** prometheus={mr['prometheusConfigured']}, runbook={mr['runbookPresent']}, "
            f"alerts={', '.join(mr['alertsConfigured']) or 'none'}."
        )
        for gap in mr["knownGaps"]:
            lines.append(f"  - Ops gap: {gap}")

        lines.extend(["", "### Unresolved Defects & Code-vs-Spec Differences", ""])
        if technical_review.unresolved_defects:
            for defect in technical_review.unresolved_defects:
                lines.append(f"- **{defect['topic']}** (`{defect['source']}`): {defect['detail']}")
        else:
            lines.append("- None recorded.")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. Integrated Journeys, Build Artefacts & Limitations (Criterion 4)",
            "",
        ]
    )
    if journey_verifications:
        lines.extend(
            [
                "| Journey / Check | Kind | Outcome | Evidence Doc | Result Artefact | Details |",
                "|---|---|---|---|---|---|",
            ]
        )
        for j in journey_verifications:
            res = f"`{j.result_path}`" if j.result_path else "—"
            safe_details = j.details.replace("|", "\\|")
            lines.append(f"| {j.journey_id} | {j.kind} | **{j.outcome}** | `{j.doc_path}` | {res} | {safe_details} |")
    elif journey_evidence:
        for path in journey_evidence:
            lines.append(f"- `{path}`")
    else:
        lines.append("- None found under `docs/testing/`.")

    if artefacts is not None:
        lines.extend(["", "### Candidate Build Artefacts", ""])
        lines.append(
            f"- **Promotion gates configured (`deploy/promotion-gates.yml`):** {artefacts.promotion_gates_configured}"
        )
        if artefacts.images:
            lines.extend(["", "| Component | Target Image Reference | Build Status |", "|---|---|---|"])
            for img in artefacts.images:
                lines.append(f"| {img['component']} | `{img['image']}` | {img['status']} |")
        lines.extend(["", "### Accepted Limitations", ""])
        for lim in artefacts.accepted_limitations:
            lines.append(f"- {lim}")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 5. Open Blockers & Release Outcome (Criterion 5)",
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
    must_assessments: Sequence[MustRequirementAssessment] = (),
    optional_dispositions: Sequence[OptionalDispositionRecord] = (),
    journey_verifications: Sequence[JourneyVerificationRecord] = (),
    technical_review: TechnicalReviewAssessment | None = None,
    artefacts: BuildArtefactInventory | None = None,
) -> dict[str, Any]:
    """Serialize the REL-01 release candidate review into a JSON-friendly dictionary."""
    payload: dict[str, Any] = {
        "candidateSha": candidate_sha,
        "verdict": verdict.value,
        "summary": {
            "totalFrNfr": summary.total_fr_nfr,
            "totalReqTests": summary.total_req_tests,
            "totalEvidenceDocs": summary.total_evidence_docs,
            "recordedDecisions": summary.recorded_decisions,
            "totalDecisions": summary.total_decisions,
            "mustTotalCount": summary.must_total_count,
            "mustDoneCount": summary.must_done_count,
            "mustPendingCount": summary.must_pending_count,
            "mustStateCounts": summary.must_state_counts,
            "optionalDispositionCounts": summary.optional_disposition_counts,
        },
        "decisions": [
            {
                "id": d.decision_id,
                "recorded": d.recorded,
                "status": d.status,
                "matrixState": d.matrix_state,
                "files": d.files,
            }
            for d in decisions
        ],
        "mustGaps": [
            {
                "id": m.req_id,
                "linearIssue": m.linear_issue,
                "matrixState": m.matrix_state,
                "ciTestCount": len(m.tests_in_ci),
                "evidenceDocCount": len(m.evidence_docs),
                "gapReason": m.gap_reason,
            }
            for m in must_assessments
            if not m.has_passing_evidence
        ],
        "optionalDispositions": [
            {
                "id": rec.req_id,
                "priority": rec.priority,
                "title": rec.title,
                "linearStatus": rec.linear_status,
                "matrixState": rec.matrix_state,
                "disposition": rec.disposition.value,
                "rationale": rec.rationale,
                "impact": rec.impact,
            }
            for rec in optional_dispositions
        ],
        "journeyVerifications": [
            {
                "id": j.journey_id,
                "kind": j.kind,
                "docPath": j.doc_path,
                "resultPath": j.result_path,
                "outcome": j.outcome,
                "details": j.details,
            }
            for j in journey_verifications
        ],
        "journeyEvidence": list(journey_evidence),
        "blockerReasons": list(blocker_reasons),
    }
    if technical_review is not None:
        payload["technicalReview"] = {
            "decisionsSummary": technical_review.decisions_summary,
            "architectureTradeoffs": technical_review.architecture_tradeoffs,
            "originalBriefObligations": technical_review.original_brief_obligations,
            "contractCompatibility": technical_review.contract_compatibility,
            "secretsAndPersistence": technical_review.secrets_and_persistence,
            "monitoringAndRecovery": technical_review.monitoring_and_recovery,
            "unresolvedDefects": technical_review.unresolved_defects,
        }
    if artefacts is not None:
        payload["artefacts"] = {
            "candidateSha": artefacts.candidate_sha,
            "matrixSourceCommit": artefacts.matrix_source_commit,
            "promotionGatesConfigured": artefacts.promotion_gates_configured,
            "images": artefacts.images,
            "acceptedLimitations": artefacts.accepted_limitations,
        }
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    """Run the REL-01 release candidate review and write requested Markdown/JSON reports."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    if args.refresh_matrix:
        refresh_traceability_matrix(repo_root, args.matrix_commit)

    candidate_sha = resolve_candidate_sha(repo_root, args.candidate_sha)
    default_matrix = repo_root / "docs" / "traceability" / "matrix.csv"
    matrix_csv = (
        args.matrix_csv if args.matrix_csv is not None else (default_matrix if default_matrix.exists() else None)
    )

    req_tests = scan_req_marked_tests(repo_root)
    evidence_docs = scan_evidence_documents(repo_root)
    matrix_rows = load_traceability_rows(matrix_csv)
    decisions = enrich_decision_records(scan_decision_records(repo_root), matrix_rows)
    journey_evidence = scan_journey_evidence(repo_root)
    journey_verifications = verify_journey_evidence(repo_root)

    must_assessments, must_state_counts = evaluate_must_requirements(
        matrix_rows,
        repo_root=repo_root,
        req_tests=req_tests,
        evidence_docs=evidence_docs,
    )
    optional_dispositions = evaluate_optional_dispositions(
        matrix_rows,
        repo_root=repo_root,
        req_tests=req_tests,
        evidence_docs=evidence_docs,
    )
    opt_counts = dict(sorted(Counter(rec.disposition.value for rec in optional_dispositions).items()))
    technical_review = assess_technical_readiness(repo_root, matrix_rows, decisions)
    artefacts = collect_build_artefacts_and_limitations(repo_root, candidate_sha, matrix_rows)

    fr_nfr_count = sum(1 for row in matrix_rows if _is_fr_or_nfr(_row_id(row)))
    must_done_count = sum(1 for item in must_assessments if item.has_passing_evidence)

    summary = CoverageSummary(
        total_req_tests=len(req_tests),
        total_evidence_docs=len(evidence_docs),
        recorded_decisions=sum(1 for d in decisions if d.recorded),
        total_decisions=len(decisions),
        must_pending_count=count_pending_must_requirements(matrix_rows),
        total_fr_nfr=fr_nfr_count,
        must_total_count=len(must_assessments),
        must_done_count=must_done_count,
        must_state_counts=must_state_counts,
        optional_disposition_counts=opt_counts,
    )
    open_blockers = collect_open_blockers(
        repo_root,
        decisions,
        matrix_csv,
        matrix_rows=matrix_rows,
        must_assessments=must_assessments,
        technical_review=technical_review,
    )
    verdict, blocker_reasons = evaluate_release_readiness(summary, open_blockers=open_blockers)

    markdown = format_release_review_markdown(
        candidate_sha=candidate_sha,
        summary=summary,
        decisions=decisions,
        open_blockers=open_blockers,
        verdict=verdict,
        blocker_reasons=blocker_reasons,
        journey_evidence=journey_evidence,
        must_assessments=must_assessments,
        optional_dispositions=optional_dispositions,
        journey_verifications=journey_verifications,
        technical_review=technical_review,
        artefacts=artefacts,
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
            must_assessments=must_assessments,
            optional_dispositions=optional_dispositions,
            journey_verifications=journey_verifications,
            technical_review=technical_review,
            artefacts=artefacts,
        )
        args.out_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if args.check and verdict == ReleaseVerdict.BLOCKED:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
