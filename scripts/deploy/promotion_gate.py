"""Production promotion gate (NFR-093, MET-141).

Decides whether a commit may be promoted to production from the CI run that built and deployed it to dev:

    python scripts/deploy/promotion_gate.py --run run.json --jobs jobs.json --sha <commit> \
        --policy deploy/promotion-gates.yml --workflow .github/workflows/ci.yml [--summary <file>]

run.json is the `workflow_run` object of the CI run; jobs.json is the response of
`GET /repos/{owner}/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100`. Exit code 0 means every gate
passed, 1 means the promotion is blocked (the reasons are printed), 2 means the configuration is wrong.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

MATRIX_EXPR = re.compile(r"\$\{\{\s*matrix\.([A-Za-z0-9_-]+)\s*\}\}")


class GateConfigError(Exception):
    """The gate list or the workflow cannot be read as expected."""


@dataclass(frozen=True)
class Policy:
    workflow: str
    required_jobs: list[str]
    not_required: dict[str, str]


def load_policy(path: Path) -> Policy:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("required_jobs"), list) or not data["required_jobs"]:
        raise GateConfigError(f"{path}: `required_jobs` must be a non-empty list")
    not_required = data.get("not_required") or {}
    if not isinstance(not_required, dict):
        raise GateConfigError(f"{path}: `not_required` must map job ids to reasons")
    return Policy(
        workflow=str(data.get("workflow", "")),
        required_jobs=[str(job) for job in data["required_jobs"]],
        not_required={str(k): str(v) for k, v in not_required.items()},
    )


def expected_check_names(workflow: dict[str, Any], required_jobs: list[str]) -> dict[str, list[str]]:
    """Job id -> the check names GitHub reports for it (matrix `include` entries expanded)."""
    jobs = workflow.get("jobs") or {}
    expected: dict[str, list[str]] = {}
    for job_id in required_jobs:
        if job_id not in jobs:
            raise GateConfigError(f"required gate {job_id!r} is not a job of the workflow")
        job = jobs[job_id] or {}
        name = str(job.get("name", job_id))
        keys = MATRIX_EXPR.findall(name)
        if not keys:
            expected[job_id] = [name]
            continue
        include = ((job.get("strategy") or {}).get("matrix") or {}).get("include")
        if not isinstance(include, list) or not include:
            raise GateConfigError(f"{job_id}: name uses matrix values but the job has no `matrix.include` list")
        names = []
        for entry in include:
            try:
                names.append(MATRIX_EXPR.sub(lambda m, e=entry: str(e[m.group(1)]), name))
            except KeyError as exc:
                raise GateConfigError(f"{job_id}: matrix entry {entry} has no value for {exc}") from exc
        expected[job_id] = names
    return expected


def evaluate(
    run: dict[str, Any],
    jobs: list[dict[str, Any]],
    sha: str,
    expected: dict[str, list[str]],
    branch: str = "main",
) -> list[str]:
    """Return the reasons that block the promotion; an empty list means every gate passed."""
    problems = []
    if run.get("event") != "push":
        problems.append(f"CI run event is {run.get('event')}, not push")
    if run.get("head_branch") != branch:
        problems.append(f"CI run branch is {run.get('head_branch')}, not {branch}")
    if run.get("head_sha") != sha:
        problems.append(f"CI run commit {run.get('head_sha')} is not the commit to deploy {sha}")
    if run.get("conclusion") != "success":
        problems.append(f"CI run concluded {run.get('conclusion') or 'without a result'}")

    by_name: dict[str, list[dict[str, Any]]] = {}
    for job in jobs:
        by_name.setdefault(str(job.get("name")), []).append(job)
    for job_id, names in expected.items():
        for name in names:
            found = by_name.get(name)
            if not found:
                problems.append(f"gate {name!r} ({job_id}) did not run")
                continue
            for job in found:
                if job.get("conclusion") != "success":
                    problems.append(f"gate {name!r} ({job_id}) concluded {job.get('conclusion') or 'without a result'}")
    return problems


def report(run: dict[str, Any], sha: str, expected: dict[str, list[str]], problems: list[str]) -> str:
    verdict = "BLOCKED" if problems else "PASSED"
    lines = [
        f"## Promotion gate {verdict} (NFR-093)",
        "",
        f"- Commit: `{sha}`",
        f"- CI run: {run.get('html_url', run.get('id', 'unknown'))} (event {run.get('event')}, "
        f"branch {run.get('head_branch')}, conclusion {run.get('conclusion')})",
        f"- Required gates: {sum(len(n) for n in expected.values())} checks from {len(expected)} jobs",
        "",
    ]
    if problems:
        lines += ["Blocked because:", *[f"- {p}" for p in problems]]
    else:
        lines += ["Every required gate concluded `success`. Production deployment may proceed after approval."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", type=Path, required=True, help="JSON of the CI workflow_run")
    parser.add_argument("--jobs", type=Path, required=True, help="JSON of the run's jobs API response")
    parser.add_argument("--sha", required=True, help="commit to promote")
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--workflow", type=Path, required=True)
    parser.add_argument("--branch", default="main")
    parser.add_argument("--summary", type=Path, help="append the Markdown report here (GITHUB_STEP_SUMMARY)")
    args = parser.parse_args(argv)

    try:
        policy = load_policy(args.policy)
        workflow = yaml.safe_load(args.workflow.read_text(encoding="utf-8"))
        expected = expected_check_names(workflow, policy.required_jobs)
        run = json.loads(args.run.read_text(encoding="utf-8"))
        jobs_doc = json.loads(args.jobs.read_text(encoding="utf-8"))
    except (OSError, ValueError, GateConfigError) as exc:
        print(f"Promotion gate configuration error: {exc}")
        return 2

    jobs = jobs_doc.get("jobs", []) if isinstance(jobs_doc, dict) else []
    problems = evaluate(run, jobs, args.sha, expected, args.branch)
    total = jobs_doc.get("total_count") if isinstance(jobs_doc, dict) else None
    if isinstance(total, int) and total > len(jobs):
        problems.append(f"job list is incomplete ({len(jobs)} of {total}); fetch every page")

    text = report(run, args.sha, expected, problems)
    print(text, end="")
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as fh:
            fh.write(text)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
