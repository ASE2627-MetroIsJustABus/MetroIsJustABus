"""Modular AI effectiveness, defect, effort, and pipeline analyser for ANALYSIS-01 (MET-175)."""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AGENT_TRAILER_RE = re.compile(r"^Agent:\s*(.+)$", re.MULTILINE)
INTERVENTION_TRAILER_RE = re.compile(r"^Human-Intervention:\s*(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class LogMetricsSummary:
    """Aggregated quantitative counts from docs/ai-evidence/log.csv."""

    total_rows: int
    min_date: str
    max_date: str
    autonomy_counts: dict[str, int]
    intervention_counts: dict[str, int]
    validation_result_counts: dict[str, int]
    tool_counts: dict[str, int]
    known_defects_rows: int
    unknown_defects_rows: int
    total_defects_found: int
    known_rework_rows: int
    unknown_rework_rows: int
    total_rework_iterations: int
    known_human_minutes_rows: int
    unknown_human_minutes_rows: int
    total_human_minutes: int


@dataclass(frozen=True)
class GitTrailerSummary:
    """Commit-trailer statistics across non-merge commits on a git ref."""

    total_commits: int
    agent_trailered_commits: int
    no_trailer_commits: int
    first_date: str
    last_date: str
    intervention_counts: dict[str, int]


@dataclass(frozen=True)
class RepresentativeCase:
    """Linked task row illustrating AI assistance, defects, or intervention."""

    date: str
    task_id: str
    req_ids: str
    tool_model: str
    autonomy: str
    human_intervention: str
    validation: str
    validation_result: str
    defects_found: int | None
    rework_iterations: int | None
    pr_or_commit: str
    notes: str


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the ANALYSIS-01 evidence synthesis script."""
    parser = argparse.ArgumentParser(
        description="Synthesize AI effectiveness and pipeline metrics (ANALYSIS-01).",
    )
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--log-csv", type=Path, default=None, help="Path to docs/ai-evidence/log.csv.")
    parser.add_argument("--git-ref", default="HEAD", help="Git ref to scan for commit trailers.")
    parser.add_argument("--head-sha", default=None, help="Explicit HEAD commit SHA label.")
    parser.add_argument("--skip-git", action="store_true", help="Skip git log trailer scanning (for unit tests).")
    parser.add_argument("--out-md", type=Path, default=None, help="Output Markdown path for analysis-01.md.")
    parser.add_argument("--out-json", type=Path, default=None, help="Output JSON path for analysis-01.json.")
    return parser.parse_args(list(argv) if argv is not None else None)


def parse_optional_int(raw: str) -> int | None:
    """Parse a non-negative integer string, returning None for 'unknown' or blank values."""
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "unknown":
        return None
    return int(cleaned) if cleaned.isdigit() else None


def load_evidence_rows(log_csv_path: Path) -> list[dict[str, str]]:
    """Load all rows from docs/ai-evidence/log.csv as dictionaries."""
    with log_csv_path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def summarize_log_metrics(rows: Sequence[Mapping[str, str]]) -> LogMetricsSummary:
    """Compute distributions and known-sample totals from log.csv rows without estimating unknowns."""
    dates = sorted(r.get("date", "").strip() for r in rows if r.get("date", "").strip())
    autonomy: Counter[str] = Counter()
    intervention: Counter[str] = Counter()
    validation_result: Counter[str] = Counter()
    tools: Counter[str] = Counter()

    known_defects = 0
    unknown_defects = 0
    total_defects = 0
    known_rework = 0
    unknown_rework = 0
    total_rework = 0
    known_minutes = 0
    unknown_minutes = 0
    total_minutes = 0

    for row in rows:
        autonomy[row.get("autonomy", "").strip() or "unknown"] += 1
        intervention[row.get("human_intervention", "").strip() or "unknown"] += 1
        validation_result[row.get("validation_result", "").strip() or "unknown"] += 1
        tools[row.get("tool", "").strip() or "unknown"] += 1

        defects = parse_optional_int(row.get("defects_found", ""))
        if defects is None:
            unknown_defects += 1
        else:
            known_defects += 1
            total_defects += defects

        rework = parse_optional_int(row.get("rework_iterations", ""))
        if rework is None:
            unknown_rework += 1
        else:
            known_rework += 1
            total_rework += rework

        minutes = parse_optional_int(row.get("human_minutes", ""))
        if minutes is None:
            unknown_minutes += 1
        else:
            known_minutes += 1
            total_minutes += minutes

    return LogMetricsSummary(
        total_rows=len(rows),
        min_date=dates[0] if dates else "unknown",
        max_date=dates[-1] if dates else "unknown",
        autonomy_counts=dict(sorted(autonomy.items())),
        intervention_counts=dict(sorted(intervention.items())),
        validation_result_counts=dict(sorted(validation_result.items())),
        tool_counts=dict(sorted(tools.items())),
        known_defects_rows=known_defects,
        unknown_defects_rows=unknown_defects,
        total_defects_found=total_defects,
        known_rework_rows=known_rework,
        unknown_rework_rows=unknown_rework,
        total_rework_iterations=total_rework,
        known_human_minutes_rows=known_minutes,
        unknown_human_minutes_rows=unknown_minutes,
        total_human_minutes=total_minutes,
    )


def resolve_head_sha(repo_root: Path, explicit_sha: str | None, ref: str = "HEAD") -> str:
    """Resolve the git short SHA for ref or return the provided label."""
    if explicit_sha:
        return explicit_sha
    proc = subprocess.run(
        ["git", "rev-parse", "--short", ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() or "unknown"


def scan_git_trailer_metrics(repo_root: Path, ref: str = "HEAD") -> GitTrailerSummary:
    """Count Agent and Human-Intervention trailers across non-merge commits on ref."""
    proc = subprocess.run(
        ["git", "log", "--no-merges", "--date=short", "--format=%ad%x1f%B%x1e", ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    records = [rec.strip() for rec in proc.stdout.split("\x1e") if rec.strip()]
    dates: list[str] = []
    agent_count = 0
    no_trailer_count = 0
    interventions: Counter[str] = Counter()

    for record in records:
        if "\x1f" not in record:
            continue
        date_str, body = record.split("\x1f", 1)
        dates.append(date_str.strip())
        agent_match = AGENT_TRAILER_RE.search(body)
        if not agent_match:
            no_trailer_count += 1
            continue
        agent_count += 1
        hi_match = INTERVENTION_TRAILER_RE.search(body)
        interventions[hi_match.group(1).strip() if hi_match else "missing"] += 1

    sorted_dates = sorted(d for d in dates if d)
    return GitTrailerSummary(
        total_commits=len(records),
        agent_trailered_commits=agent_count,
        no_trailer_commits=no_trailer_count,
        first_date=sorted_dates[0] if sorted_dates else "unknown",
        last_date=sorted_dates[-1] if sorted_dates else "unknown",
        intervention_counts=dict(sorted(interventions.items())),
    )


def select_representative_cases(
    rows: Sequence[Mapping[str, str]],
    *,
    limit: int = 8,
) -> list[RepresentativeCase]:
    """Select representative cases highlighting defects caught, partial runs, and clean passes."""
    parsed: list[RepresentativeCase] = []
    for row in rows:
        defects = parse_optional_int(row.get("defects_found", ""))
        rework = parse_optional_int(row.get("rework_iterations", ""))
        tool = row.get("tool", "").strip() or "unknown"
        model = row.get("model", "").strip() or "unknown"
        parsed.append(
            RepresentativeCase(
                date=row.get("date", "").strip(),
                task_id=row.get("task_id", "").strip(),
                req_ids=row.get("req_ids", "").strip(),
                tool_model=f"{tool}/{model}",
                autonomy=row.get("autonomy", "").strip() or "unknown",
                human_intervention=row.get("human_intervention", "").strip() or "unknown",
                validation=row.get("validation", "").strip() or "unknown",
                validation_result=row.get("validation_result", "").strip() or "unknown",
                defects_found=defects,
                rework_iterations=rework,
                pr_or_commit=row.get("pr_or_commit", "").strip() or "unknown",
                notes=row.get("notes", "").strip(),
            )
        )

    def _priority_key(case: RepresentativeCase) -> tuple[int, int, str]:
        has_defects = 1 if (case.defects_found or 0) > 0 else 0
        is_partial_or_fail = 1 if case.validation_result in {"partial", "fail"} else 0
        return (-(has_defects * 2 + is_partial_or_fail), -(case.defects_found or 0), case.date)

    return sorted(parsed, key=_priority_key)[:limit]


def _format_counter_rows(counts: Mapping[str, int]) -> list[str]:
    """Format a key-count mapping as Markdown table rows."""
    return [f"| `{key}` | {value} |" for key, value in counts.items()]


def format_analysis_markdown(
    log_summary: LogMetricsSummary,
    git_summary: GitTrailerSummary,
    cases: Sequence[RepresentativeCase],
    *,
    head_sha: str,
) -> str:
    """Synthesize quantitative metrics, linked cases, pipeline outcomes, and limitations."""
    mean_defects = (
        f"{log_summary.total_defects_found / log_summary.known_defects_rows:.2f}"
        if log_summary.known_defects_rows > 0
        else "unknown"
    )
    mean_rework = (
        f"{log_summary.total_rework_iterations / log_summary.known_rework_rows:.2f}"
        if log_summary.known_rework_rows > 0
        else "unknown"
    )
    total_minutes_str = (
        str(log_summary.total_human_minutes) if log_summary.known_human_minutes_rows > 0 else "not recorded"
    )
    mean_minutes = (
        f"{log_summary.total_human_minutes / log_summary.known_human_minutes_rows:.2f}"
        if log_summary.known_human_minutes_rows > 0
        else "not recorded"
    )

    lines = [
        "# AI Effectiveness, Defects, Effort & Pipeline Analysis (ANALYSIS-01)",
        "",
        "- **Linear Issue:** [MET-175](https://linear.app/metroisjustabus-ase/issue/MET-175)",
        f"- **Repository Snapshot:** `HEAD` at `{head_sha}`",
        (
            f"- **Git Commit Observation Period:** `{git_summary.first_date}` to "
            f"`{git_summary.last_date}` ({git_summary.total_commits} non-merge commits)"
        ),
        (
            f"- **`log.csv` Observation Period:** `{log_summary.min_date}` to "
            f"`{log_summary.max_date}` ({log_summary.total_rows} delegated task rows)"
        ),
        (
            "- **Related Evidence Pages:** [`lifecycle.md`](lifecycle.md), "
            "[`human-intervention.md`](human-intervention.md), "
            "[`contributions.md`](contributions.md), "
            "[`recording-practice.md`](recording-practice.md)"
        ),
        "",
        "---",
        "",
        "## 1. Definitions & Measurement Boundaries",
        "",
        (
            "- **Autonomy (`L1`/`L2`/`L3`):** `L1` = AI suggested, human wrote; "
            "`L2` = AI produced, human edited; `L3` = AI produced end-to-end, human reviewed."
        ),
        (
            "- **Human Intervention (`none`/`edited`/`rewritten`):** Describes committed "
            "output relative to AI output (`none` = kept as produced; `edited` = modified "
            "by human; `rewritten` = replaced)."
        ),
        (
            "- **Validation Result (`pass`/`partial`/`fail`):** `pass` = all targeted "
            "checks ran and passed; `partial` = subset passed locally while CI/Docker/DB "
            "gates remain pending; `fail` = verification failed."
        ),
        (
            "- **Non-extrapolation rule:** Metrics below report exact counts over **known** "
            "rows only (`n` stated explicitly); `unknown` fields are never estimated or "
            "used to infer project-wide success rates."
        ),
        "",
        "---",
        "",
        "## 2. Quantitative Summary",
        "",
        "### 2.1 Git Commit Trailers (`git log --no-merges`)",
        "",
        "| Metric | Count |",
        "|---|---|",
        f"| Total non-merge commits | {git_summary.total_commits} |",
        f"| Commits with `Agent:` trailer | {git_summary.agent_trailered_commits} |",
        f"| Pre-rule commits without `Agent:` trailer | {git_summary.no_trailer_commits} |",
        *_format_counter_rows({f"Human-Intervention: {k}": v for k, v in git_summary.intervention_counts.items()}),
        "",
        "### 2.2 `log.csv` Autonomy, Intervention, Validation & Tools",
        "",
        "| Dimension / Value | Rows |",
        "|---|---|",
        *_format_counter_rows({f"autonomy={k}": v for k, v in log_summary.autonomy_counts.items()}),
        *_format_counter_rows({f"human_intervention={k}": v for k, v in log_summary.intervention_counts.items()}),
        *_format_counter_rows({f"validation_result={k}": v for k, v in log_summary.validation_result_counts.items()}),
        *_format_counter_rows({f"tool={k}": v for k, v in log_summary.tool_counts.items()}),
        "",
        "### 2.3 Defects, Rework & Effort (Known-Sample Totals Only)",
        "",
        "| Metric | Known Rows (`n`) | Unknown Rows | Total (Known) | Mean (Known) |",
        "|---|---|---|---|---|",
        (
            f"| `defects_found` | {log_summary.known_defects_rows} | "
            f"{log_summary.unknown_defects_rows} | {log_summary.total_defects_found} | "
            f"{mean_defects} |"
        ),
        (
            f"| `rework_iterations` | {log_summary.known_rework_rows} | "
            f"{log_summary.unknown_rework_rows} | {log_summary.total_rework_iterations} | "
            f"{mean_rework} |"
        ),
        (
            f"| `human_minutes` | {log_summary.known_human_minutes_rows} | "
            f"{log_summary.unknown_human_minutes_rows} | {total_minutes_str} | "
            f"{mean_minutes} |"
        ),
        "",
        "---",
        "",
        "## 3. Where Agents Helped, Failed, or Required Intervention (Linked Cases)",
        "",
        ("| Date | Task | Reqs | Tool / Model | Autonomy / Intervention | Validation | Defects / Rework | Link |"),
        "|---|---|---|---|---|---|---|---|",
    ]

    for case in cases:
        defects_str = str(case.defects_found) if case.defects_found is not None else "unknown"
        rework_str = str(case.rework_iterations) if case.rework_iterations is not None else "unknown"
        lines.append(
            f"| {case.date} | {case.task_id} | {case.req_ids} | {case.tool_model} | "
            f"{case.autonomy} / {case.human_intervention} | {case.validation} ({case.validation_result}) | "
            f"{defects_str} / {rework_str} | {case.pr_or_commit} |"
        )

    lines.extend(
        [
            "",
            "### Verification Controls That Caught or Prevented Problems",
            (
                "- **Human PR Review:** Caught multi-defect logic and domain gaps in early "
                "whole-service delegations (for example `MET-41` PR #57, `MET-45` PR #58, "
                "`MET-46` PR #60) and nginx upstream caching in `MET-84` PR #54."
            ),
            (
                "- **Automated CI & Security Gates (`ci.yml`, `scripts/ci-check.sh`):** "
                "`gitleaks` flagged false-positive credential patterns (`MET-132` PR #65); "
                "`commit-trailers` enforced `Req:`/`Agent:`/`Human-Intervention:` attribution; "
                "`ruff` and contract checks caught OpenAPI/formatting drift."
            ),
            (
                "- **Architecture & Planted-Fault Tests:** Ownership and authz inventory "
                "checks (`MET-86`, `MET-113`, `MET-129`) verified that planted rule "
                "violations fail tests rather than passing silently."
            ),
            (
                "- **Local Gate Runner (`scripts/ci-check.sh`):** Introduced after repeated "
                "push-then-fail cycles so agents run `ruff`, contracts, and "
                "unit/integration checks before pushing."
            ),
            "",
            "---",
            "",
            "## 4. Pipeline & Deployment Outcomes",
            "",
            (
                "- **Local & DinD Stack Verification:** `MET-145` (`PR #87`, "
                "[`docs/deploy/dev-host-setup.md`](../deploy/dev-host-setup.md)) verified "
                "all 16 services (`1/1` converged), 6/6 `/health/ready` 200 responses, "
                "0 unapplied migrations across 5 Django DB services, and idempotent host setup."
            ),
            (
                "- **Deployment Limitation:** Shared dev/prod VM deployment remains "
                "unverified in repo artefacts because the shared VM environment is external "
                "to local/CI DinD runs."
            ),
            "",
            "---",
            "",
            "## 5. Missing Data & Methodological Limitations",
            "",
            (
                f"- **Effort (`human_minutes`):** Unrecorded (`unknown`) in "
                f"{log_summary.unknown_human_minutes_rows} of {log_summary.total_rows} "
                f"`log.csv` rows (recorded in {log_summary.known_human_minutes_rows} row(s)); "
                "overall human time cost cannot be quantified."
            ),
            (
                f"- **Pre-rule history:** {git_summary.no_trailer_commits} non-merge commits "
                "predating the 2026-12-06 trailer rule lack `Agent:` trailers and `log.csv` entries."
            ),
            (
                "- **Single recorded autonomy level:** All non-unknown `log.csv` rows record "
                "`L3` (0 `L1`, 0 `L2`), so autonomy progression must be inferred from task "
                "scope and validation rigor rather than L-level."
            ),
            (
                "- **Partial local runs:** Several rows on Windows/restricted hosts record "
                "`validation_result=partial` when `uv`, Docker, or PostgreSQL were "
                "unavailable locally and full verification was deferred to GitHub CI."
            ),
            "",
            "---",
            "",
            "## 6. Final Contribution & Evidence Snapshot Review (for `DEL-03` & `DEL-06`)",
            "",
            (
                "- Cross-check [`contributions.md`](contributions.md) (generated by "
                "`scripts/evidence/contributions.py`), [`lifecycle.md`](lifecycle.md), and "
                "[`human-intervention.md`](human-intervention.md) alongside this analysis for "
                "the final report (`DEL-03`) and individual defence (`DEL-06`)."
            ),
            "",
        ]
    )
    return "\n".join(lines)


def build_analysis_json(
    log_summary: LogMetricsSummary,
    git_summary: GitTrailerSummary,
    cases: Sequence[RepresentativeCase],
    *,
    head_sha: str,
) -> dict[str, Any]:
    """Serialize ANALYSIS-01 metrics and representative cases to a JSON-friendly dictionary."""
    return {
        "headSha": head_sha,
        "logMetrics": {
            "totalRows": log_summary.total_rows,
            "minDate": log_summary.min_date,
            "maxDate": log_summary.max_date,
            "autonomyCounts": log_summary.autonomy_counts,
            "interventionCounts": log_summary.intervention_counts,
            "validationResultCounts": log_summary.validation_result_counts,
            "toolCounts": log_summary.tool_counts,
            "knownDefectsRows": log_summary.known_defects_rows,
            "unknownDefectsRows": log_summary.unknown_defects_rows,
            "totalDefectsFound": log_summary.total_defects_found,
            "knownReworkRows": log_summary.known_rework_rows,
            "unknownReworkRows": log_summary.unknown_rework_rows,
            "totalReworkIterations": log_summary.total_rework_iterations,
            "knownHumanMinutesRows": log_summary.known_human_minutes_rows,
            "unknownHumanMinutesRows": log_summary.unknown_human_minutes_rows,
            "totalHumanMinutes": log_summary.total_human_minutes,
        },
        "gitMetrics": {
            "totalCommits": git_summary.total_commits,
            "agentTraileredCommits": git_summary.agent_trailered_commits,
            "noTrailerCommits": git_summary.no_trailer_commits,
            "firstDate": git_summary.first_date,
            "lastDate": git_summary.last_date,
            "interventionCounts": git_summary.intervention_counts,
        },
        "representativeCases": [
            {
                "date": c.date,
                "taskId": c.task_id,
                "reqIds": c.req_ids,
                "toolModel": c.tool_model,
                "autonomy": c.autonomy,
                "humanIntervention": c.human_intervention,
                "validation": c.validation,
                "validationResult": c.validation_result,
                "defectsFound": c.defects_found,
                "reworkIterations": c.rework_iterations,
                "prOrCommit": c.pr_or_commit,
            }
            for c in cases
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ANALYSIS-01 synthesis and write Markdown and JSON outputs."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    log_csv = args.log_csv or (repo_root / "docs" / "ai-evidence" / "log.csv")
    head_sha = resolve_head_sha(repo_root, args.head_sha, ref=args.git_ref)

    rows = load_evidence_rows(log_csv)
    log_summary = summarize_log_metrics(rows)
    git_summary = (
        GitTrailerSummary(0, 0, 0, "unknown", "unknown", {})
        if args.skip_git
        else scan_git_trailer_metrics(repo_root, ref=args.git_ref)
    )
    cases = select_representative_cases(rows)

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(
            format_analysis_markdown(log_summary, git_summary, cases, head_sha=head_sha),
            encoding="utf-8",
        )
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(build_analysis_json(log_summary, git_summary, cases, head_sha=head_sha), indent=2) + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
