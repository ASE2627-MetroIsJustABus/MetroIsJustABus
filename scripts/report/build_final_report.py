"""Modular final report generator and completeness checker for DEL-03 (MET-190)."""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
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
        help="Exit non-zero if any required report section is missing.",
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


def collect_steering_and_decisions(repo_root: Path) -> list[str]:
    """List sorted markdown decision records under .ai/steering/decisions and docs/decisions."""
    files: list[str] = []
    for rel_dir in (".ai/steering/decisions", "docs/decisions"):
        folder = repo_root / rel_dir
        if folder.exists():
            files.extend(path.relative_to(repo_root).as_posix() for path in sorted(folder.glob("*.md")))
    return sorted(files)


def collect_architecture_and_specs(repo_root: Path) -> dict[str, list[str]]:
    """Inventory SDD feature spec directories and architecture/contract artefacts."""
    specs_dir = repo_root / ".ai" / "sdd" / "specs"
    specs = sorted(p.name for p in specs_dir.iterdir() if p.is_dir()) if specs_dir.exists() else []

    contracts_dir = repo_root / "contracts"
    contracts = (
        sorted(p.relative_to(repo_root).as_posix() for p in contracts_dir.rglob("*") if p.is_file())
        if contracts_dir.exists()
        else []
    )
    return {"specs": specs, "contracts": contracts}


def collect_verification_evidence(repo_root: Path) -> dict[str, list[str]]:
    """Collect markdown evidence files across docs/testing, docs/benchmarks, and docs/deploy."""
    result: dict[str, list[str]] = {}
    for key, rel_dir in (
        ("testing", "docs/testing"),
        ("benchmarks", "docs/benchmarks"),
        ("deploy", "docs/deploy"),
    ):
        folder = repo_root / rel_dir
        result[key] = (
            sorted(path.relative_to(repo_root).as_posix() for path in folder.glob("*.md"))
            if folder.exists()
            else []
        )
    return result


def collect_ai_evidence_metrics(log_csv_path: Path) -> dict[str, Any]:
    """Summarize docs/ai-evidence/log.csv counts without estimating unknown fields."""
    if not log_csv_path.exists():
        return {"totalRows": 0, "l3Rows": 0, "editedRows": 0, "minDate": "Pending", "maxDate": "Pending"}

    with log_csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    dates = sorted(r.get("date", "").strip() for r in rows if r.get("date", "").strip())
    return {
        "totalRows": len(rows),
        "l3Rows": sum(1 for r in rows if r.get("autonomy", "").strip() == "L3"),
        "editedRows": sum(1 for r in rows if r.get("human_intervention", "").strip() == "edited"),
        "minDate": dates[0] if dates else "Pending",
        "maxDate": dates[-1] if dates else "Pending",
    }


def check_report_completeness(report_text: str, *, required_sections: Sequence[str] = REQUIRED_REPORT_SECTIONS) -> list[str]:
    """Return any required DEL-03 sections missing from the generated report Markdown."""
    return [section for section in required_sections if f"## {section}" not in report_text]


def _format_bullet_list(items: Sequence[str], *, empty_label: str = "Pending") -> list[str]:
    """Format a sequence of paths or labels as Markdown bullets."""
    if not items:
        return [f"- {empty_label}"]
    return [f"- `{item}`" for item in items]


