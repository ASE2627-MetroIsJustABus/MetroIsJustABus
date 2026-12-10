"""Unit tests for metro_common.testdata fixture seeding and snapshot helpers (NFR-085, NFR-086)."""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from metro_common.testdata import AT, VERSION, FixedClock, fixture_snapshot, seed_fixture

pytestmark = pytest.mark.unit

TARGET = "data01-0123456789ab"


class _FakeCommandError(Exception):
    pass


class _FakeIntegrityError(Exception):
    pass


class _FakeJSONEncoder(json.JSONEncoder):
    pass


@dataclass
class _FakeField:
    attname: str


class _FakeMeta:
    def get_field(self, name: str) -> _FakeField:
        return _FakeField(attname=name)


class _FakeQuerySet:
    def __init__(self, store: dict[str, Any], pk: str) -> None:
        self._store = store
        self._pk = pk

    def first(self) -> Any:
        return self._store.get(self._pk)


class _FakeManager:
    def __init__(self, store: dict[str, Any]) -> None:
        self._store = store

    def select_for_update(self) -> _FakeManager:
        return self

    def filter(self, *, pk: str) -> _FakeQuerySet:
        return _FakeQuerySet(self._store, pk)

    def get(self, *, pk: str) -> Any:
        return self._store[pk]


def _make_fake_model(store: dict[str, Any], *, fail_on_save: bool = False) -> type[Any]:
    class _FakeModel:
        _meta = _FakeMeta()
        objects = _FakeManager(store)

        def __init__(self, pk: str, **fields: Any) -> None:
            self.pk = pk
            for key, value in fields.items():
                setattr(self, key, value)

        def save(self) -> None:
            if fail_on_save:
                raise _FakeIntegrityError("duplicate")
            store[self.pk] = self

    return _FakeModel


def _install_fake_django(monkeypatch: pytest.MonkeyPatch, model_cls: type[Any]) -> None:
    """Install minimal fake django.* modules into sys.modules for unit testing."""
    django_mod = ModuleType("django")
    core_mod = ModuleType("django.core")
    serializers_mod = ModuleType("django.core.serializers")
    serializers_json_mod = ModuleType("django.core.serializers.json")
    management_mod = ModuleType("django.core.management")
    management_base_mod = ModuleType("django.core.management.base")
    db_mod = ModuleType("django.db")
    apps_mod = ModuleType("django.apps")
    contrib_mod = ModuleType("django.contrib")
    auth_mod = ModuleType("django.contrib.auth")
    hashers_mod = ModuleType("django.contrib.auth.hashers")

    def deserialize(_fmt: str, raw: str) -> Any:
        for item in json.loads(raw):
            instance = model_cls(item["pk"], **item["fields"])
            yield SimpleNamespace(object=instance, save=instance.save)

    serializers_mod.deserialize = deserialize  # type: ignore[attr-defined]
    serializers_json_mod.DjangoJSONEncoder = _FakeJSONEncoder  # type: ignore[attr-defined]
    management_base_mod.CommandError = _FakeCommandError  # type: ignore[attr-defined]
    db_mod.IntegrityError = _FakeIntegrityError  # type: ignore[attr-defined]
    db_mod.transaction = SimpleNamespace(atomic=nullcontext)  # type: ignore[attr-defined]
    apps_mod.apps = SimpleNamespace(get_model=lambda _name: model_cls)  # type: ignore[attr-defined]
    hashers_mod.make_password = lambda pw: f"hashed:{pw}"  # type: ignore[attr-defined]
    hashers_mod.check_password = lambda pw, stored: stored == f"hashed:{pw}"  # type: ignore[attr-defined]

    modules = {
        "django": django_mod,
        "django.core": core_mod,
        "django.core.serializers": serializers_mod,
        "django.core.serializers.json": serializers_json_mod,
        "django.core.management": management_mod,
        "django.core.management.base": management_base_mod,
        "django.db": db_mod,
        "django.apps": apps_mod,
        "django.contrib": contrib_mod,
        "django.contrib.auth": auth_mod,
        "django.contrib.auth.hashers": hashers_mod,
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)


@pytest.mark.req("NFR-085")
def test_fixed_clock_returns_configured_instant() -> None:
    custom = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert FixedClock().now() == AT
    assert FixedClock(instant=custom).now() == custom


@pytest.mark.req("NFR-086")
def test_seed_fixture_creates_records_reuses_existing_and_snapshots_without_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store: dict[str, Any] = {}
    model_cls = _make_fake_model(store)
    _install_fake_django(monkeypatch, model_cls)

    fixture_path = tmp_path / "fixture.json"
    records = [
        {"model": "accounts.User", "pk": "u-1", "fields": {"code": "PASS1", "password_hash": "$runtime_password"}}
    ]
    fixture_path.write_text(json.dumps(records), encoding="utf-8")

    created = seed_fixture(fixture_path, target=TARGET, configured=TARGET, password="secret")
    assert created == {"version": VERSION, "created": 1, "existing": 0}
    assert store["u-1"].password_hash == "hashed:secret"

    reused = seed_fixture(fixture_path, target=TARGET, configured=TARGET, password="secret")
    assert reused == {"version": VERSION, "created": 0, "existing": 1}

    snapshot = fixture_snapshot(fixture_path)
    assert snapshot == [{"model": "accounts.User", "pk": "u-1", "fields": {"code": "PASS1"}}]


@pytest.mark.req("NFR-086")
def test_seed_fixture_rejects_bad_target_missing_password_and_modified_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store: dict[str, Any] = {}
    model_cls = _make_fake_model(store)
    _install_fake_django(monkeypatch, model_cls)

    fixture_path = tmp_path / "fixture.json"
    fixture_path.write_text(
        json.dumps(
            [{"model": "accounts.User", "pk": "u-1", "fields": {"code": "PASS1", "password_hash": "$runtime_password"}}]
        ),
        encoding="utf-8",
    )

    with pytest.raises(_FakeCommandError, match="disposable DATA-01 target"):
        seed_fixture(fixture_path, target="production", configured="production", password="secret")

    with pytest.raises(_FakeCommandError, match="runtime test credential"):
        seed_fixture(fixture_path, target=TARGET, configured=TARGET, password=None)

    seed_fixture(fixture_path, target=TARGET, configured=TARGET, password="secret")

    with pytest.raises(_FakeCommandError, match="Fixture credential modified"):
        seed_fixture(fixture_path, target=TARGET, configured=TARGET, password="wrong")

    store["u-1"].code = "TAMPERED"
    with pytest.raises(_FakeCommandError, match="Fixture record modified"):
        seed_fixture(fixture_path, target=TARGET, configured=TARGET, password="secret")


@pytest.mark.req("NFR-086")
def test_seed_fixture_translates_integrity_error_to_command_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store: dict[str, Any] = {}
    model_cls = _make_fake_model(store, fail_on_save=True)
    _install_fake_django(monkeypatch, model_cls)

    fixture_path = tmp_path / "fixture.json"
    fixture_path.write_text(
        json.dumps([{"model": "network.Line", "pk": "l-1", "fields": {"code": "L1"}}]),
        encoding="utf-8",
    )

    with pytest.raises(_FakeCommandError, match="conflicts with existing data"):
        seed_fixture(fixture_path, target=TARGET, configured=TARGET)
