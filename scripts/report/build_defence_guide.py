"""Modular individual defence preparation guide builder for DEL-06 (MET-193)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REQUIRED_TOPICS = (
    "Requirements & Assumptions",
    "Architecture",
    "Data Ownership",
    "APIs & Events",
    "Consistency",
    "Tests",
    "Pipeline",
    "Infrastructure",
    "Failure Recovery",
)

REQUIRED_QA_THEMES = (
    "Concurrency vs Idempotency",
    "Estimated Occupancy Limitations",
    "Source-Mandated vs Team-Derived Requirements",
    "Actual AI Successes and Failures",
)


@dataclass(frozen=True)
class DefenceTopic:
    """Whole-system defence rehearsal topic linked to repository artefacts."""

    topic: str
    key_takeaway: str
    evidence_paths: tuple[str, ...]


@dataclass(frozen=True)
class DefenceQAItem:
    """Structured Q&A item for individual defence preparation."""

    theme: str
    question: str
    answer: str
    evidence_paths: tuple[str, ...]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the DEL-06 individual defence guide generator."""
    parser = argparse.ArgumentParser(description="Generate and validate the DEL-06 individual defence guide (MET-193).")
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--out-md", type=Path, default=None, help="Output Markdown path.")
    parser.add_argument("--out-json", type=Path, default=None, help="Output JSON summary path.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if any required topic or Q&A is missing.")
    return parser.parse_args(list(argv) if argv is not None else None)


DEFAULT_TEAM_HANDLES = ("Eevuskha", "Lostirsan", "alexwfaustino", "jpx2026", "judigive-prog")


def load_member_handles(repo_root: Path) -> list[str]:
    """Load unique team GitHub handles from author-handles.json (skipping _comment) plus core roster."""
    handles = set(DEFAULT_TEAM_HANDLES)
    handles_path = repo_root / "docs" / "ai-evidence" / "author-handles.json"
    if handles_path.exists():
        raw = json.loads(handles_path.read_text(encoding="utf-8"))
        for key, value in raw.items():
            if not str(key).startswith("_") and isinstance(value, str) and "@" not in value:
                handles.add(value.strip())
    return sorted(handles)


def build_cross_component_topic_matrix() -> list[DefenceTopic]:
    """Build the 9-topic cross-component rehearsal matrix required by MET-193."""
    return [
        DefenceTopic(
            topic="Requirements & Assumptions",
            key_takeaway="Distinguish Brief v1.0 obligations from v0.2 (A) assumptions and A-01..A-14 ADRs.",
            evidence_paths=(".ai/steering/product.md", ".ai/steering/decisions/", "docs/decisions/"),
        ),
        DefenceTopic(
            topic="Architecture",
            key_takeaway="4 Django/DRF services + React web + 3 simulators; sync vs async boundaries.",
            evidence_paths=("docs/testing/nfr-001-distributed-architecture.md", "docs/testing/nfr-010-sync-async.md"),
        ),
        DefenceTopic(
            topic="Data Ownership",
            key_takeaway="Database-per-service; UUID references only; no cross-service foreign keys or DB reads.",
            evidence_paths=("docs/architecture/entity-ownership.json", "docs/testing/nfr-004-private-interfaces.md"),
        ),
        DefenceTopic(
            topic="APIs & Events",
            key_takeaway="Versioned OpenAPI (/api/*/v1/*) and AsyncAPI/JSON Schema events on metro.events.",
            evidence_paths=("contracts/", "docs/testing/nfr-083-interface-contracts.md"),
        ),
        DefenceTopic(
            topic="Consistency",
            key_takeaway="Strong row-locked validation/purchase transactions + cross-component outbox/inbox.",
            evidence_paths=(
                "docs/decisions/nfr-030-ticket-validation-consistency.md",
                "docs/testing/nfr-013-retry-safety.md",
            ),
        ),
        DefenceTopic(
            topic="Tests",
            key_takeaway="@pytest.mark.req traceability across unit, integration, contract, and system suites.",
            evidence_paths=("docs/testing/nfr-080-unit-tests.md", "docs/testing/nfr-055-security.md"),
        ),
        DefenceTopic(
            topic="Pipeline",
            key_takeaway="ci.yml & scripts/ci-check.sh: ruff, contracts, gitleaks, bandit/Trivy, trailers, tests.",
            evidence_paths=(".github/workflows/ci.yml", "scripts/ci-check.sh"),
        ),
        DefenceTopic(
            topic="Infrastructure",
            key_takeaway="Docker Swarm dev stack (16 services), idempotent host setup, secrets via *_FILE.",
            evidence_paths=("deploy/stack/dev.yml", "docs/deploy/dev-host-setup.md", "docs/deploy/dev-environment.md"),
        ),
        DefenceTopic(
            topic="Failure Recovery",
            key_takeaway="Outbox/inbox deduplication, payment reconciler, DLQ handling, and 503 degradation.",
            evidence_paths=(
                "docs/testing/nfr-022-duplicate-effects.md",
                "docs/testing/e2e-06-notification-outage-recovery.md",
            ),
        ),
    ]