def format_final_report_markdown(
    *,
    version_sha: str,
    prod_version: str | None,
    decisions: Sequence[str],
    arch_specs: dict[str, list[str]],
    evidence: dict[str, list[str]],
    ai_metrics: dict[str, Any],
) -> str:
    """Format the complete DEL-03 final report covering all MET-190 acceptance criteria."""
    prod_label = f"`{prod_version}`" if prod_version else "**Pending** (awaiting `MET-189` / `DEL-02` production deployment)"
    lines = [
        "# MetroIsJustABus — Final Engineering Report (DEL-03)",
        "",
        f"- **Linear Issue:** [MET-190](https://linear.app/metroisjustabus-ase/issue/MET-190)",
        f"- **Candidate Source Version:** `{version_sha}`",
        f"- **Deployed Production Version (`DEL-02`):** {prod_label}",
        "- **Baseline Specifications:** Course Project Brief v1.0 (2026-09-29); Requirements Specification v0.2 (2026-10-01)",
        "",
        "---",
        "",
        f"## {REQUIRED_REPORT_SECTIONS[0]}",
        "",
        "- **Problem & Stakeholders:** Urban bus network supporting passengers (consultation, ticket purchase, subscriptions, notifications), fixed entrance validators (ticket validation), and transit staff (network/schedule/disruption/ticket-type administration and audit).",
        "- **Steering & Product Boundaries:** Defined in `.ai/steering/product.md`, `.ai/steering/principles.md`, and `.ai/steering/conventions.md`.",
        "- **Recorded Decision Records (`A-xx` and technical ADRs):**",
        *_format_bullet_list(decisions),
        "- **Pending Decisions on `main`:** `A-08`, `A-09`, `A-10` (PR #94 `In Review`), and `A-11` remain pending final merge/confirmation.",
        "",
        "---",
        "",
        f"## {REQUIRED_REPORT_SECTIONS[1]}",
        "",
        "- **Distributed Components:** `apps/core-backend`, `apps/ticketing-service`, `apps/occupancy-service`, `apps/notification-service`, `apps/web`, `packages/metro_common`, `simulators/payment-sim`, `simulators/disruption-sim`, `simulators/validator-sim`.",
        "- **Key Architecture Trade-offs:**",
        "  - *Database-per-service & UUID references (`NFR-004`, `NFR-032`):* Prevents cross-service coupling and enables independent deploy/restart (`NFR-003`).",
        "  - *Sync vs Async (`NFR-010`, `NFR-011`):* Validation and purchases are synchronous with row-level locking and idempotency keys (`NFR-030`, `NFR-013`); disruptions, schedule changes, and validated-ticket notifications/occupancy updates propagate asynchronously via transactional outbox + RabbitMQ (`metro.events`).",
        "  - *Transactional Consistency (`NFR-015`, `NFR-022`):* Outbox + inbox deduplication + payment reconciler prevent duplicate tickets, validations, or notifications under retries and crashes.",
        "- **SDD Feature Specs (`.ai/sdd/specs/`):**",
        *_format_bullet_list(arch_specs["specs"]),
        f"- **Versioned Interface Contracts (`contracts/`):** {len(arch_specs['contracts'])} contract/schema/generator files.",
        "",
        "---",
        "",
        f"## {REQUIRED_REPORT_SECTIONS[2]}",
        "",
        "- **Requirement-to-Test Traceability:** Automated `@pytest.mark.req(...)` markers across services, simulators, and system suites.",
        "- **Commit & PR Traceability:** Enforced via `Req:`, `Agent:`, and `Human-Intervention:` commit trailers (`commit-trailers` CI job).",
        "- **Traceability Matrix & Release Gate:** `MET-173` (`TRACE-01`, `In Review`) and `MET-187` (`REL-01`, `In Review`) consolidate end-to-end requirement coverage; `DEL-02` production deployment identity remains **Pending**.",
        "",
        "---",
        "",
        f"## {REQUIRED_REPORT_SECTIONS[3]}",
        "",
        "- **Tools, Context & Constraints:** `AGENTS.md` routes agents to `.ai/steering/`, `.ai/sdd/specs/`, and `docs/process/working-agreement.md`; documented in `docs/ai-evidence/agent-context.md` (`MET-150`) and `docs/ai-evidence/lifecycle.md` (`MET-149`).",
        f"- **AI Evidence Log (`docs/ai-evidence/log.csv`):** {ai_metrics['totalRows']} rows recorded (`{ai_metrics['minDate']}` to `{ai_metrics['maxDate']}`; `L3`={ai_metrics['l3Rows']}, `edited`={ai_metrics['editedRows']}).",
        "- **Verification Coverage Evidence (`docs/testing/` & `docs/benchmarks/`):**",
        *_format_bullet_list(evidence["testing"] + evidence["benchmarks"]),
        "",
        "---",
        "",
        f"## {REQUIRED_REPORT_SECTIONS[4]}",
        "",
        "- **CI/CD & Quality Gates:** `.github/workflows/ci.yml` and `scripts/ci-check.sh` enforce `ruff` lint/format, OpenAPI/AsyncAPI contract checks, `gitleaks`, `bandit`/`Trivy`, `commit-trailers`, per-component `pytest`, and image builds.",
        "- **Infrastructure, Secrets & Recovery Evidence (`docs/deploy/`):**",
        *_format_bullet_list(evidence["deploy"]),
        "- **Monitoring & Failure Diagnosis:** `/health/live`, `/health/ready`, Prometheus metrics (`NFR-071`), structured correlated logs (`NFR-070`), and single-component failure detection (`MET-127`).",
        "",
        "---",
        "",
        f"## {REQUIRED_REPORT_SECTIONS[5]}",
        "",
        "- **Critical Analysis & Contributions:** Synthesized in `docs/ai-evidence/contributions.md` (`MET-174`), `docs/ai-evidence/human-intervention.md` (`MET-152`), and `MET-175` (`ANALYSIS-01`, `In Review`).",
        "- **Explicit Limitations & Pending Items:**",
        "  - `human_minutes` is recorded as `unknown` across `log.csv`, and pre-2026-12-06 commits carry no `log.csv` entries.",
        "  - `MET-189` (`DEL-02` production deployment), `MET-175` (`ANALYSIS-01`), and `MET-170` (`DES-02`) remain upstream blockers before marking `DEL-03` final.",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Generate the DEL-03 final report and optionally validate section completeness."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    version_sha = resolve_report_version(repo_root, args.version_sha)
    decisions = collect_steering_and_decisions(repo_root)
    arch_specs = collect_architecture_and_specs(repo_root)
    evidence = collect_verification_evidence(repo_root)
    ai_metrics = collect_ai_evidence_metrics(repo_root / "docs" / "ai-evidence" / "log.csv")

    report_md = format_final_report_markdown(
        version_sha=version_sha,
        prod_version=args.prod_version,
        decisions=decisions,
        arch_specs=arch_specs,
        evidence=evidence,
        ai_metrics=ai_metrics,
    )
    missing_sections = check_report_completeness(report_md)

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(report_md, encoding="utf-8")

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        summary = {
            "versionSha": version_sha,
            "prodVersion": args.prod_version or "Pending",
            "decisionCount": len(decisions),
            "specCount": len(arch_specs["specs"]),
            "contractCount": len(arch_specs["contracts"]),
            "aiMetrics": ai_metrics,
            "missingSections": missing_sections,
        }
        args.out_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    if args.check and missing_sections:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
