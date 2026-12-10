from typing import Any

from django.db import models

from common.models import BaseModel

APPEND_ONLY = "AuditRecord rows are append-only and cannot be modified or deleted (NFR-057)."


class AuditRecordQuerySet(models.QuerySet["AuditRecord"]):
    def update(self, **kwargs: Any) -> int:
        raise ValueError(APPEND_ONLY)

    def delete(self) -> tuple[int, dict[str, int]]:
        raise ValueError(APPEND_ONLY)


class AuditRecordManager(models.Manager["AuditRecord"]):
    def get_queryset(self) -> AuditRecordQuerySet:
        return AuditRecordQuerySet(self.model, using=self._db)

    def bulk_update(self, objs: Any, fields: Any, batch_size: int | None = None) -> int:
        raise ValueError(APPEND_ONLY)


class AuditRecord(BaseModel):
    """Append-only record of one staff change (NFR-057). People appear as UUIDs only (FR-102, NFR-056)."""

    occurred_at = models.DateTimeField()
    actor_id = models.UUIDField()
    actor_role = models.CharField(max_length=32)
    action = models.CharField(max_length=64)
    entity_type = models.CharField(max_length=32)
    entity_id = models.UUIDField()
    changes = models.JSONField(default=dict)
    correlation_id = models.CharField(max_length=128, blank=True, default="")

    objects = AuditRecordManager()

    class Meta:
        db_table = "audit_records"
        indexes = [
            models.Index(fields=["entity_type", "entity_id", "occurred_at"], name="ix_audit_entity_time"),
            models.Index(fields=["actor_id", "occurred_at"], name="ix_audit_actor_time"),
            models.Index(fields=["occurred_at"], name="ix_audit_time"),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise ValueError(APPEND_ONLY)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise ValueError(APPEND_ONLY)
