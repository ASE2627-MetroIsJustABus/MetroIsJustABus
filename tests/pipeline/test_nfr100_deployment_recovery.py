"""NFR-100 coordinator tests; fake engine is unit evidence, never Swarm proof."""

import importlib.util
import json
from pathlib import Path
from typing import Any  # Any: dynamically imported coordinator and heterogeneous Docker test specifications.
from unittest.mock import Mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("release_recovery", ROOT / "scripts/deploy/recover_release.py")
assert SPEC and SPEC.loader
recovery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(recovery)
pytestmark = [pytest.mark.req("NFR-100"), pytest.mark.req("NFR-073")]


def services(image: str = "sha256:old") -> dict[str, Any]:
    return {
        name: {"ID": name, "Spec": {"Name": name, "TaskTemplate": {"ContainerSpec": {"Image": image}}, "Labels": {}}}
        for name in ("metro_api", "metro_worker")
    }


@pytest.fixture
def subject(tmp_path: Path) -> tuple[Any, Mock, Mock, Mock]:
    engine = Mock()
    engine.identity.return_value = "daemon:metro"
    engine.plan.return_value = {name: "sha256:new" for name in services()}
    engine.snapshot.return_value = services("sha256:new")
    post, smoke = Mock(), Mock()
    coordinator = recovery.Coordinator(engine, tmp_path, post, smoke)
    return coordinator, engine, post, smoke


def accepted(coordinator: Any) -> bytes:
    value = {"identity": "daemon:metro", "revision": "old", "services": services()}
    coordinator.accepted.write_text(json.dumps(value), encoding="utf-8")
    return coordinator.accepted.read_bytes()


