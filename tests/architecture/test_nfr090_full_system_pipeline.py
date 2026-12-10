"""NFR-090: the pipeline builds and tests the complete system, and a failure blocks progression.

Plain pytest + PyYAML, no Django: .github/workflows/ci.yml, the component folders, the Dockerfiles and
deploy/stack/dev.yml are read from the repository. Every guard has a negative control on a mutated copy.

    uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/architecture -q
"""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github/workflows/ci.yml"
STACK_PATH = ROOT / "deploy/stack/dev.yml"
GATE_SCRIPT = ROOT / "scripts/ci/pipeline_gate.py"
COMPONENT_PARENTS = ("apps", "simulators", "packages")
# Jobs that run after or around the build, and the one that runs on pull requests only.
GATE_JOB = "pipeline-gate"
DEPLOY_JOB = "deploy-dev"
BUILD_JOB = "build-images"
MANIFEST_JOB = "artefact-manifest"
VERIFY_JOB = "verify-dev"
INTEGRATION_DEV_JOB = "integration-dev"
PR_ONLY_JOBS = {"commit-trailers"}
# Jobs that run at or after image creation (NFR-091, NFR-093, NFR-095) rather than before build-images.
POST_BUILD_JOBS = {BUILD_JOB, MANIFEST_JOB, GATE_JOB, DEPLOY_JOB, VERIFY_JOB, INTEGRATION_DEV_JOB}
# Post-gate / push-only jobs that never precede pipeline-gate (verify-dev follows deploy-dev;
# integration-dev is push-only so requiring it in pipeline-gate would fail on pull requests).
POST_GATE_JOBS = {DEPLOY_JOB, VERIFY_JOB, INTEGRATION_DEV_JOB}

pytestmark = pytest.mark.req("NFR-090")

_spec = importlib.util.spec_from_file_location("pipeline_gate", GATE_SCRIPT)
assert _spec is not None and _spec.loader is not None
pipeline_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pipeline_gate)


def load_workflow() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    # PyYAML (YAML 1.1) reads the bare key `on` as True.
    if True in data:
        data["on"] = data.pop(True)
    return data


def _needs(job: dict[str, Any]) -> set[str]:
    needs = job.get("needs", [])
    return {needs} if isinstance(needs, str) else set(needs)


def components() -> list[str]:
    """Component folders: a direct child of apps/, simulators/ or packages/ with a Python or Node project file."""
    found = []
    for parent in COMPONENT_PARENTS:
        for d in sorted((ROOT / parent).iterdir()):
            if d.is_dir() and ((d / "pyproject.toml").is_file() or (d / "package.json").is_file()):
                found.append(f"{parent}/{d.name}")
    return found


def dockerfiles() -> list[str]:
    return sorted(
        str(p.relative_to(ROOT)) for parent in ("apps", "simulators") for p in (ROOT / parent).glob("*/Dockerfile")
    )


def stack_images() -> set[str]:
    text = STACK_PATH.read_text(encoding="utf-8")
    return set(re.findall(r"image: ghcr\.io/\$\{REPO\}/([a-z0-9-]+):\$\{TAG\}", text))


# ---------- checks: each returns a list of problems, empty when the workflow is correct ----------


def check_triggers(wf: dict[str, Any]) -> list[str]:
    on = wf.get("on") or {}
    problems = []
    for event in ("pull_request", "push"):
        branches = (on.get(event) or {}).get("branches", [])
        if "main" not in branches:
            problems.append(f"workflow does not run on {event} to main")
    return problems


def check_component_tests(wf: dict[str, Any], comps: list[str]) -> list[str]:
    tested = {
        step.get("working-directory")
        for job in wf["jobs"].values()
        for step in job.get("steps", [])
        if step.get("working-directory") and re.search(r"\b(pytest|npm run test)", str(step.get("run", "")))
    }
    return [f"component {c} has no test step in ci.yml" for c in comps if c not in tested]


