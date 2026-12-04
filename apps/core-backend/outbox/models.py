from django.db import models

from common.models import BaseModel


class OutboxEvent(BaseModel):
    """Domain events persisted atomically in the caller's transaction (conventions.md, Events)."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PUBLISHED = "PUBLISHED", "Published"

    event_id = models.UUIDField(unique=True)
    event_type = models.CharField(max_length=100)
    routing_key = models.CharField(max_length=200)
    body = models.JSONField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "outbox_event"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=["PENDING", "PUBLISHED"]),
                name="ck_outbox_event_status",
            ),
        ]
        indexes = [models.Index(fields=["status", "created_at"], name="ix_outbox_event_status_created")]

    def __str__(self) -> str:
        return f"OutboxEvent(event_id={self.event_id}, type={self.event_type}, status={self.status})"
