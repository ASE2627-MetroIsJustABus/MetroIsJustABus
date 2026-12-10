"""NFR-095 / MET-143: dev and prod stay separate, and the self-hosted dev runner only touches throw-away resources.

Static guards over the committed CI, stack and test-runner files, plus behaviour tests of the runner guard script
(with a fake `docker` on PATH) and of the JUnit gate. They need no Docker daemon, VM or credentials.
"""

import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any  # Any: parsed YAML documents

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CI = ROOT / ".github/workflows/ci.yml"
DEV_STACK = ROOT / "deploy/stack/dev.yml"
SYSTEM_COMPOSE = ROOT / "tests/system/distributed-architecture.compose.yml"
GUARD = ROOT / "scripts/ci/check-runner-environment.sh"
INTEGRATION = ROOT / "scripts/ci/run-dev-integration.sh"
JUNIT_GATE = ROOT / "scripts/ci/junit_gate.py"

pytestmark = [pytest.mark.req("NFR-095")]


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _jobs() -> dict[str, dict[str, Any]]:
    return _load(CI)["jobs"]


def _self_hosted(job: dict[str, Any]) -> bool:
    runs_on = job.get("runs-on", [])
    return "self-hosted" in (runs_on if isinstance(runs_on, list) else [runs_on])


def test_workflow_has_no_privileged_triggers() -> None:
    workflow = _load(CI)
    triggers = workflow.get("on", workflow.get(True))  # YAML 1.1 reads the key `on` as True
    assert set(triggers) == {"pull_request", "push"}


def test_self_hosted_jobs_run_only_after_merge_and_only_on_the_dev_runner() -> None:
    self_hosted = {name: job for name, job in _jobs().items() if _self_hosted(job)}
    assert {"deploy-dev", "integration-dev"} <= set(self_hosted)
    for name, job in self_hosted.items():
        assert job["runs-on"] == ["self-hosted", "dev"], name
        assert job["environment"] == "dev", name
        condition = job["if"]
        assert "github.event_name == 'push'" in condition and "refs/heads/main" in condition, name
        assert "pull_request" not in condition, name


def test_integration_dev_checks_the_runner_before_anything_else() -> None:
    job = _jobs()["integration-dev"]
    steps = job["steps"]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0]["with"]["persist-credentials"] is False
    assert steps[1]["run"].strip() == "bash scripts/ci/check-runner-environment.sh dev"
    later = [step for step in steps[2:] if "run" in step and "if" in step and "always()" not in step["if"]]
    assert later and all("steps.guard.outcome == 'success'" in step["if"] for step in later)
    assert job["needs"] == ["build-images"]
    assert job["permissions"] == {"contents": "read", "packages": "read"}


def test_integration_dev_uses_no_environment_secret() -> None:
    text = yaml.safe_dump(_jobs()["integration-dev"])
    assert set(re.findall(r"secrets\.([A-Za-z0-9_]+)", text)) == {"GITHUB_TOKEN"}


def test_integration_dev_runs_integration_and_system_tests() -> None:
    runs = "\n".join(step.get("run", "") for step in _jobs()["integration-dev"]["steps"])
    assert "scripts/ci/run-dev-integration.sh" in runs
    for runner in (
        "run_distributed_architecture.py",
        "run_sync_async.py",
        "run_call_timeouts.py",
        "run_acceptance_e2e.py",
    ):
        assert f"tests/system/{runner}" in runs


def test_dev_stack_is_configured_as_development_only() -> None:
    stack = _load(DEV_STACK)
    issuers = {
        service["environment"]["JWT_ISSUER"]
        for service in stack["services"].values()
        if isinstance(service.get("environment"), dict) and "JWT_ISSUER" in service["environment"]
    }
    assert issuers == {"metro-dev"}
    names = [*stack.get("secrets", {}), *stack.get("volumes", {}), *stack.get("networks", {})]
    assert names and not [name for name in names if "prod" in name.lower()]
    for name, volume in (stack.get("volumes") or {}).items():
        assert not (volume or {}).get("external"), f"dev volume {name} must be local to the dev Swarm"