def check_architecture_tests(wf: dict[str, Any]) -> list[str]:
    for job in wf["jobs"].values():
        for step in job.get("steps", []):
            if re.search(r"pytest\s+tests/architecture(\s|$)", str(step.get("run", ""))):
                return []
    return ["no CI step runs pytest tests/architecture"]


def check_images_built(wf: dict[str, Any], files: list[str], images: set[str]) -> list[str]:
    build = wf["jobs"].get(BUILD_JOB, {})
    matrix = build.get("strategy", {}).get("matrix", {}).get("include", [])
    built_files = {entry.get("dockerfile") for entry in matrix}
    built_names = {entry.get("name") for entry in matrix}
    problems = [f"{f} is not built by {BUILD_JOB}" for f in files if f not in built_files]
    problems += [f"stack image {i} is not built by {BUILD_JOB}" for i in sorted(images - built_names)]
    deploy_text = json.dumps(wf["jobs"].get(DEPLOY_JOB, {}).get("steps", []))
    pull = next(
        (s for s in wf["jobs"].get(DEPLOY_JOB, {}).get("steps", []) if "docker pull" in str(s.get("run", ""))),
        None,
    )
    if pull is None:
        problems.append(f"{DEPLOY_JOB} has no docker pull step")
    else:
        pulled = set(re.findall(r"[a-z0-9-]+", str(pull["run"])))
        problems += [f"{DEPLOY_JOB} does not pull stack image {i}" for i in sorted(images - pulled)]
    if "github.sha" not in deploy_text:
        problems.append(f"{DEPLOY_JOB} does not deploy the images tagged with this commit")
    return problems


def check_blocking(wf: dict[str, Any]) -> list[str]:
    jobs = wf["jobs"]
    problems = []
    quality = set(jobs) - POST_BUILD_JOBS - PR_ONLY_JOBS
    missing = quality - _needs(jobs.get(BUILD_JOB, {}))
    problems += [f"{BUILD_JOB} does not wait for {j}" for j in sorted(missing)]

    manifest = jobs.get(MANIFEST_JOB)
    if manifest is not None and BUILD_JOB not in _needs(manifest):
        problems.append(f"{MANIFEST_JOB} does not wait for {BUILD_JOB}")

    gate = jobs.get(GATE_JOB)
    if gate is None:
        return [*problems, f"no {GATE_JOB} job"]
    missing = set(jobs) - {GATE_JOB, *POST_GATE_JOBS} - _needs(gate)
    problems += [f"{GATE_JOB} does not wait for {j}" for j in sorted(missing)]
    if str(gate.get("if", "")).replace(" ", "") != "always()":
        problems.append(f"{GATE_JOB} must run with if: always() so failures are reported")
    if "pipeline_gate.py" not in json.dumps(gate.get("steps", [])) or "toJSON(needs)" not in json.dumps(
        gate.get("steps", [])
    ):
        problems.append(f"{GATE_JOB} does not check toJSON(needs) with scripts/ci/pipeline_gate.py")

    deploy = jobs.get(DEPLOY_JOB, {})
    cond = str(deploy.get("if", "")).replace(" ", "")
    cond_without_negated_guards = cond.replace("!failure()", "").replace("!cancelled()", "")
    required_deploy_needs = {BUILD_JOB, MANIFEST_JOB, GATE_JOB}
    if not (required_deploy_needs <= _needs(deploy)):
        problems.append(f"{DEPLOY_JOB} must need {', '.join(sorted(required_deploy_needs))}")
    if (
        "always()" in cond_without_negated_guards
        or "failure()" in cond_without_negated_guards
        or "cancelled()" in cond_without_negated_guards
        or ("!failure()" in cond) != ("!cancelled()" in cond)
    ):
        problems.append(f"{DEPLOY_JOB} must not bypass failed or cancelled gates")
    if "github.event_name=='push'" not in cond or "github.ref=='refs/heads/main'" not in cond:
        problems.append(f"{DEPLOY_JOB} is not limited to push on main")
    return problems


