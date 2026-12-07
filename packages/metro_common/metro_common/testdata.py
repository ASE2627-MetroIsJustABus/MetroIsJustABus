"""DATA-01 cross-cutting test plumbing; native Django fixtures, no shared domain model.

Django imports are optional/local: only Django service commands call these adapters.
No credentials, model definitions, environment reads or reset/delete operations live here.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any  # Any: Django deserialized objects/field metadata and fixture JSON
from uuid import UUID, uuid5

VERSION = "data01-v1"
AT = datetime.fromisoformat("2026-03-16T08:00:00+00:00")
NAMESPACE = UUID("0c067e1a-0d5e-462c-befd-73c00c174a01")


def id_for(key: str) -> UUID:
    return uuid5(NAMESPACE, VERSION + ":" + key)


@dataclass(frozen=True)
class FixedClock:
    instant: datetime = AT

    def now(self) -> datetime:
        return self.instant


def require_target(target: str, configured: str) -> None:
    if not re.fullmatch(r"data01-[a-f0-9]{12}", target) or target != configured:
        raise ValueError("An exact configured disposable DATA-01 target is required")


def seed_fixture(path: Path, *, target: str, configured: str, password: str | None = None) -> dict[str, Any]:
    from django.core import serializers
    from django.core.management.base import CommandError
    from django.db import IntegrityError, transaction

    try:
        require_target(target, configured)
    except ValueError as exc:
        raise CommandError(str(exc)) from exc
    records = json.loads(path.read_text(encoding="utf-8"))
    try:
        with transaction.atomic():
            pending = []
            existing = 0
            for record in records:
                # Resolve only the credential placeholder; never serialize/log its result.
                if record["fields"].get("password_hash") == "$runtime_password":
                    from django.apps import apps
                    from django.contrib.auth.hashers import check_password, make_password

                    if not password:
                        raise CommandError("DATA01_PASSWORD_FILE must supply a runtime test credential")
                    model = apps.get_model(record["model"])
                    current = model.objects.select_for_update().filter(pk=record["pk"]).first()
                    if current:
                        if not check_password(password, current.password_hash):
                            raise CommandError(
                                "Fixture credential modified; replacement requires guarded environment reset"
                            )
                        record["fields"]["password_hash"] = current.password_hash
                    else:
                        record["fields"]["password_hash"] = make_password(password)
                obj = next(serializers.deserialize("json", json.dumps([record])))
                wanted = obj.object
                current = type(wanted).objects.select_for_update().filter(pk=wanted.pk).first()
                if current is not None:
                    for name in record["fields"]:
                        attribute = wanted._meta.get_field(name).attname
                        if getattr(current, attribute) != getattr(wanted, attribute):
                            raise CommandError(f"Fixture record modified: {record['model']}.{name}; no changes applied")
                    existing += 1
                else:
                    pending.append(obj)
            for obj in pending:
                obj.save()  # Django's native deserialized/raw fixture save preserves explicit timestamps.
    except IntegrityError as exc:
        raise CommandError("Fixture conflicts with existing data; no changes applied") from exc
    return {"version": VERSION, "created": len(pending), "existing": existing}


def fixture_snapshot(path: Path) -> list[dict[str, Any]]:
    """Inspect specified fields only, excluding credential material, through owning models."""
    from django.apps import apps
    from django.core.serializers.json import DjangoJSONEncoder

    result = []
    for record in json.loads(path.read_text(encoding="utf-8")):
        model = apps.get_model(record["model"])
        obj = model.objects.get(pk=record["pk"])
        fields = {
            name: getattr(obj, model._meta.get_field(name).attname)
            for name in record["fields"]
            if name != "password_hash"
        }
        result.append({"model": record["model"], "pk": str(obj.pk), "fields": fields})
    return json.loads(json.dumps(result, cls=DjangoJSONEncoder))
