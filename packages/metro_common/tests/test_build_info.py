"""NFR-094: build identity values are taken only when they have the expected format."""

import pytest
from metro_common.build_info import build_identity

pytestmark = pytest.mark.req("NFR-094")

SHA = "0123456789abcdef0123456789abcdef01234567"


def test_unknown_without_build_values() -> None:
    assert build_identity("svc", {}) == {
        "service": "svc",
        "revision": "unknown",
        "runId": "unknown",
        "builtAt": "unknown",
        "image": "unknown",
    }


@pytest.mark.parametrize(
    "image",
    [
        f"ghcr.io/ase2627-metroisjustabus/metroisjustabus/core-backend:{SHA}",
        "met83/core:abc123-met83-0f1e2d3c",
        "localhost:5000/metro/web@sha256:" + "a" * 64,
    ],
)
def test_accepts_build_values(image: str) -> None:
    identity = build_identity(
        "svc", {"GIT_SHA": SHA, "BUILD_RUN_ID": "123", "BUILD_TIME": "2026-12-10T08:15:30Z", "IMAGE_REF": image}
    )
    assert identity == {
        "service": "svc",
        "revision": SHA,
        "runId": "123",
        "builtAt": "2026-12-10T08:15:30Z",
        "image": image,
    }


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("GIT_SHA", "HEAD"),
        ("GIT_SHA", SHA.upper()),
        ("GIT_SHA", "a" * 41),
        ("BUILD_RUN_ID", "run-1"),
        ("BUILD_TIME", "2026-12-10 08:15:30"),
        ("IMAGE_REF", "https://user:secret@host/app:1"),
        ("IMAGE_REF", "app:1\nX-Injected: yes"),
        ("IMAGE_REF", "a" * 300),
    ],
)
def test_rejects_malformed_values(variable: str, value: str) -> None:
    field = {"GIT_SHA": "revision", "BUILD_RUN_ID": "runId", "BUILD_TIME": "builtAt", "IMAGE_REF": "image"}[variable]
    assert build_identity("svc", {variable: value})[field] == "unknown"
