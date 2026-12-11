"""NFR-094: source revision -> CI run -> image -> running version, in dev and in production (MET-142).

Two kinds of checks, both without the dev or prod VMs:
- the workflow definitions record every deployment and reconcile production against the promoted commit;
- scripts/deploy/whats-running.sh and record-deployment.sh, run against a stand-in `docker` on PATH that answers
  like a Swarm stack, report agreement, flag each kind of mismatch and write the deployment record.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github/workflows/ci.yml"
PROMOTE = ROOT / ".github/workflows/promote-prod.yml"
WHATS_RUNNING = ROOT / "scripts/deploy/whats-running.sh"
RECORD = ROOT / "scripts/deploy/record-deployment.sh"

SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER = "fedcba9876543210fedcba9876543210fedcba98"

pytestmark = pytest.mark.req("NFR-094")

Runner = Callable[..., subprocess.CompletedProcess[str]]


def load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def step_index(steps: list[dict[str, Any]], marker: str) -> int:
    return next(i for i, s in enumerate(steps) if marker in str(s.get("run", "")))


# --- Workflow definitions ---------------------------------------------------------------------------------------


def test_images_carry_the_build_identity() -> None:
    build = load(CI)["jobs"]["build-images"]
    push = next(s for s in build["steps"] if str(s.get("uses", "")).startswith("docker/build-push-action@"))
    args = push["with"]["build-args"]
    for line in (
        "GIT_SHA=${{ github.sha }}",
        "BUILD_RUN_ID=${{ github.run_id }}",
        "BUILD_TIME=${{ env.BUILD_TIME }}",
        "IMAGE_REF=ghcr.io/${{ env.REPO }}/${{ matrix.name }}:${{ github.sha }}",
    ):
        assert line in args
    assert "org.opencontainers.image.revision=${{ github.sha }}" in push["with"]["labels"]


def test_dev_deployment_is_recorded_and_kept() -> None:
    steps = load(CI)["jobs"]["deploy-dev"]["steps"]
    record = steps[step_index(steps, "record-deployment.sh")]
    assert record["if"] == "always()"
    assert "--stack metro --environment dev" in record["run"]
    upload = next(s for s in steps if s.get("with", {}).get("name") == "deployment-record-dev")
    assert upload["if"] == "always()"


def test_production_reconciles_the_promoted_commit_after_the_smoke_check() -> None:
    steps = load(PROMOTE)["jobs"]["deploy-prod"]["steps"]
    smoke = step_index(steps, "promotion-check.sh smoke")
    reconcile_at = step_index(steps, "whats-running.sh")
    reconcile = steps[reconcile_at]
    assert reconcile_at > smoke
    assert '--stack metro --expect "$TAG"' in reconcile["run"]
    # A mismatch must fail the production job: no always(), no continue-on-error, no swallowed exit code.
    assert "if" not in reconcile
    assert not reconcile.get("continue-on-error", False)
    assert "|| true" not in reconcile["run"]
    assert reconcile["run"].rstrip().endswith('exit "$status"')


def test_production_deployment_is_recorded_and_kept_even_when_a_step_failed() -> None:
    steps = load(PROMOTE)["jobs"]["deploy-prod"]["steps"]
    record_at = step_index(steps, "record-deployment.sh")
    record = steps[record_at]
    assert record_at > step_index(steps, "recover_release.py deploy")
    assert record["if"] == "always()"
    assert "--stack metro --environment prod" in record["run"]
    assert "--summary" in record["run"]
    upload_at, upload = next(
        (i, s) for i, s in enumerate(steps) if s.get("with", {}).get("name") == "deployment-record-prod"
    )
    assert str(upload["uses"]).startswith("actions/upload-artifact@")
    assert upload["if"] == "always()"
    assert upload_at > record_at
    # The record lands before the images are pruned and GHCR is logged out.
    assert upload_at < step_index(steps, "docker image prune")


# --- Scripts against a stand-in docker --------------------------------------------------------------------------

FAKE_DOCKER = r"""
import json, os, sys

state = json.loads(open(os.environ["FAKE_DOCKER_STATE"], encoding="utf-8").read())
stack, services = state["stack"], state["services"]
args = sys.argv[1:]


def by_container(cid):
    return services[cid.removeprefix("c-")]


def by_image(iid):
    return services[iid.removeprefix("img-")]


if args[:2] == ["stack", "services"]:
    print("\n".join(f"{stack}_{name}" for name in services))
elif args[0] == "ps":
    wanted = next(a.split("=", 2)[2] for a in args if a.startswith("label=com.docker.swarm.service.name="))
    name = wanted.removeprefix(f"{stack}_")
    if services.get(name, {}).get("running", True):
        print(f"c-{name}")
elif args[:2] == ["service", "inspect"]:
    print(services[args[-1].removeprefix(f"{stack}_")]["image"])
elif args[0] == "inspect":
    print(f"img-{args[-1].removeprefix('c-')}")
elif args[:2] == ["image", "inspect"]:
    svc, fmt = by_image(args[-1]), args[3]
    if "RepoDigests" in fmt:
        print(svc.get("digest", ""))
    else:
        key = fmt.split('"')[1]
        print(svc.get("labels", {}).get(key, "<no value>"))
elif args[0] == "exec":
    svc, tool = by_container(args[1]), args[2]
    answer = svc.get("answer")
    if answer is None or (tool == "python") == svc.get("web", False):
        sys.exit(1)
    print(json.dumps(answer))
else:
    sys.exit(f"fake docker: unexpected {args}")
