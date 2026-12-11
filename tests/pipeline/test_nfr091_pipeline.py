"""NFR-091: the pipeline runs the quality gates before it creates versioned deployable artefacts.

Plain pytest with PyYAML, no Docker: the guards read .github/workflows/ci.yml so a change that lets an image be
built or promoted without its gates fails here. Spec: .ai/sdd/specs/pipeline-artefacts/.

    uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/pipeline -q
"""

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/ci.yml"
# Jobs that come after the gates; every other job is a gate.
DOWNSTREAM = {"build-images", "artefact-manifest", "pipeline-gate", "deploy-dev", "verify-dev", "integration-dev"}
# Runs on pull requests only: as a `needs` entry it would skip the build on push to main (design.md).
PR_ONLY_GATES = {"commit-trailers"}
# Dockerfiles that are not deployable components.
NOT_DEPLOYABLE = {"contracts/deployed/Dockerfile"}

pytestmark = pytest.mark.req("NFR-091")


def _workflow() -> dict[str, Any]:
    data: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return data


def _jobs() -> dict[str, dict[str, Any]]:
    jobs: dict[str, dict[str, Any]] = _workflow()["jobs"]
    return jobs


def _needs(job: dict[str, Any]) -> set[str]:
    needs = job.get("needs", [])
    return {needs} if isinstance(needs, str) else set(needs)


def _step(job: dict[str, Any], step_id: str) -> dict[str, Any]:
    for step in job["steps"]:
        if step.get("id") == step_id:
            return dict(step)
    raise AssertionError(f"step id '{step_id}' not found")


def _matrix() -> list[dict[str, str]]:
    include: list[dict[str, str]] = _jobs()["build-images"]["strategy"]["matrix"]["include"]
    return include


def test_build_waits_for_every_gate() -> None:
    jobs = _jobs()
    gates = set(jobs) - DOWNSTREAM - PR_ONLY_GATES
    assert _needs(jobs["build-images"]) == gates


def test_pr_only_gate_exception_stays_pr_only() -> None:
    for name in PR_ONLY_GATES:
        assert _jobs()[name]["if"] == "github.event_name == 'pull_request'"


def test_every_deployable_dockerfile_is_built() -> None:
    dockerfiles = {
        p.relative_to(ROOT).as_posix()
        for p in ROOT.glob("**/Dockerfile")
        if not {"node_modules", ".venv"}.intersection(p.parts)
    }
    assert {m["dockerfile"] for m in _matrix()} == dockerfiles - NOT_DEPLOYABLE


def test_images_are_versioned_by_revision() -> None:
    build = _step(_jobs()["build-images"], "build")["with"]
    assert build["tags"] == "ghcr.io/${{ env.REPO }}/${{ matrix.name }}:${{ github.sha }}"
    assert "latest" not in build["tags"]
    labels = {line.strip() for line in build["labels"].splitlines()}
    assert "org.opencontainers.image.revision=${{ github.sha }}" in labels
    assert "org.opencontainers.image.version=${{ github.sha }}" in labels
    assert "org.opencontainers.image.source=${{ github.server_url }}/${{ github.repository }}" in labels


def test_images_published_only_on_push() -> None:
    build = _step(_jobs()["build-images"], "build")["with"]
    assert build["push"] == "${{ github.event_name == 'push' }}"
    assert "github.event_name == 'push'" in _jobs()["deploy-dev"]["if"]


def test_every_image_records_its_digest() -> None:
    job = _jobs()["build-images"]
    record = _step(job, "record")
    assert "steps.build.outputs.digest" in str(record["env"])
    assert "scripts/pipeline/artefacts.py record" in record["run"]
    upload = _step(job, "upload-record")["with"]
    assert upload["name"] == "artefact-${{ matrix.name }}"
    assert int(upload["retention-days"]) >= 30


def test_manifest_job_combines_every_component() -> None:
    job = _jobs()["artefact-manifest"]
    assert _needs(job) == {"build-images"}
    expected = job["env"]["COMPONENTS"].split()
    assert sorted(expected) == sorted(m["name"] for m in _matrix())
    combine = _step(job, "combine")
    assert "scripts/pipeline/artefacts.py combine" in combine["run"]
    assert "GITHUB_STEP_SUMMARY" in combine["run"]
    upload = _step(job, "upload-manifest")["with"]
    assert upload["name"] == "artefact-manifest"
    assert int(upload["retention-days"]) >= 30


def test_deploy_requires_manifest() -> None:
    deploy = _jobs()["deploy-dev"]
    assert {"build-images", "artefact-manifest"} <= _needs(deploy)
    assert "always()" not in deploy["if"]


def test_deploy_records_promotion_after_the_deployment() -> None:
    steps = _jobs()["deploy-dev"]["steps"]
    names = [s.get("id", s.get("name")) for s in steps]
    assert names.index("promote") > names.index("Deploy stack with acceptance and recovery (NFR-100)")
    promote = _step(_jobs()["deploy-dev"], "promote")
    assert "if" not in promote, "a promotion record must not be written after a failed deployment"
    assert "scripts/pipeline/artefacts.py promote" in promote["run"]
    assert "--environment dev" in promote["run"]
    upload = _step(_jobs()["deploy-dev"], "upload-promotion")["with"]
    assert upload["name"] == "promotion-dev"