def check_self_hosted(wf: dict[str, Any]) -> list[str]:
    problems = []
    for name, job in wf["jobs"].items():
        if "self-hosted" in json.dumps(job.get("runs-on", "")):
            cond = str(job.get("if", "")).replace(" ", "")
            if "github.event_name=='push'" not in cond:
                problems.append(f"self-hosted job {name} can run on pull requests")
    return problems


# ---------- the real repository ----------


def test_components_are_found() -> None:
    comps = components()
    assert "apps/web" in comps and "packages/metro_common" in comps and "simulators/validator-sim" in comps
    assert stack_images(), "no application image in deploy/stack/dev.yml"
    assert dockerfiles()


def test_pipeline_runs_on_repository_events() -> None:
    assert check_triggers(load_workflow()) == []


def test_every_component_is_tested() -> None:
    assert check_component_tests(load_workflow(), components()) == []


def test_architecture_guards_run_in_ci() -> None:
    assert check_architecture_tests(load_workflow()) == []


def test_every_deployable_image_is_built_and_deployed() -> None:
    assert check_images_built(load_workflow(), dockerfiles(), stack_images()) == []


def test_failures_block_build_and_deploy() -> None:
    assert check_blocking(load_workflow()) == []


def test_self_hosted_runner_never_runs_on_pull_requests() -> None:
    assert check_self_hosted(load_workflow()) == []


# ---------- negative controls ----------


def test_control_missing_trigger() -> None:
    wf = load_workflow()
    del wf["on"]["push"]
    assert check_triggers(wf) == ["workflow does not run on push to main"]


def test_control_untested_component() -> None:
    assert check_component_tests(load_workflow(), [*components(), "apps/new-service"]) == [
        "component apps/new-service has no test step in ci.yml"
    ]


def test_control_architecture_job_removed() -> None:
    wf = load_workflow()
    wf["jobs"] = {n: j for n, j in wf["jobs"].items() if "tests/architecture" not in json.dumps(j)}
    assert check_architecture_tests(wf) == ["no CI step runs pytest tests/architecture"]


def test_control_image_not_built() -> None:
    wf = load_workflow()
    matrix = wf["jobs"][BUILD_JOB]["strategy"]["matrix"]["include"]
    wf["jobs"][BUILD_JOB]["strategy"]["matrix"]["include"] = [e for e in matrix if e["name"] != "web"]
    problems = check_images_built(wf, dockerfiles(), stack_images())
    assert "apps/web/Dockerfile is not built by build-images" in problems
    assert "stack image web is not built by build-images" in problems


def test_control_new_stack_image_not_pulled() -> None:
    problems = check_images_built(load_workflow(), dockerfiles(), {*stack_images(), "route-planner"})
    assert "deploy-dev does not pull stack image route-planner" in problems


@pytest.mark.parametrize("job", ["test-web", "security", "architecture", "pipeline-guards", "quality-gate-selftest"])
def test_control_build_does_not_wait(job: str) -> None:
    wf = load_workflow()
    wf["jobs"][BUILD_JOB]["needs"] = sorted(_needs(wf["jobs"][BUILD_JOB]) - {job})
    assert f"build-images does not wait for {job}" in check_blocking(wf)


def test_control_manifest_and_gate_wait_for_post_build_dependencies() -> None:
    wf = load_workflow()
    wf["jobs"][MANIFEST_JOB]["needs"] = []
    wf["jobs"][GATE_JOB]["needs"] = sorted(_needs(wf["jobs"][GATE_JOB]) - {MANIFEST_JOB})
    problems = check_blocking(wf)
    assert "artefact-manifest does not wait for build-images" in problems
    assert "pipeline-gate does not wait for artefact-manifest" in problems


