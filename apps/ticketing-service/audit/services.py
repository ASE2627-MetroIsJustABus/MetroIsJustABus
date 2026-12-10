"""Staff audit trail (NFR-057): one helper wraps every staff write in the same transaction as its audit record."""

import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction
from django.forms.models import model_to_dict
from django.utils import timezone
from metro_common.correlation import get_correlation_id
from rest_framework.request import Request

from audit.models import AuditRecord

# Field names never copied into a record: credentials and contact data (FR-102, NFR-056).
_DROPPED_KEY_PARTS = ("password", "token", "secret", "email", "phone")

Snapshot = Callable[[uuid.UUID], dict[str, Any] | None]


@dataclass
class AuditScope:
    """Set `entity_id` inside the block when the change creates the entity."""

    entity_id: uuid.UUID | None


def model_snapshot(model: type[models.Model]) -> Snapshot:
    """Editable model fields of one row, JSON-safe, without credentials or contact data."""

    def take(entity_id: uuid.UUID) -> dict[str, Any] | None:
        row = model.objects.filter(pk=entity_id).first()
        if row is None:  # unknown id: the service raises its own 404 and nothing is recorded
            return None
        fields = model_to_dict(row)
        safe = {k: v for k, v in fields.items() if not any(part in k.lower() for part in _DROPPED_KEY_PARTS)}
        return json.loads(json.dumps(safe, cls=DjangoJSONEncoder))

    return take


def diff(before: dict[str, Any] | None, after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Changed fields only; every field on a create (before is None)."""
    if before is None:
        return {key: {"before": None, "after": value} for key, value in after.items()}
    return {
        key: {"before": before.get(key), "after": after.get(key)}
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    }


def _insert_record(**fields: Any) -> AuditRecord:
    return AuditRecord.objects.create(**fields)


@contextmanager
def audited(
    request: Request,
    *,
    action: str,
    entity_type: str,
    snapshot: Snapshot,
    entity_id: uuid.UUID | None = None,
) -> Iterator[AuditScope]:
    """Run a staff change and write its audit record in one transaction: both commit or neither does."""
    with transaction.atomic():
        scope = AuditScope(entity_id)
        before = snapshot(entity_id) if entity_id is not None else None
        yield scope
        if scope.entity_id is None:
            raise RuntimeError(f"{action}: the audited block did not set the entity id")
        after = snapshot(scope.entity_id)
        if after is None:
            raise RuntimeError(f"{action}: entity {scope.entity_id} not found after the change")
        _insert_record(
            occurred_at=timezone.now(),
            actor_id=request.user.id,
            actor_role=str(getattr(request.user, "role", "")),
            action=action,
            entity_type=entity_type,
            entity_id=scope.entity_id,
            changes=diff(before, after),
            correlation_id=get_correlation_id() or "",
        )
