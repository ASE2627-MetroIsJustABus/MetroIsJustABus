"""NFR-094: the running build identifies itself (.ai/sdd/specs/version-traceability)."""

import pytest
from django.conf import settings as django_settings
from django.test import Client
from prometheus_client.parser import text_string_to_metric_families

from config.env import Env, env

pytestmark = [pytest.mark.req("NFR-094")]

SERVICE = "payment-sim"
BUILD = {
    "GIT_SHA": "0123456789abcdef0123456789abcdef01234567",
    "BUILD_RUN_ID": "20261210123",
    "BUILD_TIME": "2026-12-10T08:15:30Z",
    "IMAGE_REF": "ghcr.io/ase2627-metroisjustabus/metroisjustabus/payment-sim:0123456789abcdef0123456789abcdef01234567",
}


def set_build(monkeypatch: pytest.MonkeyPatch, values: dict[str, str]) -> None:
    """The views read the build values from settings (conventions.md: no os.environ reads elsewhere)."""
    monkeypatch.setattr(django_settings, "BUILD_IDENTITY", {name.lower(): value for name, value in values.items()})


@pytest.fixture
def no_build(monkeypatch: pytest.MonkeyPatch) -> None:
    set_build(monkeypatch, dict.fromkeys(BUILD, ""))


@pytest.fixture
def ci_build(monkeypatch: pytest.MonkeyPatch) -> None:
    set_build(monkeypatch, BUILD)


def test_django_settings_take_the_build_values_from_env() -> None:
    assert django_settings.BUILD_IDENTITY == {name.lower(): getattr(env, name.lower()) for name in BUILD}


def test_settings_read_the_build_values_baked_into_the_image(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in BUILD.items():
        monkeypatch.setenv(name, value)
    loaded = Env(_env_file=None)  # type: ignore[call-arg]  # remaining values come from the test environment
    assert {name: getattr(loaded, name.lower()) for name in BUILD} == BUILD


def test_version_is_public_and_unknown_outside_ci(no_build: None) -> None:
    response = Client().get("/health/version")
    assert response.status_code == 200
    assert response.json() == {
        "service": SERVICE,
        "revision": "unknown",
        "runId": "unknown",
        "builtAt": "unknown",
        "image": "unknown",
    }


def test_version_reports_the_build_values(ci_build: None) -> None:
    assert Client().get("/health/version").json() == {
        "service": SERVICE,
        "revision": BUILD["GIT_SHA"],
        "runId": BUILD["BUILD_RUN_ID"],
        "builtAt": BUILD["BUILD_TIME"],
        "image": BUILD["IMAGE_REF"],
    }


def test_version_never_echoes_malformed_or_secret_like_values(monkeypatch: pytest.MonkeyPatch) -> None:
    leaked = {
        "GIT_SHA": "password=hunter2",
        "BUILD_RUN_ID": "ghp_0123456789abcdefABCDEF",
        "BUILD_TIME": "yesterday; token=abc",
        "IMAGE_REF": "https://user:s3cret@registry.example/app:1",
    }
    set_build(monkeypatch, leaked)
    response = Client().get("/health/version")
    body = response.json()
    assert {body[field] for field in ("revision", "runId", "builtAt", "image")} == {"unknown"}
    text = response.content.decode()
    assert not any(secret in text for secret in ("hunter2", "ghp_", "token", "s3cret", "user:"))


def test_existing_health_endpoints_are_unchanged(no_build: None) -> None:
    assert Client().get("/health/live").json() == {"status": "ok"}


@pytest.mark.django_db
def test_metrics_expose_a_constant_build_info_gauge(ci_build: None) -> None:
    text = Client().get("/metrics").content.decode()
    samples = [
        sample
        for family in text_string_to_metric_families(text)
        for sample in family.samples
        if sample.name == "build_info"
    ]
    assert len(samples) == 1 and samples[0].value == 1
    assert samples[0].labels == {
        "service": SERVICE,
        "revision": BUILD["GIT_SHA"],
        "run_id": BUILD["BUILD_RUN_ID"],
        "built_at": BUILD["BUILD_TIME"],
        "image": BUILD["IMAGE_REF"],
    }
