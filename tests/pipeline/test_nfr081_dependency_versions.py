"""NFR-081: integration tests run against the database and broker versions that dev runs (MET-130 criterion 3).

The images in deploy/stack/dev.yml are the reference. Every PostgreSQL and RabbitMQ service container in the PR CI,
the local mirror (scripts/ci-check.sh) and the dev integration runner (scripts/ci/run-dev-integration.sh) must use the
same image, so a broker or database upgrade in dev cannot leave the integration tests on another version.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github/workflows/ci.yml"
DEV_STACK = ROOT / "deploy/stack/dev.yml"
CI_CHECK = ROOT / "scripts/ci-check.sh"
DEV_INTEGRATION = ROOT / "scripts/ci/run-dev-integration.sh"


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _dev_image(prefix: str) -> str:
    images = {
        svc["image"] for svc in _load(DEV_STACK)["services"].values() if str(svc.get("image", "")).startswith(prefix)
    }
    assert len(images) == 1, f"dev runs one {prefix} image, found {sorted(images)}"
    return images.pop()


def _ci_service_images(prefix: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for job_name, job in _load(CI)["jobs"].items():
        for svc_name, svc in (job.get("services") or {}).items():
            image = str(svc.get("image", ""))
            if image.startswith(prefix):
                found[f"{job_name}.{svc_name}"] = image
    return found


@pytest.mark.req("NFR-081")
@pytest.mark.parametrize("prefix", ["postgres:", "rabbitmq:"])
def test_ci_service_containers_use_the_dev_image(prefix: str) -> None:
    expected = _dev_image(prefix)
    found = _ci_service_images(prefix)
    assert found, f"no {prefix} service container in ci.yml"
    wrong = {where: image for where, image in found.items() if image != expected}
    assert not wrong, f"ci.yml must use the dev image {expected}: {wrong}"


@pytest.mark.req("NFR-081")
def test_local_mirror_starts_the_dev_broker_image() -> None:
    expected = _dev_image("rabbitmq:")
    runs = re.findall(r"docker run [^\n]*?\s(rabbitmq:\S+)", CI_CHECK.read_text(encoding="utf-8"))
    assert runs, "scripts/ci-check.sh no longer starts a RabbitMQ container"
    assert set(runs) == {expected}, f"scripts/ci-check.sh must start {expected}, starts {sorted(set(runs))}"


@pytest.mark.req("NFR-081")
@pytest.mark.parametrize("variable,prefix", [("POSTGRES_IMAGE", "postgres:"), ("RABBITMQ_IMAGE", "rabbitmq:")])
def test_dev_integration_runner_defaults_to_the_dev_image(variable: str, prefix: str) -> None:
    match = re.search(rf'^{variable}="\$\{{{variable}:-([^}}]+)\}}"', DEV_INTEGRATION.read_text(encoding="utf-8"), re.M)
    assert match, f"{variable} default not found in scripts/ci/run-dev-integration.sh"
    assert match.group(1) == _dev_image(prefix)


@pytest.mark.req("NFR-081")
def test_guard_flags_a_drifting_ci_image(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drifted = CI.read_text(encoding="utf-8").replace(_dev_image("rabbitmq:"), "rabbitmq:4", 1)
    path = tmp_path / "ci.yml"
    path.write_text(drifted, encoding="utf-8")
    monkeypatch.setitem(globals(), "CI", path)
    with pytest.raises(AssertionError, match="must use the dev image"):
        test_ci_service_containers_use_the_dev_image("rabbitmq:")