def test_system_test_stack_is_disposable_and_loopback_only() -> None:
    compose = _load(SYSTEM_COMPOSE)
    for kind in ("volumes", "networks", "secrets"):
        for name, item in (compose.get(kind) or {}).items():
            assert not (item or {}).get("external"), f"{kind} {name} must be owned by the test project"
    for name, service in compose["services"].items():
        for port in service.get("ports", []):
            assert re.fullmatch(r"127\.0\.0\.1::\d+", str(port)), f"{name}: {port} must be a random loopback port"
        assert service.get("network_mode") != "host", name


def test_integration_runner_starts_only_throw_away_containers() -> None:
    script = INTEGRATION.read_text(encoding="utf-8")
    docker_lines = "\n".join(line for line in script.splitlines() if "mkdir" not in line)
    assert re.findall(r"-p (\S+)", docker_lines) == ["127.0.0.1::5432", "127.0.0.1::5672", "127.0.0.1::8000"]
    mounts = re.findall(r'-v "([^"]+)"', script)
    assert mounts and all(mount.startswith("$SECRETS/") for mount in mounts)
    for forbidden in ("--network", "docker secret", "docker volume", "docker stack", "docker service"):
        assert forbidden not in script, forbidden
    # Swarm names the dev stack's resources metro_<name> (metro_default, metro_ticketing-db, ...).
    assert not re.findall(r"\bmetro_(?!ci\b)[\w-]+", script)
    assert "docker rm -fv $ids" in script and "trap cleanup EXIT" in script
    assert "--user rabbitmq" in script or "gosu rabbitmq" in script


def _fake_docker(tmp_path: Path, swarm_state: str, label: str) -> dict[str, str]:
    fake = tmp_path / "docker"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        'case "$1" in\n'
        f"  info) echo '{swarm_state}' ;;\n"
        f"  node) echo '{label}' ;;\n"
        "  *) exit 99 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = {key: value for key, value in os.environ.items() if key != "GITHUB_EVENT_NAME"}
    env["PATH"] = f"{tmp_path}{os.pathsep}{env['PATH']}"
    return env


@pytest.mark.parametrize(
    ("argument", "event", "swarm_state", "label", "passes", "reason"),
    [
        ("dev", "push", "active", "dev", True, "metro.environment=dev"),
        ("dev", "push", "active", "prod", False, "is 'prod', expected 'dev'"),
        ("dev", "push", "active", "<no value>", False, "is not set"),
        ("dev", "push", "inactive", "dev", False, "not an active Swarm node"),
        ("dev", "pull_request", "active", "dev", False, "must not run on the self-hosted runner"),
        ("prod", "push", "active", "prod", False, "production never runs tests"),
    ],
)
def test_runner_guard(
    tmp_path: Path, argument: str, event: str, swarm_state: str, label: str, passes: bool, reason: str
) -> None:
    env = _fake_docker(tmp_path, swarm_state, label)
    env["GITHUB_EVENT_NAME"] = event
    result = subprocess.run(["bash", str(GUARD), argument], env=env, capture_output=True, text=True, check=False)
    assert (result.returncode == 0) is passes
    assert reason in result.stdout + result.stderr


def _junit(path: Path, tests: int, skipped: int = 0, failures: int = 0) -> Path:
    path.write_text(
        f'<testsuites><testsuite name="pytest" tests="{tests}" skipped="{skipped}" failures="{failures}" '
        'errors="0"/></testsuites>',
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    ("tests", "skipped", "failures", "passes"),
    [(3, 0, 0, True), (3, 1, 0, False), (3, 0, 1, False), (0, 0, 0, False)],
)
def test_junit_gate_rejects_skips_failures_and_empty_runs(
    tmp_path: Path, tests: int, skipped: int, failures: int, passes: bool
) -> None:
    good = _junit(tmp_path / "good.xml", 2)
    report = _junit(tmp_path / "component.xml", tests, skipped, failures)
    result = subprocess.run(
        [sys.executable, str(JUNIT_GATE), str(good), str(report)], capture_output=True, text=True, check=False
    )
    assert (result.returncode == 0) is passes, result.stdout


def test_junit_gate_rejects_a_missing_report(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(JUNIT_GATE), str(tmp_path / "absent.xml")], capture_output=True, text=True, check=False
    )
    assert result.returncode == 1 and "report missing" in result.stdout