def test_control_new_job_not_in_gate() -> None:
    wf = load_workflow()
    wf["jobs"]["test-new"] = {"runs-on": "ubuntu-latest", "steps": []}
    problems = check_blocking(wf)
    assert "build-images does not wait for test-new" in problems
    assert "pipeline-gate does not wait for test-new" in problems


def test_control_gate_without_always() -> None:
    wf = load_workflow()
    del wf["jobs"][GATE_JOB]["if"]
    assert "pipeline-gate must run with if: always() so failures are reported" in check_blocking(wf)


def test_control_deploy_not_behind_gate() -> None:
    wf = load_workflow()
    wf["jobs"][DEPLOY_JOB]["needs"] = [BUILD_JOB, MANIFEST_JOB]
    wf["jobs"][DEPLOY_JOB]["if"] = "always() && github.event_name == 'push' && github.ref == 'refs/heads/main'"
    problems = check_blocking(wf)
    assert "deploy-dev must need artefact-manifest, build-images, pipeline-gate" in problems
    assert "deploy-dev must not bypass failed or cancelled gates" in problems


@pytest.mark.parametrize(
    "bad_if",
    [
        "failure() && github.event_name == 'push' && github.ref == 'refs/heads/main'",
        "!failure() && github.event_name == 'push' && github.ref == 'refs/heads/main'",
        "!cancelled() && github.event_name == 'push' && github.ref == 'refs/heads/main'",
    ],
)
def test_control_deploy_rejects_partial_or_failure_bypass(bad_if: str) -> None:
    wf = load_workflow()
    wf["jobs"][DEPLOY_JOB]["if"] = bad_if
    assert "deploy-dev must not bypass failed or cancelled gates" in check_blocking(wf)


def test_control_self_hosted_on_pull_request() -> None:
    wf = load_workflow()
    del wf["jobs"][DEPLOY_JOB]["if"]
    assert check_self_hosted(wf) == ["self-hosted job deploy-dev can run on pull requests"]


# ---------- gate script ----------


def _results(**overrides: str) -> dict[str, dict[str, Any]]:
    base = {"lint": "success", "build-images": "success", "commit-trailers": "success"}
    base.update({k.replace("_", "-"): v for k, v in overrides.items()})
    return {name: {"result": result, "outputs": {}} for name, result in base.items()}


def test_gate_passes_when_every_job_succeeded() -> None:
    assert pipeline_gate.problems(_results(), "pull_request") == []


@pytest.mark.parametrize("result", ["failure", "cancelled"])
def test_gate_fails_on_failed_or_cancelled_job(result: str) -> None:
    assert pipeline_gate.problems(_results(build_images=result), "push") == [f"build-images: {result}"]


def test_gate_allows_trailers_skipped_on_push_only() -> None:
    assert pipeline_gate.problems(_results(commit_trailers="skipped"), "push") == []
    assert pipeline_gate.problems(_results(commit_trailers="skipped"), "pull_request") == ["commit-trailers: skipped"]


def test_gate_fails_on_other_skipped_job() -> None:
    assert pipeline_gate.problems(_results(lint="skipped"), "push") == ["lint: skipped"]


def test_gate_fails_without_jobs() -> None:
    assert pipeline_gate.problems({}, "push") == ["no jobs to check"]


def test_gate_script_exit_codes(tmp_path: Path) -> None:
    def run(needs: dict[str, Any]) -> subprocess.CompletedProcess[str]:
        env = {"NEEDS": json.dumps(needs), "EVENT_NAME": "push", "PATH": ""}
        return subprocess.run(  # noqa: S603 - fixed interpreter and repository script
            [sys.executable, str(GATE_SCRIPT)], env=env, capture_output=True, text=True, check=False
        )

    ok = run(_results())
    assert ok.returncode == 0, ok.stdout + ok.stderr
    bad = run(_results(lint="failure"))
    assert bad.returncode == 1
    assert "lint: failure" in bad.stdout
