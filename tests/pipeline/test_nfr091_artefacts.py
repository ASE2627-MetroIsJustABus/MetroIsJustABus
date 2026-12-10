"""NFR-091: artefact records created by the pipeline (scripts/pipeline/artefacts.py)."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
DIGEST = "sha256:" + "b" * 64

pytestmark = pytest.mark.req("NFR-091")


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("artefacts", ROOT / "scripts/pipeline/artefacts.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["artefacts"] = module
    spec.loader.exec_module(module)
    return module


artefacts = _load()


def _record(tmp_path: Path, component: str, *, published: bool = True, digest: str = DIGEST) -> Path:
    out = tmp_path / f"artefact-{component}.json"
    artefacts.main(
        [
            "record",
            "--component",
            component,
            "--image",
            f"ghcr.io/org/repo/{component}",
            "--revision",
            SHA,
            "--dockerfile",
            f"apps/{component}/Dockerfile",
            "--digest",
            digest if published else "",
            "--published",
            "true" if published else "false",
            "--out",
            str(out),
        ]
    )
    return out


def _combine(tmp_path: Path, expect: str, summary: Path | None = None) -> int:
    args = [
        "combine",
        "--records",
        str(tmp_path),
        "--expect",
        expect,
        "--revision",
        SHA,
        "--head-revision",
        SHA,
        "--ref",
        "refs/heads/main",
        "--event",
        "push",
        "--run-id",
        "42",
        "--run-attempt",
        "1",
        "--run-url",
        "https://example.invalid/run/42",
        "--out",
        str(tmp_path / "out" / "artefacts.json"),
    ]
    if summary:
        args += ["--summary", str(summary)]
    result: int = artefacts.main(args)
    return result


def _manifest(tmp_path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((tmp_path / "out" / "artefacts.json").read_text(encoding="utf-8"))
    return data


def test_record_identifies_image_by_revision(tmp_path: Path) -> None:
    data = json.loads(_record(tmp_path, "web").read_text(encoding="utf-8"))
    assert data == {
        "component": "web",
        "image": "ghcr.io/org/repo/web",
        "tag": SHA,
        "reference": f"ghcr.io/org/repo/web:{SHA}",
        "digest": DIGEST,
        "published": True,
        "dockerfile": "apps/web/Dockerfile",
    }


def test_record_of_unpublished_build_has_no_digest(tmp_path: Path) -> None:
    data = json.loads(_record(tmp_path, "web", published=False).read_text(encoding="utf-8"))
    assert data["published"] is False
    assert data["digest"] is None


def test_manifest_marks_artefacts_created_not_promoted(tmp_path: Path) -> None:
    _record(tmp_path, "web")
    _record(tmp_path, "core-backend")
    summary = tmp_path / "summary.md"
    assert _combine(tmp_path, "web core-backend", summary) == 0
    data = _manifest(tmp_path)
    assert data["status"] == "created"
    assert data["requirement"] == "NFR-091"
    assert data["revision"] == SHA
    assert data["run"] == {"id": "42", "attempt": "1", "url": "https://example.invalid/run/42"}
    assert [i["component"] for i in data["images"]] == ["core-backend", "web"]
    text = summary.read_text(encoding="utf-8")
    assert "created" in text and DIGEST in text and SHA in text


def test_combine_rejects_missing_component(tmp_path: Path) -> None:
    _record(tmp_path, "web")
    assert _combine(tmp_path, "web core-backend") == 1
    assert not (tmp_path / "out" / "artefacts.json").exists()


def test_combine_rejects_unexpected_component(tmp_path: Path) -> None:
    _record(tmp_path, "web")
    _record(tmp_path, "extra")
    assert _combine(tmp_path, "web") == 1


@pytest.mark.parametrize("digest", ["", "sha256:short", "md5:" + "b" * 64])
def test_combine_rejects_published_image_without_valid_digest(tmp_path: Path, digest: str) -> None:
    _record(tmp_path, "web", digest=digest)
    assert _combine(tmp_path, "web") == 1


def test_combine_accepts_unpublished_pr_build(tmp_path: Path) -> None:
    _record(tmp_path, "web", published=False)
    assert _combine(tmp_path, "web") == 0
    assert _manifest(tmp_path)["images"][0]["digest"] is None


def test_promotion_is_a_separate_record(tmp_path: Path) -> None:
    _record(tmp_path, "web")
    assert _combine(tmp_path, "web") == 0
    out = tmp_path / "promotion-dev.json"
    summary = tmp_path / "promotion.md"
    result = artefacts.main(
        [
            "promote",
            "--manifest",
            str(tmp_path / "out" / "artefacts.json"),
            "--environment",
            "dev",
            "--run-id",
            "43",
            "--run-attempt",
            "1",
            "--run-url",
            "https://example.invalid/run/43",
            "--out",
            str(out),
            "--summary",
            str(summary),
        ]
    )
    assert result == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["status"] == "promoted"
    assert data["environment"] == "dev"
    assert data["revision"] == SHA
    assert data["createdBy"]["id"] == "42"
    assert data["promotedBy"]["id"] == "43"
    assert data["images"] == _manifest(tmp_path)["images"]
    assert "promoted" in summary.read_text(encoding="utf-8")
    # The manifest itself still says created: promotion does not rewrite it.
    assert _manifest(tmp_path)["status"] == "created"


def test_promotion_refuses_unpublished_manifest(tmp_path: Path) -> None:
    _record(tmp_path, "web", published=False)
    assert _combine(tmp_path, "web") == 0
    result = artefacts.main(
        [
            "promote",
            "--manifest",
            str(tmp_path / "out" / "artefacts.json"),
            "--environment",
            "dev",
            "--run-id",
            "43",
            "--run-attempt",
            "1",
            "--run-url",
            "u",
            "--out",
            str(tmp_path / "p.json"),
        ]
    )
    assert result == 1
    assert not (tmp_path / "p.json").exists()
