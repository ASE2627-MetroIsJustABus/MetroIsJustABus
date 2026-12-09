"""NFR-097: guardrails keeping scripts/infra/dind_exercise.py aligned with ci.yml and dev.yml."""

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("dind_exercise", ROOT / "scripts/infra/dind_exercise.py")
assert SPEC is not None and SPEC.loader is not None
dind_exercise = importlib.util.module_from_spec(SPEC)
sys.modules["dind_exercise"] = dind_exercise
SPEC.loader.exec_module(dind_exercise)

pytestmark = pytest.mark.req("NFR-097")


def test_images_match_ci_build_matrix() -> None:
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    matrix = ci["jobs"]["build-images"]["strategy"]["matrix"]["include"]
    expected = {entry["name"]: (entry["dockerfile"], entry.get("target")) for entry in matrix}
    # ci.yml builds all 8 component images (NFR-096), whereas dind_exercise builds the 6 images in deploy/stack/dev.yml.
    assert set(dind_exercise.IMAGES) <= set(expected)
    for name, spec in dind_exercise.IMAGES.items():
        assert expected[name] == spec


def test_stack_app_images_are_all_built() -> None:
    dev_yml = (ROOT / "deploy/stack/dev.yml").read_text(encoding="utf-8")
    stack_images = set(re.findall(r"image:\s*ghcr\.io/\$\{REPO\}/([a-z0-9-]+):\$\{TAG\}", dev_yml))
    assert stack_images == set(dind_exercise.IMAGES)


def test_http_web_and_db_services_cover_stack() -> None:
    expected_django = ("core-backend", "ticketing-service", "notification-service", "occupancy-service", "payment-sim")
    assert set(dind_exercise.HTTP_SERVICES) == set(expected_django)
    assert set(dind_exercise.DJANGO_DB_SERVICES) == set(expected_django)
    assert dind_exercise.WEB_SERVICE == "web"


def test_dev_host_setup_matches_stack_service_and_secret_counts() -> None:
    stack = yaml.safe_load((ROOT / "deploy/stack/dev.yml").read_text(encoding="utf-8"))
    service_count = len(stack["services"])
    secret_count = len(stack["secrets"])
    doc = (ROOT / "docs/deploy/dev-host-setup.md").read_text(encoding="utf-8")

    assert service_count == 16
    assert secret_count == 14
    assert f"{service_count}-service / {secret_count}-secret stack" in doc
    assert f"replicas ({service_count} services)" in doc
    assert "15-service" not in doc
    assert "15 services" not in doc


def test_head_exercise_evidence_covers_stack() -> None:
    stack = yaml.safe_load((ROOT / "deploy/stack/dev.yml").read_text(encoding="utf-8"))
    evidence = json.loads((ROOT / "docs/deploy/dev-host-setup/exercise-head.json").read_text(encoding="utf-8"))

    assert evidence["result"] == "converged"
    assert evidence["converged"] is True
    assert evidence["working_tree"] == []
    assert set(evidence["replicas"]) == {f"metro_{name}" for name in stack["services"]}
    assert all(value == "1/1" for value in evidence["replicas"].values())
    assert set(evidence["health_ready"]) == {*dind_exercise.HTTP_SERVICES, dind_exercise.WEB_SERVICE}
    assert all(code == "200" for code in evidence["health_ready"].values())
    assert set(evidence["unapplied_migrations"]) == set(dind_exercise.DJANGO_DB_SERVICES)
    assert all(count == 0 for count in evidence["unapplied_migrations"].values())
    assert set(evidence["idempotency"]["secret_names"]) == set(stack["secrets"])
    assert evidence["idempotency"]["swarm_node_unchanged"] is True
    assert evidence["idempotency"]["second_run_reports_no_change"] is True
    assert all(evidence["idempotency"]["secrets_unchanged"].values())


def test_build_image_command_includes_target_only_when_set() -> None:
    web_cmd = dind_exercise.build_image_command("web", "apps/web/Dockerfile", "runner", "example/metro", "abc123")
    assert "--target runner" in web_cmd
    assert "-f /repo/apps/web/Dockerfile" in web_cmd
    assert "-t ghcr.io/example/metro/web:abc123" in web_cmd

    core_cmd = dind_exercise.build_image_command(
        "core-backend", "apps/core-backend/Dockerfile", None, "example/metro", "abc123"
    )
    assert "--target" not in core_cmd
    assert "-f /repo/apps/core-backend/Dockerfile" in core_cmd


def test_ci_step_lookup_and_missing_step() -> None:
    for prefix in (
        "Check dev environment before deploy",
        "Deploy stack",
        "Run ticketing-service migrations",
        "Check dev environment after deploy",
    ):
        assert dind_exercise.ci_step(prefix)

    with pytest.raises(LookupError):
        dind_exercise.ci_step("Does not exist")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("metro_web 1/1", True),
        ("metro_core-backend 1/1 (max 1 per node)", True),
        ("metro_occupancy-service 0/1", False),
        ("metro_web 0/0", False),
    ],
)
def test_replicas_met(line: str, expected: bool) -> None:
    assert dind_exercise.replicas_met(line) is expected
