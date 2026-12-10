"""NFR-094: build identity values are taken only when they have the expected format."""

import ast
import inspect

import pytest
from metro_common import build_info
from metro_common.build_info import build_identity

pytestmark = pytest.mark.req("NFR-094")

SHA = "0123456789abcdef0123456789abcdef01234567"
NO_BUILD = {"git_sha": "", "build_run_id": "", "build_time": "", "image_ref": ""}


def test_unknown_without_build_values() -> None:
    assert build_identity("svc", **NO_BUILD) == {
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
        "svc", git_sha=SHA, build_run_id="123", build_time="2026-12-10T08:15:30Z", image_ref=image
    )
    assert identity == {
        "service": "svc",
        "revision": SHA,
        "runId": "123",
        "builtAt": "2026-12-10T08:15:30Z",
        "image": image,
    }


@pytest.mark.parametrize(
    ("argument", "value"),
    [
        ("git_sha", "HEAD"),
        ("git_sha", SHA.upper()),
        ("git_sha", "a" * 41),
        ("build_run_id", "run-1"),
        ("build_time", "2026-12-10 08:15:30"),
        ("image_ref", "https://user:secret@host/app:1"),
        ("image_ref", "app:1\nX-Injected: yes"),
        ("image_ref", "a" * 300),
    ],
)
def test_rejects_malformed_values(argument: str, value: str) -> None:
    field = {"git_sha": "revision", "build_run_id": "runId", "build_time": "builtAt", "image_ref": "image"}[argument]
    assert build_identity("svc", **{**NO_BUILD, argument: value})[field] == "unknown"


def test_never_reads_the_environment() -> None:
    """Configuration comes only from each service's settings object (conventions.md, Code)."""
    tree = ast.parse(inspect.getsource(build_info))
    imported = {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom) for alias in node.names
    }
    modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "os" not in imported | modules
    assert not any(isinstance(node, ast.Name) and node.id in {"environ", "getenv"} for node in ast.walk(tree))
