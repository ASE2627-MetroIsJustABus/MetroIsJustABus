"""Modular final report generator and completeness checker for DEL-03 (MET-190)."""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REQUIRED_REPORT_SECTIONS = (
    "1. Problem, Stakeholders, Assumptions & Requirements",
    "2. Domain, Data, Behaviour Models & Architecture Trade-offs",
    "3. Traceability & Deployed Version Identity",
    "4. AI Tools, Context, Autonomy & Verification Coverage",
    "5. Pipeline, Infrastructure, Security, Monitoring & Recovery",
    "6. Critical Analysis, Contributions, Effort & Limitations",
)

ASSUMPTION_DECISION_IDS = tuple(f"A-{idx:02d}" for idx in range(1, 15))
_PLACEHOLDER_TOKENS = frozenset({"pending", "todo", "tbd", "n/a", "none", "...", "---"})


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the DEL-03 final report builder."""
    parser = argparse.ArgumentParser(description="Build and validate the DEL-03 final report (MET-190).")
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--version-sha", default=None, help="Explicit git commit SHA label.")
    parser.add_argument("--prod-version", default=None, help="Deployed production version/SHA (Pending if omitted).")
    parser.add_argument("--out-md", type=Path, default=None, help="Output Markdown path for the final report.")
    parser.add_argument("--out-json", type=Path, default=None, help="Output JSON metadata summary path.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if any required report section is missing, empty, or placeholder-only.",
    )
    parser.add_argument(
        "--require-final",
        action="store_true",
        help="Exit non-zero if reportStatus is DRAFT (e.g. DEL-02 prod version or upstream blockers are open).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def resolve_report_version(repo_root: Path, explicit_sha: str | None) -> str:
    """Resolve the repository git short SHA or return the provided label."""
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


def _read_json_if_exists(path: Path) -> dict[str, Any] | None:
    """Load a JSON object from disk if the file exists and parses as a dict."""
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def collect_steering_and_decisions(repo_root: Path) -> list[str]:
    """List sorted markdown decision records under .ai/steering/decisions and docs/decisions."""
    files: list[str] = []
    for rel_dir in (".ai/steering/decisions", "docs/decisions"):
        folder = repo_root / rel_dir
        if folder.exists():
            files.extend(path.relative_to(repo_root).as_posix() for path in sorted(folder.glob("*.md")))
    return sorted(files)


def collect_decision_coverage(repo_root: Path) -> dict[str, Any]:
    """Identify which A-01..A-14 decisions are recorded versus pending, plus technical ADRs."""
    recorded_ids: set[str] = set()
    technical_adrs: list[str] = []

    for rel_path in collect_steering_and_decisions(repo_root):
        filename = Path(rel_path).stem
        matches = re.findall(r"(?:^|[^a-zA-Z0-9])a-?(\d{2})(?=[^0-9]|$)", filename, flags=re.IGNORECASE)
        if matches:
            for num in matches:
                decision_id = f"A-{int(num):02d}"
                if decision_id in ASSUMPTION_DECISION_IDS:
                    recorded_ids.add(decision_id)
        else:
            technical_adrs.append(rel_path)

    recorded = [d for d in ASSUMPTION_DECISION_IDS if d in recorded_ids]
    pending = [d for d in ASSUMPTION_DECISION_IDS if d not in recorded_ids]
    return {"recorded": recorded, "pending": pending, "technicalAdrs": technical_adrs}


def collect_architecture_and_specs(repo_root: Path) -> dict[str, list[str]]:
    """Inventory SDD feature spec directories, architecture docs, and interface contracts."""
    specs_dir = repo_root / ".ai" / "sdd" / "specs"
    specs = sorted(p.name for p in specs_dir.iterdir() if p.is_dir()) if specs_dir.exists() else []

    contracts_dir = repo_root / "contracts"
    contracts = (
        sorted(p.relative_to(repo_root).as_posix() for p in contracts_dir.rglob("*") if p.is_file())
        if contracts_dir.exists()
        else []
    )

    arch_dir = repo_root / "docs" / "architecture"
    architecture_docs = (
        sorted(p.relative_to(repo_root).as_posix() for p in arch_dir.iterdir() if p.is_file())
        if arch_dir.exists()
        else []
    )
    return {"specs": specs, "contracts": contracts, "architectureDocs": architecture_docs}


def collect_verification_evidence(repo_root: Path) -> dict[str, list[str]]:
    """Collect markdown evidence files across docs/testing, docs/benchmarks, docs/deploy, and docs/operations."""
    result: dict[str, list[str]] = {}
    for key, rel_dir in (
        ("testing", "docs/testing"),
        ("benchmarks", "docs/benchmarks"),
        ("deploy", "docs/deploy"),
        ("operations", "docs/operations"),
    ):
        folder = repo_root / rel_dir
        result[key] = (
            sorted(path.relative_to(repo_root).as_posix() for path in folder.glob("*.md")) if folder.exists() else []
        )
    return result


def collect_ai_evidence_metrics(log_csv_path: Path) -> dict[str, Any]:
    """Summarize docs/ai-evidence/log.csv counts and tool/model breakdowns without estimating unknowns."""
    empty: dict[str, Any] = {
        "totalRows": 0,
        "l3Rows": 0,
        "editedRows": 0,
        "minDate": "Pending",
        "maxDate": "Pending",
        "toolCounts": {},
        "toolModelCounts": {},
        "autonomyCounts": {},
        "interventionCounts": {},
        "knownDefectsRows": 0,
        "totalDefectsFound": 0,
        "knownReworkRows": 0,
        "totalReworkIterations": 0,
        "knownHumanMinutesRows": 0,
        "totalHumanMinutes": 0,
    }
    if not log_csv_path.exists():
        return empty

    with log_csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    dates = sorted(r.get("date", "").strip() for r in rows if r.get("date", "").strip())
    tool_counts: Counter[str] = Counter()
    tool_model_counts: Counter[str] = Counter()
    autonomy_counts: Counter[str] = Counter()
    intervention_counts: Counter[str] = Counter()
    known_defects = total_defects = 0
    known_rework = total_rework = 0
    known_minutes = total_minutes = 0

    for row in rows:
        tool = (row.get("tool") or "").strip() or "unknown"
        model = (row.get("model") or "").strip() or "unknown"
        autonomy = (row.get("autonomy") or "").strip() or "unknown"
        intervention = (row.get("human_intervention") or "").strip() or "unknown"
        tool_counts[tool] += 1
        tool_model_counts[f"{tool}/{model}"] += 1
        autonomy_counts[autonomy] += 1
        intervention_counts[intervention] += 1

        for field, kind in (
            ("defects_found", "defects"),
            ("rework_iterations", "rework"),
            ("human_minutes", "minutes"),
        ):
            raw = (row.get(field) or "").strip()
            if raw.isdigit():
                val = int(raw)
                if kind == "defects":
                    known_defects += 1
                    total_defects += val
                elif kind == "rework":
                    known_rework += 1
                    total_rework += val
                else:
                    known_minutes += 1
                    total_minutes += val

    return {
        "totalRows": len(rows),
        "l3Rows": autonomy_counts.get("L3", 0),
        "editedRows": intervention_counts.get("edited", 0),
        "minDate": dates[0] if dates else "Pending",
        "maxDate": dates[-1] if dates else "Pending",
        "toolCounts": dict(sorted(tool_counts.items())),
        "toolModelCounts": dict(sorted(tool_model_counts.items())),
        "autonomyCounts": dict(sorted(autonomy_counts.items())),
        "interventionCounts": dict(sorted(intervention_counts.items())),
        "knownDefectsRows": known_defects,
        "totalDefectsFound": total_defects,
        "knownReworkRows": known_rework,
        "totalReworkIterations": total_rework,
        "knownHumanMinutesRows": known_minutes,
        "totalHumanMinutes": total_minutes,
    }


def collect_release_and_traceability_summary(repo_root: Path) -> dict[str, Any]:
    """Load TRACE-01 matrix, REL-01 candidate review, and DEL-01 manifest summaries if present."""
    matrix_csv = repo_root / "docs" / "traceability" / "matrix.csv"
    traceability: dict[str, Any] = {"available": False, "totalRows": 0, "sourceCommit": "Pending"}
    if matrix_csv.is_file():
        with matrix_csv.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        source_commits = sorted(
            {(r.get("source_commit") or "").strip() for r in rows if (r.get("source_commit") or "").strip()}
        )
        traceability = {
            "available": True,
            "totalRows": len(rows),
            "sourceCommit": source_commits[0] if source_commits else "unknown",
        }

    rel_json = _read_json_if_exists(repo_root / "docs" / "release" / "rel-01-release-candidate-review.json")
    rel01: dict[str, Any] = {"available": False, "verdict": "Pending"}
    if rel_json is not None:
        summary = rel_json.get("summary") or {}
        rel01 = {
            "available": True,
            "candidateSha": rel_json.get("candidateSha", "unknown"),
            "verdict": rel_json.get("verdict", "Pending"),
            "totalFrNfr": summary.get("totalFrNfr", 0),
            "mustTotalCount": summary.get("mustTotalCount", 0),
            "mustStateCounts": summary.get("mustStateCounts", {}),
            "optionalDispositionCounts": summary.get("optionalDispositionCounts", {}),
            "recordedDecisions": summary.get("recordedDecisions", 0),
            "totalDecisions": summary.get("totalDecisions", 14),
        }

    del01_json = _read_json_if_exists(repo_root / "docs" / "release" / "del-01-package-manifest.json")
    del01: dict[str, Any] = {"available": False}
    if del01_json is not None:
        del01 = {
            "available": True,
            "versionId": del01_json.get("versionId", "unknown"),
            "totalFiles": del01_json.get("totalFiles", 0),
            "forbiddenPaths": len(del01_json.get("forbiddenPaths") or []),
            "sensitiveFindings": len(del01_json.get("sensitiveFindings") or []),
        }

    return {"traceability": traceability, "rel01": rel01, "del01": del01}


def _parse_contributions_table(contributions_path: Path) -> tuple[str, list[dict[str, str]]]:
    """Parse snapshot commit label and per-member table rows from docs/ai-evidence/contributions.md."""
    if not contributions_path.is_file():
        return "Pending", []

    text = contributions_path.read_text(encoding="utf-8")
    snapshot_match = re.search(r"Source commit:\s*\[`([^`]+)`\]", text)
    snapshot = snapshot_match.group(1) if snapshot_match else "unknown"

    members: list[dict[str, str]] = []
    in_table = False
    for line in text.splitlines():
        if line.startswith("| Member (GitHub handle) |"):
            in_table = True
            continue
        if in_table:
            if line.startswith("|---"):
                continue
            if not line.startswith("|"):
                break
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 7:
                members.append(
                    {
                        "member": cells[0],
                        "commits": cells[1],
                        "first": cells[2],
                        "last": cells[3],
                        "prs": cells[4],
                        "logRows": cells[5],
                        "recordedEffort": cells[6],
                    }
                )
    return snapshot, members


def collect_analysis_and_contributions(repo_root: Path) -> dict[str, Any]:
    """Load ANALYSIS-01 metrics and LOG-01 per-member contributions snapshot if present."""
    analysis_json = _read_json_if_exists(repo_root / "docs" / "ai-evidence" / "analysis-01.json")
    snapshot, members = _parse_contributions_table(repo_root / "docs" / "ai-evidence" / "contributions.md")
    return {
        "analysisAvailable": analysis_json is not None,
        "analysisHeadSha": (analysis_json or {}).get("headSha", "Pending"),
        "gitMetrics": (analysis_json or {}).get("gitMetrics", {}),
        "contributionsSnapshot": snapshot,
        "members": members,
    }


def collect_verification_policy(repo_root: Path) -> dict[str, Any]:
    """Load NFR-086 provisional coverage threshold and verification techniques if present."""
    policy = _read_json_if_exists(repo_root / "docs" / "testing" / "nfr-086-policy.json")
    if policy is None:
        return {"available": False, "minLineCoveragePercent": None, "techniqueCount": 0}
    return {
        "available": True,
        "minLineCoveragePercent": policy.get("min_line_coverage_percent"),
        "targetStatus": policy.get("target_status", "provisional"),
        "techniqueCount": len(policy.get("additional_verification_techniques") or []),
    }


def determine_report_status(
    *,
    prod_version: str | None,
    decision_coverage: dict[str, Any],
    release_summary: dict[str, Any],
) -> tuple[str, list[str]]:
    """Return ('DRAFT'|'FINAL', open_blockers) from production deployment and release/decision state."""
    blockers: list[str] = []
    if not prod_version or prod_version.strip().lower() == "pending":
        blockers.append("DEL-02 (`MET-189`) production deployment version is Pending.")

    pending_decisions = decision_coverage.get("pending") or []
    if pending_decisions:
        blockers.append(f"Pending assumption decisions in repository: {', '.join(pending_decisions)}.")

    rel01 = release_summary.get("rel01") or {}
    if not rel01.get("available"):
        blockers.append("REL-01 (`MET-187`) release candidate review summary is missing.")
    elif rel01.get("verdict") != "PASS":
        blockers.append(f"REL-01 (`MET-187`) gate verdict is {rel01.get('verdict')}.")

    return ("FINAL" if not blockers else "DRAFT"), blockers


def _is_substantive_section_body(body: str) -> bool:
    """Return True when a Markdown section body contains non-placeholder content."""
    for raw_line in body.splitlines():
        cleaned = raw_line.strip()
        if not cleaned or cleaned == "---":
            continue
        normalized = cleaned.lstrip("-* ").strip("`*_ ").lower()
        if normalized and normalized not in _PLACEHOLDER_TOKENS:
            return True
    return False


def check_report_completeness(
    report_text: str,
    *,
    required_sections: Sequence[str] = REQUIRED_REPORT_SECTIONS,
) -> list[str]:
    """Return any required DEL-03 sections that are missing, empty, or placeholder-only."""
    sections: dict[str, list[str]] = {}
    current_heading: str | None = None
    for line in report_text.splitlines():
        if line.startswith("## "):
            current_heading = line[3:].strip()
            sections.setdefault(current_heading, [])
        elif current_heading is not None:
            sections[current_heading].append(line)

    invalid: list[str] = []
    for section in required_sections:
        if section not in sections:
            invalid.append(section)
            continue
        if not _is_substantive_section_body("\n".join(sections[section])):
            invalid.append(section)
    return invalid


def _format_bullet_list(items: Sequence[str], *, empty_label: str = "Pending") -> list[str]:
    """Format a sequence of paths or labels as Markdown bullets."""
    if not items:
        return [f"- {empty_label}"]
    return [f"- `{item}`" for item in items]


def _format_kv_summary(counts: dict[str, int]) -> str:
    """Format a non-empty count dict as inline backticked key=count pairs."""
    if not counts:
        return "none recorded"
    return ", ".join(f"`{key}`={value}" for key, value in counts.items())


def _format_section_1(
    *,
    decisions: Sequence[str],
    decision_coverage: dict[str, Any],
    release_summary: dict[str, Any],
) -> list[str]:
    """Build Section 1 covering problem, stakeholders, ambiguities, decisions, and requirements."""
    pending_decisions = decision_coverage["pending"]
    pending_label = ", ".join(f"`{d}`" for d in pending_decisions) if pending_decisions else "None"
    rel01 = release_summary["rel01"]
    if rel01.get("available"):
        must_states = rel01.get("mustStateCounts") or {}
        opt_disp = rel01.get("optionalDispositionCounts") or {}
        req_line = (
            f"- **Requirements Baseline (`REL-01` / `TRACE-01`):** {rel01.get('totalFrNfr', 0)} original FR/NFRs "
            f"({rel01.get('mustTotalCount', 0)} Must: {_format_kv_summary(must_states)}); "
            f"optional Should/Could dispositions: {_format_kv_summary(opt_disp)}."
        )
    else:
        req_line = "- **Requirements Baseline:** Traceability/release summary not generated in this root."

    return [
        f"## {REQUIRED_REPORT_SECTIONS[0]}",
        "",
        "- **Problem & Stakeholders:** Urban bus network supporting passengers (consultation, ticket purchase, "
        "subscriptions, notifications), fixed entrance validators (ticket validation), and transit staff "
        "(network/schedule/disruption/ticket-type administration and audit).",
        "- **Steering & Product Boundaries:** Defined in `.ai/steering/product.md`, `.ai/steering/principles.md`, "
        "and `.ai/steering/conventions.md`.",
        f"- **Ambiguities, Conflicts & Assumption Decisions (`A-01`–`A-14`):** "
        f"{len(decision_coverage['recorded'])}/14 recorded in repo; pending assumptions: {pending_label}. "
        "`A-10` approves dataset/load profile while leaving latency/peak thresholds open; `A-11` approves coarse "
        "public crowding policy with algorithm/UI deferred; `docs/architecture/behaviour-models.md` (§6) records "
        "6 code-vs-spec differences (optional validation idempotency key, uncalled expiry/cancellation transitions, "
        "read-computed disruption status, direct-to-DLQ notification failures, 500 vs 503 on DB outage, missing "
        "DB-level `TicketStateChange` UPDATE/DELETE blocks).",
        req_line,
        "- **Recorded Decision Records (`A-xx` and technical ADRs):**",
        *_format_bullet_list(decisions),
    ]


def _format_section_2(
    *,
    arch_specs: dict[str, list[str]],
) -> list[str]:
    """Build Section 2 covering domain/data/behaviour models, interfaces, communication, and trade-offs."""
    return [
        f"## {REQUIRED_REPORT_SECTIONS[1]}",
        "",
        "- **Distributed Components:** `apps/core-backend`, `apps/ticketing-service`, `apps/occupancy-service`, "
        "`apps/notification-service`, `apps/web`, `packages/metro_common`, `simulators/payment-sim`, "
        "`simulators/disruption-sim`, `simulators/validator-sim`.",
        "- **Domain, Data & Ownership Models:** Dedicated PostgreSQL schemas per service with UUID-only "
        "cross-service references (`.ai/sdd/specs/domain-data-ownership/`, `docs/architecture/entity-ownership.json`) "
        "and separated stable vs operational lifecycles (`FR-105`, `docs/architecture/data-lifecycles.json`).",
        "- **Behaviour Models (`docs/architecture/behaviour-models.md`, `DES-02` / `MET-170`):** 5 interaction "
        "sequences (consultation, purchase, validation, boarding attribution, disruption-to-notification), 5 state "
        "models (`Purchase`, `Ticket`, `Disruption`, `OutboxEvent`, `NotificationRecord`), 4 failure sequences "
        "(lost-response retry, concurrent last-journey validation, notification outage/recovery, failed deployment "
        "recovery), plus `eventId`/`correlationId`/`Idempotency-Key` identities and consistency boundaries.",
        "- **Interfaces & Communication (`docs/decisions/nfr-011-communication-protocols.md`):** Synchronous REST/JSON "
        "for user queries/commands and validation; asynchronous RabbitMQ topic exchange (`metro.events`) with "
        "transactional outbox + idempotent inbox (`contracts/events/consistency.md`).",
        "- **Key Architecture Trade-offs:**",
        "  - *Database-per-service (`NFR-004`, `NFR-032`):* Prevents cross-service DB coupling and supports "
        "independent deploy/restart (`NFR-003`) at the cost of eventual consistency across projections.",
        "  - *Outbox + inbox vs 2PC/sagas (`NFR-015`, `NFR-022`):* Strong local ACID transactions for purchase and "
        "validation (`SELECT ... FOR UPDATE`), plus reconciler and inbox deduplication instead of distributed locks.",
        "- **Architecture Model Artefacts (`docs/architecture/`):**",
        *_format_bullet_list(arch_specs["architectureDocs"]),
        "- **SDD Feature Specs (`.ai/sdd/specs/`):**",
        *_format_bullet_list(arch_specs["specs"]),
        f"- **Versioned Interface Contracts (`contracts/`):** {len(arch_specs['contracts'])} "
        "contract/schema/generator files.",
    ]


def _format_section_3(
    *,
    version_sha: str,
    prod_version: str | None,
    release_summary: dict[str, Any],
) -> list[str]:
    """Build Section 3 covering end-to-end traceability and deployed version identity."""
    prod_label = (
        f"`{prod_version}`" if prod_version else "**Pending** (awaiting `MET-189` / `DEL-02` production deployment)"
    )
    trace = release_summary["traceability"]
    rel01 = release_summary["rel01"]
    del01 = release_summary["del01"]

    trace_line = (
        f"- **Traceability Matrix (`TRACE-01` / `MET-173`):** `docs/traceability/matrix.md` and `matrix.csv` "
        f"({trace['totalRows']} rows at `{trace['sourceCommit']}`) map source requirements to Linear issues, "
        "decisions/designs, `@pytest.mark.req(...)` tests, `Req:`/`Agent:`/`Human-Intervention:` commit trailers, "
        "`docs/testing/` evidence, and `ghcr.io/<repo>/<component>:<sha>` artefacts."
        if trace["available"]
        else "- **Traceability Matrix (`TRACE-01`):** `docs/traceability/matrix.csv` not present in this root."
    )
    rel_line = (
        f"- **Release Candidate Review (`REL-01` / `MET-187`):** `docs/release/rel-01-release-candidate-review.md` "
        f"(candidate `{rel01['candidateSha']}`, verdict **{rel01['verdict']}**) and package manifest "
        f"(`DEL-01` / `MET-188`: `{del01.get('versionId', 'Pending')}`, {del01.get('totalFiles', 0)} tracked files, "
        f"{del01.get('forbiddenPaths', 0)} forbidden secret paths, {del01.get('sensitiveFindings', 0)} PII findings)."
        if rel01.get("available")
        else "- **Release Candidate Review (`REL-01`):** `docs/release/rel-01-release-candidate-review.json` not present."
    )

    return [
        f"## {REQUIRED_REPORT_SECTIONS[2]}",
        "",
        trace_line,
        "- **Commit & PR Attribution:** Enforced on pull requests via `Req:`, `Agent:`, and "
        "`Human-Intervention:` trailers (`commit-trailers` CI job).",
        rel_line,
        f"- **Candidate & Deployed Version Identity:** Candidate source `{version_sha}`; dev CI tags and deploys "
        "images by git SHA (`deploy-dev` / `verify-dev`); production deployed version (`DEL-02` / `MET-189`): "
        f"{prod_label}.",
    ]


def _format_section_4(
    *,
    ai_metrics: dict[str, Any],
    analysis: dict[str, Any],
    evidence: dict[str, list[str]],
    policy: dict[str, Any],
) -> list[str]:
    """Build Section 4 covering AI tools/models, context, autonomy evolution, and verification coverage."""
    git_metrics = analysis.get("gitMetrics") or {}
    git_summary = (
        f"{git_metrics.get('totalCommits', 0)} non-merge commits "
        f"({git_metrics.get('agentTraileredCommits', 0)} with `Agent:` trailer, "
        f"{git_metrics.get('noTrailerCommits', 0)} pre-rule)"
        if git_metrics
        else "not loaded"
    )
    cov_line = (
        f"- **Coverage & Verification Policy (`NFR-086`, `docs/testing/nfr-086-verification-policy.md`):** "
        f"{policy['minLineCoveragePercent']}% ({policy['targetStatus']}) Python line-coverage floor enforced via "
        f"`pytest-cov` across Python services/packages/simulators (80%+ observed in `nfr-086-verification-policy.md`), "
        f"paired with {policy['techniqueCount']} additional verification techniques (`apps/web` TypeScript tests "
        "excluded from `.coveragerc`)."
        if policy.get("available")
        else "- **Coverage & Verification Policy (`NFR-086`):** Policy file not present in this root."
    )

    return [
        f"## {REQUIRED_REPORT_SECTIONS[3]}",
        "",
        "- **Agent Context & Constraints (`NFR-111`):** `AGENTS.md` routes agents to `.ai/steering/`, "
        "`.ai/sdd/specs/`, and `docs/process/working-agreement.md`; documented in "
        "`docs/ai-evidence/agent-context.md` (`MET-150`) and `docs/ai-evidence/human-intervention.md` (`MET-152`).",
        f"- **AI Evidence Log (`docs/ai-evidence/log.csv`):** {ai_metrics['totalRows']} rows recorded "
        f"(`{ai_metrics['minDate']}` to `{ai_metrics['maxDate']}`); autonomy: "
        f"{_format_kv_summary(ai_metrics['autonomyCounts'])}; intervention: "
        f"{_format_kv_summary(ai_metrics['interventionCounts'])}; git trailer snapshot (`ANALYSIS-01`): {git_summary}.",
        f"- **Tools & Models Breakdown (`log.csv`):** Tools: {_format_kv_summary(ai_metrics['toolCounts'])}; "
        f"Tool/Model pairs: {_format_kv_summary(ai_metrics['toolModelCounts'])}.",
        "- **Autonomy Evolution (`docs/ai-evidence/lifecycle.md`, `docs/ai-evidence/analysis-01.md`):** "
        "Progressed from single-FR November commits (`notification-service`, no `log.csv` rows) to Dec 7 "
        "whole-ticket spec+code+test+CI bundles (where human PR review found 2–11 defects/PR), followed by Dec 7–8 "
        "introduction of `scripts/ci-check.sh`, planted-fault/mutation assertions, live stack verification, and "
        "delegated merge/rebase syncs. Recorded `log.csv` autonomy values remain `L3` or `unknown`, so evolution "
        "is evidenced by task scope and verification rigor rather than L-level changes.",
        cov_line,
        "- **Verification Coverage Evidence (`docs/testing/` & `docs/benchmarks/`):** Unit, integration (`postgres:17`, "
        "`rabbitmq:4`), contract (OpenAPI/AsyncAPI), deployed-stack system (`DATA-01`, duplicate-effects, isolation, "
        "architecture), static/security (`ruff`, `bandit`, `gitleaks`, `Trivy`, OWASP ZAP), and benchmarks "
        "(`validation-latency.md`, `notification-latency.md`, `a10-review.md`):",
        *_format_bullet_list(evidence["testing"] + evidence["benchmarks"]),
    ]


def _format_section_5(*, evidence: dict[str, list[str]]) -> list[str]:
    """Build Section 5 covering pipeline, release/gates, promotion, infra, secrets, monitoring, and recovery."""
    return [
        f"## {REQUIRED_REPORT_SECTIONS[4]}",
        "",
        "- **CI/CD Pipeline & Quality Gates (`.github/workflows/ci.yml`, `scripts/ci-check.sh`):** Enforces "
        "pinned `ruff@0.16.9` lint/format, `NFR-084` gate self-test, OpenAPI/AsyncAPI contracts (`NFR-006`), "
        "4 parallel `deployed-contracts-*` disposable stacks + aggregator (`NFR-083`), `containerisation` (`NFR-096`), "
        "`pipeline-guards` (`NFR-091`/`NFR-093`), `architecture` (`NFR-004`/`NFR-020`/`NFR-032`/`NFR-090`), "
        "`secret-scan` (`gitleaks`), `security` (`bandit`, `Trivy`), `commit-trailers`, per-component `pytest` "
        "with `--cov-fail-under=80`, `verification-policy`, `test-release`, `test-report`, SHA-tagged 8-image "
        "matrix `build-images`, `artefact-manifest`, and `pipeline-gate`.",
        "- **Artefact Promotion (`.github/workflows/promote-prod.yml`, `deploy/promotion-gates.yml`):** Every `main` "
        "push runs automatic `deploy-dev` + `verify-dev` + `integration-dev` on `[self-hosted, dev]`. Production "
        "promotion runs `gate` (verifying every required CI check succeeded) followed by `deploy-prod` on "
        "`[self-hosted, prod]` behind the protected `production` GitHub environment requiring human approval and "
        "exact digest verification (`promotion-check.sh verify`).",
        "- **Development & Production Infrastructure (`docs/deploy/environments.md`, `production-promotion.md`):** "
        "Production uses `deploy/stack/dev.yml` + `deploy/stack/prod.override.yml` (overriding `JWT_ISSUER=metro-prod` "
        "and `ALLOWED_HOSTS` with `PROD_PUBLIC_HOST`). Dev host setup is verified in `docs/deploy/dev-host-setup.md` "
        "(16 services, 14 Swarm secrets); production VM/Swarm provisioning remains **Pending** (`MET-141`/`MET-143`/`MET-189`).",
        "- **Configuration, Secrets & Persistence:** Uppercase env vars with `*_FILE` paths and Docker Swarm secrets "
        "(never plaintext in git); per-service PostgreSQL volumes; `ticketing-service` runs pre-deploy migrations via "
        "`scripts/deploy/run-ticketing-migrations.sh` while other DB services migrate at startup.",
        "- **Monitoring & Failed Build/Deployment Recovery (`docs/operations/runbook.md`, `behaviour-models.md` §3.4):** "
        "`/health/live`, `/health/ready`, Prometheus metrics (`NFR-071`), structured correlated logs (`NFR-070`), "
        "and alert rules (`ServiceDown`, `HighErrorRate`, `OutboxBacklog`, `OutboxMetricsUnavailable`, "
        "`NotificationFailures`, `QueueBacklog`). Failed builds block `build-images`/`pipeline-gate`; failed Swarm "
        "updates trigger automatic `failure_action: rollback` or `docker service rollback`; whole-stack rollback "
        "re-runs `promote-prod.yml` on an earlier passing commit while keeping expand/contract migrations.",
        "- **Deploy & Operations Evidence (`docs/deploy/` & `docs/operations/`):**",
        *_format_bullet_list(evidence["deploy"] + evidence["operations"]),
    ]


def _format_section_6(
    *,
    ai_metrics: dict[str, Any],
    analysis: dict[str, Any],
    open_blockers: Sequence[str],
) -> list[str]:
    """Build Section 6 covering critical analysis, per-member contributions/effort, and limitations."""
    lines = [
        f"## {REQUIRED_REPORT_SECTIONS[5]}",
        "",
        f"- **Evidence-Based Critical Analysis (`docs/ai-evidence/analysis-01.md`):** Across `log.csv`, "
        f"`defects_found` sums to {ai_metrics['totalDefectsFound']} across {ai_metrics['knownDefectsRows']} known "
        f"rows, `rework_iterations` sums to {ai_metrics['totalReworkIterations']} across "
        f"{ai_metrics['knownReworkRows']} known rows, and `human_minutes` sums to {ai_metrics['totalHumanMinutes']} "
        f"across {ai_metrics['knownHumanMinutesRows']} known row(s). Human PR review caught major logic/domain "
        "gaps in early whole-service delegations (`MET-41`–`MET-46`, `MET-84`), while `scripts/ci-check.sh`, "
        "`gitleaks`, `ruff`, contract checks, and planted-fault tests prevented silent regressions before merge.",
        "- **Claim Review Against Linked Data:** `REL-01` (`docs/release/rel-01-release-candidate-review.md`), "
        "`DES-02` (`docs/architecture/behaviour-models.md` §6), and `docs/testing/nfr-055-security.md` prevent "
        "overclaiming: code-vs-spec differences, unverified `A-10` latency thresholds, `apps/web` non-coverage in "
        "`pytest-cov`, and open container/header findings are explicitly retained rather than waived.",
    ]

    members = analysis.get("members") or []
    if members:
        lines.append(
            f"- **Per-Member Contributions & Effort (`docs/ai-evidence/contributions.md`, snapshot "
            f"`{analysis.get('contributionsSnapshot', 'unknown')}`):**"
        )
        lines.append("")
        lines.append(
            "| Member | Non-merge Commits | First–Last | PRs Merged | `log.csv` Rows | Recorded Effort (`human_minutes`) |"
        )
        lines.append("|---|---:|---|---:|---:|---|")
        for member in members:
            lines.append(
                f"| `{member['member']}` | {member['commits']} | {member['first']}..{member['last']} | "
                f"{member['prs']} | {member['logRows']} | {member['recordedEffort']} |"
            )
        lines.append("")
    else:
        lines.append(
            "- **Per-Member Contributions & Effort:** `docs/ai-evidence/contributions.md` not present in this root."
        )

    lines.append("- **Explicit Limitations & Open Blockers:**")
    lines.append(
        "  - `human_minutes` is `unknown` in most `log.csv` rows, pre-2026-12-06 commits have no `log.csv` rows, "
        "and prompts are not stored in the repository."
    )
    if open_blockers:
        for blocker in open_blockers:
            lines.append(f"  - {blocker}")
    else:
        lines.append("  - None (all upstream blockers and production deployment identity resolved).")

    return lines


def format_final_report_markdown(
    *,
    version_sha: str,
    prod_version: str | None,
    report_status: str,
    open_blockers: Sequence[str],
    decisions: Sequence[str],
    decision_coverage: dict[str, Any],
    arch_specs: dict[str, list[str]],
    evidence: dict[str, list[str]],
    ai_metrics: dict[str, Any],
    release_summary: dict[str, Any],
    analysis: dict[str, Any],
    policy: dict[str, Any],
) -> str:
    """Format the DEL-03 final report Markdown covering all MET-190 acceptance criteria."""
    prod_label = (
        f"`{prod_version}`" if prod_version else "**Pending** (awaiting `MET-189` / `DEL-02` production deployment)"
    )
    status_detail = (
        f"**{report_status}** (awaiting open blockers: {len(open_blockers)})"
        if report_status == "DRAFT"
        else f"**{report_status}**"
    )
    lines = [
        "# MetroIsJustABus — Final Engineering Report (DEL-03)",
        "",
        "- **Linear Issue:** [MET-190](https://linear.app/metroisjustabus-ase/issue/MET-190)",
        f"- **Report Status:** {status_detail}",
        f"- **Candidate Source Version:** `{version_sha}`",
        f"- **Deployed Production Version (`DEL-02`):** {prod_label}",
        "- **Baseline Specifications:** Course Project Brief v1.0 (2026-09-29); Requirements Specification v0.2 (2026-10-01)",
        "",
        "---",
        "",
        *_format_section_1(
            decisions=decisions,
            decision_coverage=decision_coverage,
            release_summary=release_summary,
        ),
        "",
        "---",
        "",
        *_format_section_2(arch_specs=arch_specs),
        "",
        "---",
        "",
        *_format_section_3(
            version_sha=version_sha,
            prod_version=prod_version,
            release_summary=release_summary,
        ),
        "",
        "---",
        "",
        *_format_section_4(
            ai_metrics=ai_metrics,
            analysis=analysis,
            evidence=evidence,
            policy=policy,
        ),
        "",
        "---",
        "",
        *_format_section_5(evidence=evidence),
        "",
        "---",
        "",
        *_format_section_6(
            ai_metrics=ai_metrics,
            analysis=analysis,
            open_blockers=open_blockers,
        ),
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Generate the DEL-03 final report and optionally validate section completeness or final status."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    version_sha = resolve_report_version(repo_root, args.version_sha)
    decisions = collect_steering_and_decisions(repo_root)
    decision_coverage = collect_decision_coverage(repo_root)
    arch_specs = collect_architecture_and_specs(repo_root)
    evidence = collect_verification_evidence(repo_root)
    ai_metrics = collect_ai_evidence_metrics(repo_root / "docs" / "ai-evidence" / "log.csv")
    release_summary = collect_release_and_traceability_summary(repo_root)
    analysis = collect_analysis_and_contributions(repo_root)
    policy = collect_verification_policy(repo_root)
    report_status, open_blockers = determine_report_status(
        prod_version=args.prod_version,
        decision_coverage=decision_coverage,
        release_summary=release_summary,
    )

    report_md = format_final_report_markdown(
        version_sha=version_sha,
        prod_version=args.prod_version,
        report_status=report_status,
        open_blockers=open_blockers,
        decisions=decisions,
        decision_coverage=decision_coverage,
        arch_specs=arch_specs,
        evidence=evidence,
        ai_metrics=ai_metrics,
        release_summary=release_summary,
        analysis=analysis,
        policy=policy,
    )
    missing_sections = check_report_completeness(report_md)

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(report_md, encoding="utf-8")

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        summary = {
            "reportStatus": report_status,
            "versionSha": version_sha,
            "prodVersion": args.prod_version or "Pending",
            "openBlockers": open_blockers,
            "decisionCount": len(decisions),
            "decisionCoverage": decision_coverage,
            "specCount": len(arch_specs["specs"]),
            "contractCount": len(arch_specs["contracts"]),
            "architectureDocCount": len(arch_specs["architectureDocs"]),
            "aiMetrics": ai_metrics,
            "releaseSummary": release_summary,
            "verificationPolicy": policy,
            "missingSections": missing_sections,
        }
        args.out_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    if args.check and missing_sections:
        return 1
    if args.require_final and report_status != "FINAL":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