def test_accept_only_after_post_and_smoke(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, post, smoke = subject

    def check() -> None:
        assert not coordinator.accepted.exists()

    post.side_effect = check
    smoke.side_effect = lambda revision: check()
    report = coordinator.deploy("new", ["stack.yml"])
    assert report["deployment"] == "pass" and report["recovery"] == "not-needed"
    assert json.loads(coordinator.accepted.read_text())["revision"] == "new"
    engine.wait.assert_called_once()
    smoke.assert_called_once_with("new")


@pytest.mark.parametrize("phase", ["deploy", "wait", "post", "smoke"])
def test_failed_deployment_recovers_all_roles_and_retains_failure(
    subject: tuple[Any, Mock, Mock, Mock], phase: str
) -> None:
    coordinator, engine, post, smoke = subject
    old = accepted(coordinator)
    target = {"deploy": engine.deploy, "wait": engine.wait, "post": post, "smoke": smoke}[phase]
    target.side_effect = [RuntimeError("controlled candidate failure"), None]
    report = coordinator.deploy("new", ["stack.yml"])
    assert report["deployment"] == "fail" and report["recovery"] == "pass"
    assert report["error"] == "controlled candidate failure"
    assert coordinator.accepted.read_bytes() == old
    engine.restore.assert_called_once()
    assert engine.restore.call_args.args[0]["services"] == services()
    assert smoke.call_args.args == ("old",)


def test_first_failure_has_no_fictional_previous_release(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, _, _ = subject
    engine.wait.side_effect = RuntimeError("paused")
    report = coordinator.deploy("new", ["stack.yml"])
    assert report["deployment"] == "fail" and report["recovery"] == "no-accepted-release"
    assert not coordinator.accepted.exists()
    engine.restore.assert_not_called()


def test_recovery_failure_is_separate_and_does_not_replace_acceptance(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, _, _ = subject
    old = accepted(coordinator)
    engine.wait.side_effect = RuntimeError("not converged")
    engine.restore.side_effect = RuntimeError("artifact unavailable")
    report = coordinator.deploy("new", ["stack.yml"])
    assert report["deployment"] == "fail" and report["recovery"] == "fail"
    assert report["recoveryError"] == "artifact unavailable"
    assert coordinator.accepted.read_bytes() == old


def test_preparation_failure_never_promotes_or_changes_running_services(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, _, smoke = subject
    old = accepted(coordinator)
    prepare = Mock(side_effect=RuntimeError("migration failed"))
    report = coordinator.deploy("new", ["stack.yml"], prepare=prepare)
    assert report["deployment"] == "fail" and report["recovery"] == "unchanged-verified"
    engine.deploy.assert_not_called()
    engine.restore.assert_not_called()
    smoke.assert_called_once_with("old")
    assert coordinator.accepted.read_bytes() == old


def test_lock_refuses_concurrent_and_abandoned_attempts(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, _, _ = subject
    with recovery.release_lock(coordinator.state):
        with pytest.raises(RuntimeError, match="locked"):
            coordinator.deploy("new", ["stack.yml"])
    engine.deploy.assert_not_called()


def test_stale_record_cannot_replace_newer_acceptance(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, _, _ = subject
    accepted(coordinator)
    with pytest.raises(RuntimeError, match="revision"):
        coordinator.verify("stale")
    engine.restore.assert_not_called()


def test_accepted_state_from_other_daemon_is_refused(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, _, _ = subject
    accepted(coordinator)
    engine.identity.return_value = "different:metro"
    with pytest.raises(RuntimeError, match="identity"):
        coordinator.deploy("new", ["stack.yml"])
    engine.deploy.assert_not_called()


def test_build_failure_blocks_promotion_and_deployment_in_workflow() -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    assert "build-images" in jobs["deploy-dev"]["needs"]
    assert "artefact-manifest" in jobs["deploy-dev"]["needs"]
    build = jobs["build-images"]
    assert not build.get("continue-on-error", False)
    assert not any(step.get("continue-on-error", False) for step in build["steps"])
    deploy = jobs["deploy-dev"]["steps"]
    boundary = next(i for i, s in enumerate(deploy) if "recover_release.py deploy" in str(s.get("run", "")))
    promotion = next(i for i, s in enumerate(deploy) if s.get("id") == "promote")
    assert boundary < promotion
    assert "if" not in deploy[boundary]


def test_recovery_waits_for_automatic_rollback_and_checks_configuration(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, _, _ = subject
    accepted(coordinator)
    engine.wait.side_effect = [RuntimeError("update rollback_started"), None]
    result = coordinator.deploy("new", ["stack.yml"])
    assert result["recovery"] == "pass" and result["failedPhase"] == "convergence"
    assert engine.wait.call_args.kwargs == {"allow_rollback": True}
    engine.verify_snapshot.assert_called_once_with(services())


def test_removing_an_old_role_requires_explicit_plan(subject: tuple[Any, Mock, Mock, Mock]) -> None:
    coordinator, engine, _, _ = subject
    old = accepted(coordinator)
    engine.plan.return_value = {"metro_api": "sha256:new"}
    result = coordinator.deploy("new", ["stack.yml"])
    assert result["deployment"] == "fail" and "role removal" in result["error"]
    assert coordinator.accepted.read_bytes() == old
    engine.deploy.assert_not_called()


def test_no_infrastructure_is_selected_as_an_application() -> None:
    engine = recovery.Engine("metro", "example/metro")
    from unittest.mock import patch

    with patch.object(recovery, "command", return_value=json.dumps([{"Id": "sha256:fixture", "RepoDigests": []}])):
        with patch.dict("os.environ", {"TAG": "a" * 40}):
            images = engine.plan([ROOT / "deploy/stack/dev.yml"])
    assert {
        "metro_core-relay",
        "metro_ticketing-relay",
        "metro_ticketing-reconciler",
        "metro_notification-consumer",
        "metro_occupancy-consumer",
    } <= images.keys()
    assert not any(name.endswith(("-db", "_rabbitmq")) for name in images)


def test_digest_pin_keeps_sha_tag_for_existing_promotion_checks() -> None:
    engine = recovery.Engine("metro", "example/metro")
    digest = "sha256:" + "d" * 64

    def image_inspect(args: list[str], **kwargs: Any) -> str:
        ref = args[-1]
        return json.dumps([{"Id": "sha256:local", "RepoDigests": [ref.rsplit(":", 1)[0] + "@" + digest]}])

    from unittest.mock import patch

    with patch.object(recovery, "command", side_effect=image_inspect):
        with patch.dict("os.environ", {"TAG": "a" * 40}):
            images = engine.plan([ROOT / "deploy/stack/dev.yml"])
    assert all(value.endswith(":" + "a" * 40 + "@" + digest) for value in images.values())
    assert images["metro_core-relay"].split("@")[0] == "ghcr.io/example/metro/core-backend:" + "a" * 40


def test_failed_check_retains_its_output_without_suppressing_failure(tmp_path: Path) -> None:
    import sys

    output = tmp_path / "post-1.txt"
    with pytest.raises(RuntimeError, match="exit 7"):
        recovery.command([sys.executable, "-c", "print('FAILED readiness'); raise SystemExit(7)"], output=output)
    assert output.read_text(encoding="utf-8").strip() == "FAILED readiness"


def test_image_override_merges_with_stack_files_without_a_version_clash() -> None:
    # Docker 29 refuses `stack deploy -c dev.yml -c override` when the files declare different compose versions
    # ("version mismatched between two composefiles : 3.13 and 3.8"); a file without one counts as the latest.
    engine = recovery.Engine("metro", "example/metro")
    seen: dict[str, Any] = {}

    def stack_deploy(args: list[str], **kwargs: Any) -> str:
        seen["override"] = json.loads(Path(args[args.index("-c", args.index("-c") + 1) + 1]).read_text())
        return ""

    from unittest.mock import patch

    with patch.object(recovery, "command", side_effect=stack_deploy):
        engine.deploy([ROOT / "deploy/stack/dev.yml"], {"metro_web": "ghcr.io/example/metro/web:t"}, "attempt")
    stack_versions = {yaml.safe_load(path.read_text()).get("version") for path in (ROOT / "deploy/stack").glob("*.yml")}
    assert seen["override"]["services"]["web"]["image"] == "ghcr.io/example/metro/web:t"
    assert seen["override"].get("version") in stack_versions