def build_core_defence_qa() -> list[DefenceQAItem]:
    """Build evidence-backed answers for the 4 core defence Q&A themes in MET-193."""
    return [
        DefenceQAItem(
            theme="Concurrency vs Idempotency",
            question="How do concurrency control and idempotency differ in ticket validation and purchase?",
            answer=(
                "Concurrency control (SELECT FOR UPDATE inside transaction.atomic(), FR-046/NFR-030) prevents two "
                "parallel requests from spending the same ticket journey twice. Idempotency (Idempotency-Key UUID "
                "with DB UniqueConstraint + payload hash, FR-045/NFR-013) ensures safe network retries replay the "
                "first terminal outcome without re-charging or re-validating."
            ),
            evidence_paths=(
                "docs/decisions/nfr-030-ticket-validation-consistency.md",
                "docs/testing/nfr-013-retry-safety.md",
            ),
        ),
        DefenceQAItem(
            theme="Estimated Occupancy Limitations",
            question="Why is bus occupancy an estimate and what are its limitations?",
            answer=(
                "Entrance validators record stop-level boardings without line or trip IDs (A-13), so occupancy-service "
                "attributes boardings probabilistically across candidate departures (A-03). Per Principle 9, occupancy "
                "is always presented as an estimate—never real-time telemetry or proof of over-capacity."
            ),
            evidence_paths=(
                ".ai/steering/decisions/A-03-boarding-attribution.md",
                "docs/decisions/a05-a13-validation-input-context.md",
            ),
        ),
        DefenceQAItem(
            theme="Source-Mandated vs Team-Derived Requirements",
            question="How do you separate teaching-staff requirements from team-derived refinements?",
            answer=(
                "Course Project Brief v1.0 defines core functional/architectural/verification obligations without "
                "fixing numerical SLOs (such as 500 ms, 1 s, 30 s, or 80% coverage). Requirements v0.2 marks "
                "team assumptions with (A) and preserves M/S/C priorities, while A-01..A-14 ADRs document team choices."
            ),
            evidence_paths=(".ai/steering/decisions/", "docs/testing/a12-ticket-scope-review.md"),
        ),
        DefenceQAItem(
            theme="Actual AI Successes and Failures",
            question="Where did AI agents succeed, where did they fail, and which controls caught issues?",
            answer=(
                "Agents accelerated boilerplate, tests, contracts, and local DinD verification, but human PR review "
                "caught multi-defect domain gaps (e.g., MET-41, MET-46), nginx upstream caching (MET-84), and "
                "unrun gates (addressed by scripts/ci-check.sh). CI gates (ruff, gitleaks, commit-trailers) and "
                "planted-fault tests caught regressions; human_minutes remains unknown across log.csv."
            ),
            evidence_paths=(
                "docs/ai-evidence/lifecycle.md",
                "docs/ai-evidence/human-intervention.md",
                "docs/ai-evidence/log.csv",
            ),
        ),
    ]