"""


def service(revision: str | None, answer: str | None, *, name: str = "x", web: bool = False) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "image": f"ghcr.io/example/metro/{name}:{revision or 'latest'}",
        "digest": f"ghcr.io/example/metro/{name}@sha256:{'ab' * 32}",
        "labels": {"org.opencontainers.image.source": "https://github.com/example/metro"},
        "web": web,
        "answer": None,
    }
    if revision:
        entry["labels"]["org.opencontainers.image.revision"] = revision
    if answer:
        entry["answer"] = {"service": name, "revision": answer, "runId": "42", "builtAt": "2026-12-10T00:00:00Z"}
    return entry


def healthy(revision: str = SHA) -> dict[str, dict[str, Any]]:
    return {
        "core-backend": service(revision, revision, name="core-backend"),
        "core-relay": service(revision, None, name="core-backend"),
        "web": service(revision, revision, name="web", web=True),
        "ticketing-db": {"image": "postgres:17", "digest": "postgres@sha256:" + "cd" * 32, "labels": {}},
    }


@pytest.fixture
def docker_env(tmp_path: Path) -> Runner:
    if shutil.which("bash") is None:
        pytest.skip("bash is not available")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "docker"
    fake.write_text(f"#!{sys.executable}\n{FAKE_DOCKER}", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    state = tmp_path / "state.json"

    def run(script: Path, services: dict[str, dict[str, Any]], *args: str) -> subprocess.CompletedProcess[str]:
        state.write_text(json.dumps({"stack": "metro", "services": services}), encoding="utf-8")
        env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_DOCKER_STATE": str(state)}
        return subprocess.run(
            ["bash", str(script), "--stack", "metro", *args],
            capture_output=True,
            text=True,
            env=env,
            cwd=tmp_path,
            timeout=60,
            check=False,
        )

    return run


def test_reconcile_agrees_when_every_service_runs_the_expected_commit(docker_env: Runner) -> None:
    result = docker_env(WHATS_RUNNING, healthy(), "--expect", SHA)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"OK: 1 revision(s) across the application services: {SHA}" in result.stdout
    assert "https://github.com/example/metro/actions/runs/42" in result.stdout


def test_reconcile_fails_when_production_runs_another_commit(docker_env: Runner) -> None:
    result = docker_env(WHATS_RUNNING, healthy(OTHER), "--expect", SHA)
    assert result.returncode == 2
    assert f"core-backend: running {OTHER}, expected {SHA}" in result.stdout


def test_reconcile_fails_when_services_run_different_commits(docker_env: Runner) -> None:
    services = healthy()
    services["web"] = service(OTHER, OTHER, name="web", web=True)
    result = docker_env(WHATS_RUNNING, services)
    assert result.returncode == 2
    assert "services run 2 different revisions" in result.stdout


def test_reconcile_fails_when_the_label_and_the_running_version_differ(docker_env: Runner) -> None:
    services = healthy()
    services["core-backend"] = service(SHA, OTHER, name="core-backend")
    result = docker_env(WHATS_RUNNING, services)
    assert result.returncode == 2
    assert f"core-backend: image label revision {SHA} != /health/version revision {OTHER}" in result.stdout


def test_reconcile_fails_for_an_image_built_without_a_revision(docker_env: Runner) -> None:
    services = healthy()
    services["core-backend"] = service("unknown", "unknown", name="core-backend")
    result = docker_env(WHATS_RUNNING, services)
    assert result.returncode == 2
    assert "core-backend: revision unknown" in result.stdout


def test_reconcile_requires_a_target(docker_env: Runner) -> None:
    result = subprocess.run(["bash", str(WHATS_RUNNING)], capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 1
    assert "give --stack" in result.stderr


def test_record_writes_the_source_to_running_chain(docker_env: Runner, tmp_path: Path) -> None:
    out = tmp_path / "record"
    summary = tmp_path / "summary.md"
    result = docker_env(
        RECORD,
        healthy(),
        "--environment",
        "prod",
        "--run-id",
        "7",
        "--run-url",
        "https://github.com/example/metro/actions/runs/7",
        "--out",
        str(out),
        "--summary",
        str(summary),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    record = json.loads((out / "deployment-record.json").read_text(encoding="utf-8"))
    assert record["requirement"] == "NFR-094"
    assert (record["environment"], record["runId"]) == ("prod", "7")
    by_name = {s["service"]: s for s in record["services"]}
    assert set(by_name) == {"core-backend", "core-relay", "web", "ticketing-db"}
    core = by_name["core-backend"]
    assert core["image"] == f"ghcr.io/example/metro/core-backend:{SHA}"
    assert core["digest"].endswith("@sha256:" + "ab" * 32)
    assert core["revisionLabel"] == SHA
    assert core["version"]["revision"] == SHA
    assert by_name["web"]["version"]["revision"] == SHA
    assert by_name["core-relay"]["version"] is None
    assert by_name["ticketing-db"]["revisionLabel"] is None
    assert "## Deployment record (NFR-094)" in summary.read_text(encoding="utf-8")


def test_record_marks_a_service_without_a_running_container(docker_env: Runner, tmp_path: Path) -> None:
    services = healthy()
    services["core-relay"]["running"] = False
    out = tmp_path / "record"
    result = docker_env(RECORD, services, "--environment", "prod", "--out", str(out))
    assert result.returncode == 0, result.stdout + result.stderr
    record = json.loads((out / "deployment-record.json").read_text(encoding="utf-8"))
    relay = next(s for s in record["services"] if s["service"] == "core-relay")
    assert relay["running"] is False and relay["digest"] is None
