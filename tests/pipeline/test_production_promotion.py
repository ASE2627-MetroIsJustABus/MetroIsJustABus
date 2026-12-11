"""NFR-093: automatic dev deployment and gated production promotion (MET-141).

These tests check the pipeline definition and the gate logic. They are the controlled exercise that can run without
the dev and prod VMs: every required gate is failed in turn and the promotion must be blocked. A run on the real
runners is recorded separately (docs/deploy/production-promotion.md).
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github/workflows/ci.yml"
PROMOTE = ROOT / ".github/workflows/promote-prod.yml"
POLICY = ROOT / "deploy/promotion-gates.yml"
DEV_STACK = ROOT / "deploy/stack/dev.yml"
PROD_OVERRIDE = ROOT / "deploy/stack/prod.override.yml"
GATE_SCRIPT = ROOT / "scripts/deploy/promotion_gate.py"
CHECK_SCRIPT = ROOT / "scripts/deploy/promotion-check.sh"

SHA = "0123456789abcdef0123456789abcdef01234567"
REPO = "example/metro"

pytestmark = pytest.mark.req("NFR-093")

_spec = importlib.util.spec_from_file_location("promotion_gate", GATE_SCRIPT)
assert _spec is not None and _spec.loader is not None
gate = importlib.util.module_from_spec(_spec)
sys.modules["promotion_gate"] = gate
_spec.loader.exec_module(gate)


def load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    # PyYAML reads the key `on` as the boolean True.
    value = workflow.get("on", workflow.get(True))
    assert isinstance(value, dict)
    return value


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def ci_jobs() -> dict[str, Any]:
    return load(CI)["jobs"]


def expected_checks() -> dict[str, list[str]]:
    return gate.expected_check_names(load(CI), gate.load_policy(POLICY).required_jobs)


def passing_run() -> dict[str, Any]:
    return {
        "id": 42,
        "event": "push",
        "head_branch": "main",
        "head_sha": SHA,
        "conclusion": "success",
        "html_url": "https://github.com/example/metro/actions/runs/42",
    }


def passing_jobs() -> list[dict[str, Any]]:
    return [
        {"name": name, "conclusion": "success", "status": "completed"}
        for names in expected_checks().values()
        for name in names
    ]


# --- PP-3: the versioned gate list covers every CI job that runs on push ----------------------------------------


def test_gate_list_covers_every_ci_job() -> None:
    policy = gate.load_policy(POLICY)
    jobs = set(ci_jobs())
    assert set(policy.required_jobs) <= jobs, "required gate is not a job of ci.yml"
    assert set(policy.not_required) <= jobs, "exempted job is not a job of ci.yml"
    uncovered = jobs - set(policy.required_jobs) - set(policy.not_required)
    assert not uncovered, f"ci.yml jobs neither required nor exempted with a reason: {sorted(uncovered)}"
    assert all(reason.strip() for reason in policy.not_required.values())


def test_exempted_jobs_do_not_run_on_push() -> None:
    for job_id in gate.load_policy(POLICY).not_required:
        condition = str(ci_jobs()[job_id].get("if", ""))
        assert "github.event_name == 'pull_request'" in condition, f"{job_id} runs on push, so it must be a gate"


def test_dev_deployment_and_its_verification_are_gates() -> None:
    required = gate.load_policy(POLICY).required_jobs
    for job_id in (
        "build-images",
        "artefact-manifest",
        "deploy-dev",
        "verify-dev",
        "integration-dev",
        "security",
        "quality-gate-selftest",
        "pipeline-guards",
        "containerisation",
        "deployed-contracts-architecture",
        "deployed-contracts-data01",
        "deployed-contracts-duplicates",
        "deployed-contracts-isolation",
    ):
        assert job_id in required


def test_matrix_jobs_expand_to_one_check_per_image() -> None:
    names = expected_checks()["build-images"]
    assert len(names) == 8
    assert "Build image (web)" in names and "Build image (core-backend)" in names
    assert all("${{" not in name for checks in expected_checks().values() for name in checks)


def test_unknown_required_job_is_a_configuration_error() -> None:
    with pytest.raises(gate.GateConfigError, match="no-such-job"):
        gate.expected_check_names(load(CI), ["no-such-job"])


# --- PP-3, PP-6: successful promotion and blocked promotion ------------------------------------------------------


def test_all_gates_passed_allows_promotion() -> None:
    assert gate.evaluate(passing_run(), passing_jobs(), SHA, expected_checks()) == []


@pytest.mark.parametrize("job_id", gate.load_policy(POLICY).required_jobs)
def test_each_failed_required_gate_blocks_promotion(job_id: str) -> None:
    failed = expected_checks()[job_id][0]
    jobs = [dict(j, conclusion="failure") if j["name"] == failed else j for j in passing_jobs()]
    run = dict(passing_run(), conclusion="failure")
    problems = gate.evaluate(run, jobs, SHA, expected_checks())
    assert any(failed in p for p in problems), problems


@pytest.mark.parametrize("conclusion", ["skipped", "cancelled", "timed_out", "action_required", None])
def test_gate_that_did_not_succeed_blocks_even_if_run_reports_success(conclusion: str | None) -> None:
    jobs = [dict(j, conclusion=conclusion) if j["name"] == "Deploy to dev" else j for j in passing_jobs()]
    problems = gate.evaluate(passing_run(), jobs, SHA, expected_checks())
    assert problems == [f"gate 'Deploy to dev' (deploy-dev) concluded {conclusion or 'without a result'}"]


def test_missing_gate_blocks_promotion() -> None:
    jobs = [j for j in passing_jobs() if j["name"] != "Verify dev deployment (NFR-093)"]
    problems = gate.evaluate(passing_run(), jobs, SHA, expected_checks())
    assert problems == ["gate 'Verify dev deployment (NFR-093)' (verify-dev) did not run"]


def test_a_failed_attempt_next_to_a_passed_one_blocks() -> None:
    jobs = [*passing_jobs(), {"name": "Lint and format (ruff)", "conclusion": "failure"}]
    assert gate.evaluate(passing_run(), jobs, SHA, expected_checks())


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("event", "pull_request", "event is pull_request"),
        ("head_branch", "feature", "branch is feature"),
        ("head_sha", "f" * 40, "is not the commit to deploy"),
        ("conclusion", "failure", "concluded failure"),
    ],
)
def test_run_that_is_not_a_successful_main_push_blocks(field: str, value: str, message: str) -> None:
    problems = gate.evaluate(dict(passing_run(), **{field: value}), passing_jobs(), SHA, expected_checks())
    assert any(message in p for p in problems), problems


def test_cli_reports_and_exits_with_gate_result(tmp_path: Path) -> None:
    run_file, jobs_file, summary = tmp_path / "run.json", tmp_path / "jobs.json", tmp_path / "summary.md"
    run_file.write_text(json.dumps(passing_run()))
    jobs_file.write_text(json.dumps({"total_count": len(passing_jobs()), "jobs": passing_jobs()}))
    args = [
        sys.executable,
        str(GATE_SCRIPT),
        "--run",
        str(run_file),
        "--jobs",
        str(jobs_file),
        "--sha",
        SHA,
        "--policy",
        str(POLICY),
        "--workflow",
        str(CI),
        "--summary",
        str(summary),
    ]
    ok = subprocess.run(args, capture_output=True, text=True, check=False)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "Promotion gate PASSED" in ok.stdout
    assert SHA in summary.read_text()

    blocked_jobs = [dict(j, conclusion="failure") if j["name"] == "Tests (web)" else j for j in passing_jobs()]
    jobs_file.write_text(json.dumps({"total_count": len(blocked_jobs), "jobs": blocked_jobs}))
    blocked = subprocess.run(args, capture_output=True, text=True, check=False)
    assert blocked.returncode == 1
    assert "Promotion gate BLOCKED" in blocked.stdout
    assert "gate 'Tests (web)' (test-web) concluded failure" in blocked.stdout


def test_cli_blocks_when_job_list_is_truncated(tmp_path: Path) -> None:
    run_file, jobs_file = tmp_path / "run.json", tmp_path / "jobs.json"
    run_file.write_text(json.dumps(passing_run()))
    jobs_file.write_text(json.dumps({"total_count": len(passing_jobs()) + 1, "jobs": passing_jobs()}))
    result = subprocess.run(
        [
            sys.executable,
            str(GATE_SCRIPT),
            "--run",
            str(run_file),
            "--jobs",
            str(jobs_file),
            "--sha",
            SHA,
            "--policy",
            str(POLICY),
            "--workflow",
            str(CI),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "job list is incomplete" in result.stdout


# --- PP-1, PP-2: automatic dev deployment and its verification ---------------------------------------------------


def test_dev_deploys_automatically_on_main_push() -> None:
    jobs = ci_jobs()
    deploy = jobs["deploy-dev"]
    assert "push" in triggers(load(CI)) and triggers(load(CI))["push"]["branches"] == ["main"]
    assert "github.event_name == 'push'" in deploy["if"] and "refs/heads/main" in deploy["if"]
    assert {"build-images", "artefact-manifest"} <= set(as_list(deploy["needs"]))
    assert deploy["environment"] == "dev"
    assert as_list(deploy["runs-on"]) == ["self-hosted", "dev"]


def test_verify_dev_follows_the_dev_deployment_and_records_the_manifest() -> None:
    job = ci_jobs()["verify-dev"]
    assert job["needs"] == ["deploy-dev"]
    assert job["environment"] == "dev"
    assert as_list(job["runs-on"]) == ["self-hosted", "dev"]
    assert job["if"] == ci_jobs()["deploy-dev"]["if"]
    script = "\n".join(str(step.get("run", "")) for step in job["steps"])
    assert "promotion-check.sh record" in script and "promotion-check.sh smoke" in script
    uploads = [s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
    assert uploads and uploads[0]["with"]["name"] == "dev-promotion-manifest"


def test_pipeline_gate_tests_run_before_images_are_built() -> None:
    assert "pipeline-guards" in ci_jobs()["build-images"]["needs"]


def test_no_job_of_the_gate_chain_bypasses_a_failure() -> None:
    for job_id in gate.load_policy(POLICY).required_jobs:
        job = ci_jobs()[job_id]
        if job_id == "pipeline-gate":
            # pipeline-gate uses if: always() so it runs and fails via pipeline_gate.py when any need fails.
            steps_text = yaml.safe_dump(job.get("steps", []))
            assert "scripts/ci/pipeline_gate.py" in steps_text and "toJSON(needs)" in steps_text
        else:
            assert "always()" not in str(job.get("if", "")), job_id
        assert not job.get("continue-on-error"), job_id
        for step in job.get("steps", []):
            if step.get("continue-on-error"):
                pytest.fail(f"{job_id}: step {step.get('name')} may not continue on error")


# --- PP-4, PP-5, PP-7, PP-8: the production promotion workflow ---------------------------------------------------


def test_promotion_starts_after_ci_on_main() -> None:
    on = triggers(load(PROMOTE))
    assert on["workflow_run"]["workflows"] == [load(CI)["name"]]
    assert on["workflow_run"]["types"] == ["completed"]
    assert on["workflow_run"]["branches"] == ["main"]
    assert set(on) == {"workflow_run"}


def test_pull_request_code_never_reaches_the_promotion() -> None:
    wf = load(PROMOTE)
    assert wf["permissions"] == {"contents": "read"}
    condition = wf["jobs"]["gate"]["if"]
    assert "github.event.workflow_run.event == 'push'" in condition
    assert "github.event.workflow_run.head_repository.full_name == github.repository" in condition
    for job in wf["jobs"].values():
        for step in job["steps"]:
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                assert step["with"]["ref"] == "${{ github.event.workflow_run.head_sha }}"
                assert step["with"]["persist-credentials"] is False


def test_production_needs_the_gate_and_an_approval() -> None:
    wf = load(PROMOTE)
    gate_job, deploy = wf["jobs"]["gate"], wf["jobs"]["deploy-prod"]
    assert as_list(gate_job["runs-on"]) == ["ubuntu-latest"]
    script = "\n".join(str(s.get("run", "")) for s in gate_job["steps"])
    assert "scripts/deploy/promotion_gate.py" in script and "deploy/promotion-gates.yml" in script
    assert deploy["needs"] == "gate" or deploy["needs"] == ["gate"]
    assert "if" not in deploy or "always()" not in str(deploy["if"])
    assert deploy["environment"]["name"] == "production"
    assert as_list(deploy["runs-on"]) == ["self-hosted", "prod"]
    assert wf["concurrency"]["cancel-in-progress"] is False


def test_production_deploys_the_dev_artefact_without_rebuilding() -> None:
    deploy = load(PROMOTE)["jobs"]["deploy-prod"]
    steps = deploy["steps"]
    text = yaml.safe_dump(steps)
    assert not re.search(r"docker (image |buildx )?build\b", text), "production must not build images"
    assert "build-push-action" not in text
    assert deploy["env"]["TAG"] == "${{ github.event.workflow_run.head_sha }}"
    names = [str(s.get("run", "")) for s in steps]
    order = [
        next(i for i, r in enumerate(names) if marker in r)
        for marker in (
            "promotion-check.sh verify",
            "check-dev-environment.sh pre",
            "recover_release.py deploy",
            "promotion-check.sh smoke",
        )
    ]
    assert order == sorted(order), "production steps are out of order"
    downloads = [s for s in steps if str(s.get("uses", "")).startswith("actions/download-artifact@")]
    assert downloads[0]["with"]["name"] == "dev-promotion-manifest"
    assert downloads[0]["with"]["run-id"] == "${{ github.event.workflow_run.id }}"
    deploy_cmd = next(r for r in names if "recover_release.py deploy" in r)
    coordinator = next(s for s in steps if "recover_release.py deploy" in str(s.get("run", "")))
    assert coordinator["env"]["RELEASE_PREPARE"] == "bash scripts/deploy/run-ticketing-migrations.sh"
    assert not coordinator.get("continue-on-error", False)
    assert "if" not in coordinator
    assert "--file deploy/stack/dev.yml --file deploy/stack/prod.override.yml" in deploy_cmd


# --- Production stack override ----------------------------------------------------------------------------------


def merged_environment(service: str) -> dict[str, Any]:
    base = load(DEV_STACK)["services"][service].get("environment", {}) or {}
    override = (load(PROD_OVERRIDE)["services"].get(service, {}) or {}).get("environment", {}) or {}
    return {**base, **override}


def test_override_only_names_services_of_the_dev_stack() -> None:
    assert set(load(PROD_OVERRIDE)["services"]) <= set(load(DEV_STACK)["services"])


def test_production_keeps_no_dev_identity_or_host() -> None:
    for service in load(DEV_STACK)["services"]:
        env = merged_environment(service)
        if "JWT_ISSUER" in env:
            assert env["JWT_ISSUER"] == "metro-prod", service
        hosts = str(env.get("ALLOWED_HOSTS", ""))
        assert "10.17.0.81" not in hosts and "metro.dei.uc.pt" not in hosts, service
        if "ALLOWED_HOSTS" in env and service != "payment-sim":
            assert "${PROD_PUBLIC_HOST}" in hosts, service


def test_smoked_services_allow_loopback_host() -> None:
    dev_services = load(DEV_STACK)["services"]
    for service in ("ticketing-service", "core-backend", "notification-service", "occupancy-service"):
        dev_hosts = str((dev_services[service].get("environment") or {}).get("ALLOWED_HOSTS", ""))
        prod_hosts = str(merged_environment(service).get("ALLOWED_HOSTS", ""))
        assert '"127.0.0.1"' in dev_hosts, service
        assert '"127.0.0.1"' in prod_hosts, service


# --- PP-2, PP-5: promotion-check.sh record / verify (offline mode, no Docker daemon) ---------------------------


def run_check(mode: str, tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    bash = shutil.which("bash")
    assert bash
    full_env = {"PATH": os.environ["PATH"], "REPO": REPO, "TAG": SHA, **env}
    return subprocess.run(
        [bash, str(CHECK_SCRIPT), mode], cwd=ROOT, env=full_env, capture_output=True, text=True, check=False
    )


def stack_apps() -> dict[str, str]:
    """Service name -> application image name for every ghcr.io/${REPO} service of the dev stack."""
    apps = {}
    for service, spec in load(DEV_STACK)["services"].items():
        image = str(spec["image"])
        if image.startswith("ghcr.io/${REPO}/"):
            apps[service] = image.split("/")[2].split(":")[0]
    return apps


def write_offline_state(tmp_path: Path, tag: str = SHA, digest_suffix: str = "a") -> dict[str, str]:
    services = tmp_path / "services.txt"
    services.write_text(
        "".join(f"metro_{svc} ghcr.io/{REPO}/{img}:{tag}\n" for svc, img in stack_apps().items()), encoding="utf-8"
    )
    digests = tmp_path / "digests.txt"
    digests.write_text(
        "".join(
            f"ghcr.io/{REPO}/{img}:{SHA} ghcr.io/{REPO}/{img}@sha256:{img.replace('-', '')[:8]}{digest_suffix}\n"
            for img in sorted(set(stack_apps().values()))
        ),
        encoding="utf-8",
    )
    return {"CHECK_SERVICE_IMAGES_FILE": str(services), "CHECK_IMAGE_DIGESTS_FILE": str(digests)}


def test_record_writes_a_manifest_when_dev_runs_the_commit(tmp_path: Path) -> None:
    manifest = tmp_path / "promotion-manifest.txt"
    result = run_check("record", tmp_path, MANIFEST=str(manifest), **write_offline_state(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    lines = manifest.read_text().splitlines()
    assert f"repo {REPO}" in lines and f"tag {SHA}" in lines
    images = [line for line in lines if line.startswith("image ")]
    assert len(images) == len(set(stack_apps().values())) == 6


def test_record_blocks_when_a_dev_service_runs_another_version(tmp_path: Path) -> None:
    state = write_offline_state(tmp_path)
    services = Path(state["CHECK_SERVICE_IMAGES_FILE"])
    services.write_text(services.read_text().replace(f"web:{SHA}", "web:" + "1" * 40), encoding="utf-8")
    result = run_check("record", tmp_path, MANIFEST=str(tmp_path / "m.txt"), **state)
    assert result.returncode == 1
    assert "metro_web runs ghcr.io/example/metro/web:1111" in result.stdout
    assert not (tmp_path / "m.txt").exists()


def test_verify_passes_for_the_same_digests(tmp_path: Path) -> None:
    manifest = tmp_path / "promotion-manifest.txt"
    state = write_offline_state(tmp_path)
    assert run_check("record", tmp_path, MANIFEST=str(manifest), **state).returncode == 0
    result = run_check("verify", tmp_path, MANIFEST=str(manifest), **state)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "same images as dev" in result.stdout


def test_verify_blocks_a_rebuilt_or_retagged_image(tmp_path: Path) -> None:
    manifest = tmp_path / "promotion-manifest.txt"
    assert run_check("record", tmp_path, MANIFEST=str(manifest), **write_offline_state(tmp_path)).returncode == 0
    result = run_check("verify", tmp_path, MANIFEST=str(manifest), **write_offline_state(tmp_path, digest_suffix="b"))
    assert result.returncode == 1
    assert "digest differs" in result.stdout


def test_verify_blocks_a_manifest_of_another_commit(tmp_path: Path) -> None:
    manifest = tmp_path / "promotion-manifest.txt"
    state = write_offline_state(tmp_path)
    assert run_check("record", tmp_path, MANIFEST=str(manifest), **state).returncode == 0
    result = run_check("verify", tmp_path, MANIFEST=str(manifest), **dict(state, TAG="2" * 40))
    assert result.returncode == 1
    assert "manifest is for tag" in result.stdout


def test_verify_blocks_without_a_manifest(tmp_path: Path) -> None:
    result = run_check("verify", tmp_path, MANIFEST=str(tmp_path / "absent.txt"), **write_offline_state(tmp_path))
    assert result.returncode == 1
    assert "manifest not found" in result.stdout
