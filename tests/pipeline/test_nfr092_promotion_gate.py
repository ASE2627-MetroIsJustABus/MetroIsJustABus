"""NFR-092: integration and system validation run before each promotion, and a failing one blocks it (MET-140).

Two promotion stages:
- push to main -> `deploy-dev` (ci.yml): every integration/system job must be an ancestor of `deploy-dev`, directly
  in its `needs` or through the NFR-090 `pipeline-gate`, and `deploy-dev` must not run after a failed ancestor;
- CI success -> production (promote-prod.yml): every integration/system job must be a required gate of
  deploy/promotion-gates.yml, and the gate refuses unless the CI run is a successful push to main.

Integration/system jobs are found from what they run (system runners, `-m integration`, real PostgreSQL/RabbitMQ
services, the dev-VM integration script), so a new one is covered without editing this file; the known ones are
pinned so the detection itself cannot silently shrink. Negative controls remove a job from each chain.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github/workflows/ci.yml"
PROMOTE = ROOT / ".github/workflows/promote-prod.yml"
POLICY = ROOT / "deploy/promotion-gates.yml"
SHA = "0123456789abcdef0123456789abcdef01234567"

INTEGRATION_OR_SYSTEM = re.compile(
    r"tests/system/run_|run-dev-integration\.sh|-m integration|run_containerised_environment|postgres:|rabbitmq:"
)
KNOWN = {
    "deployed-contracts-architecture",
    "deployed-contracts-data01",
    "deployed-contracts-duplicates",
    "deployed-contracts-isolation",
    "containerisation",
    "test-ticketing",
    "test-core",
    "test-notification",
    "test-occupancy",
    "integration-dev",
}

pytestmark = pytest.mark.req("NFR-092")


def _load(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module while the file executes
    spec.loader.exec_module(module)
    return module


pipeline_gate = _load(ROOT / "scripts/ci/pipeline_gate.py", "nfr092_pipeline_gate")
promotion_gate = _load(ROOT / "scripts/deploy/promotion_gate.py", "nfr092_promotion_gate")


def _workflow(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if True in data:  # PyYAML reads the bare key `on` as True
        data["on"] = data.pop(True)
    return data


def _needs(job: dict[str, Any]) -> set[str]:
    needs = job.get("needs", [])
    return {needs} if isinstance(needs, str) else set(needs)


def integration_system_jobs(jobs: dict[str, Any]) -> set[str]:
    return {name for name, job in jobs.items() if INTEGRATION_OR_SYSTEM.search(json.dumps(job))}


def ancestors(jobs: dict[str, Any], name: str) -> set[str]:
    seen: set[str] = set()
    todo = list(_needs(jobs[name]))
    while todo:
        job = todo.pop()
        if job not in seen:
            seen.add(job)
            todo.extend(_needs(jobs.get(job, {})))
    return seen


def missing_before_dev(jobs: dict[str, Any]) -> list[str]:
    """Integration/system jobs that `deploy-dev` does not wait for (directly or through pipeline-gate)."""
    return sorted(integration_system_jobs(jobs) - ancestors(jobs, "deploy-dev"))


def missing_before_prod(jobs: dict[str, Any], required: list[str]) -> list[str]:
    """Integration/system jobs that the production promotion gate does not require."""
    return sorted(integration_system_jobs(jobs) - set(required))


JOBS = _workflow(CI)["jobs"]
POLICY_DOC = promotion_gate.load_policy(POLICY)
EXPECTED = promotion_gate.expected_check_names(_workflow(CI), POLICY_DOC.required_jobs)


def _green_jobs() -> list[dict[str, Any]]:
    return [{"name": name, "conclusion": "success"} for names in EXPECTED.values() for name in names]


def _run(**overrides: Any) -> dict[str, Any]:
    run = {"event": "push", "head_branch": "main", "head_sha": SHA, "conclusion": "success"}
    run.update(overrides)
    return run


# Stage 1: push to main -> deploy-dev


def test_the_detection_finds_every_known_integration_and_system_job() -> None:
    assert KNOWN <= integration_system_jobs(JOBS)


def test_every_integration_and_system_job_precedes_the_dev_deployment() -> None:
    assert missing_before_dev(JOBS) == []
    assert "integration-dev" in _needs(JOBS["deploy-dev"]), "the dev-VM integration/system tests gate deploy-dev"


def test_the_dev_deployment_never_runs_after_a_failed_or_cancelled_validation() -> None:
    condition = str(JOBS["deploy-dev"].get("if", ""))
    assert "!failure()" in condition and "!cancelled()" in condition and "always()" not in condition
    assert "refs/heads/main" in condition and "'push'" in condition


def test_control_integration_dev_removed_from_deploy_dev_is_caught() -> None:
    jobs = copy.deepcopy(JOBS)
    jobs["deploy-dev"]["needs"] = sorted(_needs(jobs["deploy-dev"]) - {"integration-dev"})
    assert missing_before_dev(jobs) == ["integration-dev"]


def test_control_integration_job_removed_from_the_full_system_gate_is_caught() -> None:
    jobs = copy.deepcopy(JOBS)
    for owner in ("pipeline-gate", "build-images"):
        jobs[owner]["needs"] = sorted(_needs(jobs[owner]) - {"test-ticketing"})
    assert missing_before_dev(jobs) == ["test-ticketing"]


@pytest.mark.parametrize("job", sorted(integration_system_jobs(JOBS) & _needs(JOBS["pipeline-gate"])))
@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_the_full_system_gate_blocks_on_a_failed_integration_or_system_job(job: str, result: str) -> None:
    needs = {name: {"result": "success"} for name in _needs(JOBS["pipeline-gate"])}
    needs["commit-trailers"] = {"result": "skipped"}  # pull-request-only job, allowed to skip on push
    assert pipeline_gate.problems(needs, "push") == []
    needs[job] = {"result": result}
    assert pipeline_gate.problems(needs, "push") == [f"{job}: {result}"]


# Stage 2: CI success -> production


def test_every_integration_and_system_job_is_a_required_promotion_gate() -> None:
    assert missing_before_prod(JOBS, POLICY_DOC.required_jobs) == []


def test_control_integration_job_dropped_from_the_promotion_gates_is_caught() -> None:
    required = [job for job in POLICY_DOC.required_jobs if job != "integration-dev"]
    assert missing_before_prod(JOBS, required) == ["integration-dev"]


def test_production_waits_for_the_gate_of_a_completed_ci_run_on_main() -> None:
    promote = _workflow(PROMOTE)
    trigger = promote["on"]["workflow_run"]
    assert trigger["workflows"] == ["CI"] and trigger["types"] == ["completed"] and trigger["branches"] == ["main"]
    gate_if = " ".join(str(promote["jobs"]["gate"]["if"]).split())
    assert "github.event.workflow_run.event == 'push'" in gate_if
    assert "head_repository.full_name == github.repository" in gate_if
    assert _needs(promote["jobs"]["deploy-prod"]) == {"gate"}
    assert "promotion_gate.py" in json.dumps(promote["jobs"]["gate"]["steps"])


def test_the_promotion_gate_passes_a_successful_push_to_main() -> None:
    assert promotion_gate.evaluate(_run(), _green_jobs(), SHA, EXPECTED) == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"conclusion": "failure"},
        {"conclusion": "cancelled"},
        {"conclusion": None},
        {"event": "pull_request"},
        {"head_branch": "feature"},
        {"head_sha": "f" * 40},
    ],
)
def test_the_promotion_gate_refuses_anything_but_a_successful_push_to_main(overrides: dict[str, Any]) -> None:
    assert promotion_gate.evaluate(_run(**overrides), _green_jobs(), SHA, EXPECTED) != []


@pytest.mark.parametrize("job_id", sorted(integration_system_jobs(JOBS)))
@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped"])
def test_the_promotion_gate_blocks_on_each_failed_integration_or_system_job(job_id: str, conclusion: str) -> None:
    jobs = _green_jobs()
    for job in jobs:
        if job["name"] in EXPECTED[job_id]:
            job["conclusion"] = conclusion
    problems = promotion_gate.evaluate(_run(), jobs, SHA, EXPECTED)
    assert problems and all(job_id in problem for problem in problems)
    missing = [job for job in _green_jobs() if job["name"] not in EXPECTED[job_id]]
    assert any("did not run" in p for p in promotion_gate.evaluate(_run(), missing, SHA, EXPECTED))