def check_defence_guide_completeness(markdown_text: str) -> list[str]:
    """Return any required topics, Q&A themes, or tracking sections missing from the guide."""
    missing: list[str] = []
    for topic in REQUIRED_TOPICS:
        if topic not in markdown_text:
            missing.append(f"Topic: {topic}")
    for theme in REQUIRED_QA_THEMES:
        if theme not in markdown_text:
            missing.append(f"Q&A: {theme}")
    for heading in ("## 3. Per-Member Rehearsal & Attendance Tracking", "## 4. Preparation Gaps & Resolution"):
        if heading not in markdown_text:
            missing.append(f"Heading: {heading}")
    return missing


def format_defence_guide_markdown(
    *,
    members: Sequence[str],
    topics: Sequence[DefenceTopic],
    qa_items: Sequence[DefenceQAItem],
) -> str:
    """Format the complete DEL-06 individual defence preparation guide as Markdown."""
    lines = [
        "# Individual Defence Preparation Guide (DEL-06)",
        "",
        "- **Linear Issue:** [MET-193](https://linear.app/metroisjustabus-ase/issue/MET-193)",
        "- **Related Planning Key:** `DEL-05` (`MET-192` — defence slot registration)",
        "- **Final Report Rehearsal Status:** **Pending** (awaiting `MET-190` / `DEL-03` final merge and `MET-192` booked date)",
        "",
        "---",
        "",
        "## 1. Whole-System Rehearsal Matrix (All Members)",
        "",
        "| Topic | Key Takeaway | Authoritative Evidence |",
        "|---|---|---|",
    ]
    for topic in topics:
        ev = ", ".join(f"`{p}`" for p in topic.evidence_paths)
        lines.append(f"| **{topic.topic}** | {topic.key_takeaway} | {ev} |")

    lines.extend(["", "---", "", "## 2. Core Defence Q&A Themes", ""])
    for idx, item in enumerate(qa_items, start=1):
        ev = ", ".join(f"`{p}`" for p in item.evidence_paths)
        lines.extend(
            [
                f"### 2.{idx} {item.theme}",
                f"- **Question:** {item.question}",
                f"- **Answer:** {item.answer}",
                f"- **Evidence:** {ev}",
                "",
            ]
        )

    lines.extend(
        [
            "---",
            "",
            "## 3. Per-Member Rehearsal & Attendance Tracking",
            "",
            "| Member (GitHub Handle) | Whole-System Rehearsal | Final Report Review | Actual Defence Attendance |",
            "|---|---|---|---|",
        ]
    )
    for member in members:
        lines.append(f"| `{member}` | Pending | Pending | Pending (slot via `DEL-05`) |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 4. Preparation Gaps & Resolution",
            "",
            "- **Gap 1 — Final report & system freeze:** Joint rehearsal of the complete final report depends on `MET-190` (`DEL-03`) and upstream `In Review` PRs merging to `main`.",
            "- **Gap 2 — Booked defence date:** Actual attendance tracking remains `Pending` until `DEL-05` (`MET-192`) confirms the Inforestudante defence slot.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Generate the DEL-06 defence preparation guide and run completeness checks."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    members = load_member_handles(repo_root)
    topics = build_cross_component_topic_matrix()
    qa_items = build_core_defence_qa()

    markdown = format_defence_guide_markdown(members=members, topics=topics, qa_items=qa_items)
    missing = check_defence_guide_completeness(markdown)

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(markdown, encoding="utf-8")

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "members": members,
            "topicCount": len(topics),
            "qaCount": len(qa_items),
            "missingItems": missing,
        }
        args.out_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if args.check and missing:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
