from django.db import models
from django.utils.translation import gettext_lazy as _

from common.models import BaseModel


class EntityType(models.TextChoices):
    LINE = "LINE", _("Line")
    STOP = "STOP", _("Stop")
    TRIP = "TRIP", _("Trip")


class Subscription(BaseModel):
    """Passenger subscription to a line, stop, or scheduled trip (FR-060, FR-061, FR-068)."""

    passenger_id = models.UUIDField(db_index=True)
    entity_type = models.CharField(max_length=16, choices=EntityType.choices)
    entity_id = models.CharField(max_length=128, db_index=True)
    active = models.BooleanField(default=True, db_index=True)
    cancelled_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        db_table = "subscriptions"
        constraints = (
            models.UniqueConstraint(
                fields=["passenger_id", "entity_type", "entity_id"],
                name="uq_subscriptions_passenger_entity",
            ),
        )

    def __str__(self) -> str:
        return f"Subscription({self.passenger_id}, {self.entity_type}:{self.entity_id}, active={self.active})"


class SubscriptionHistory(BaseModel):
    """One subscribed period of a subscription, kept after cancellation and re-activation (FR-103, A-09)."""

    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name="history")
    passenger_id = models.UUIDField(db_index=True)
    entity_type = models.CharField(max_length=16, choices=EntityType.choices)
    entity_id = models.CharField(max_length=128)
    valid_from = models.DateTimeField(db_index=True)
    valid_to = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        db_table = "subscription_history"
        ordering = ("-valid_from",)
        constraints = (
            models.UniqueConstraint(
                fields=["subscription"],
                condition=models.Q(valid_to__isnull=True),
                name="uq_subscription_history_open",
            ),
            models.CheckConstraint(
                condition=models.Q(valid_to__isnull=True) | models.Q(valid_to__gte=models.F("valid_from")),
                name="ck_subscription_history_period",
            ),
        )

    def __str__(self) -> str:
        return f"SubscriptionHistory({self.subscription_id}, valid_from={self.valid_from}, valid_to={self.valid_to})"
