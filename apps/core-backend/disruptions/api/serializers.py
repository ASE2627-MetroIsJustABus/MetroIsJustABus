from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from common.clock import Clock, default_clock, to_iso
from disruptions.models import Disruption, DisruptionChange, DisruptionScope
from disruptions.selectors import resolve_disruption_status


class DisruptionScopeRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    lineIds = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)
    stopIds = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)
    tripIds = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)


class DisruptionRegisterRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    type = serializers.ChoiceField(choices=Disruption.DisruptionType.choices)
    title = serializers.CharField(max_length=160)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    delayMinutes = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    effectiveFrom = serializers.DateTimeField(required=False, allow_null=True, default=None)
    effectiveTo = serializers.DateTimeField(required=False, allow_null=True, default=None)
    source = serializers.ChoiceField(
        choices=Disruption.Source.choices,
        required=False,
        default=Disruption.Source.STAFF,
    )
    scope = DisruptionScopeRequestSerializer(required=False, default=dict)


class DisruptionUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    type = serializers.ChoiceField(choices=Disruption.DisruptionType.choices, required=False)
    title = serializers.CharField(max_length=160, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    delayMinutes = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    effectiveFrom = serializers.DateTimeField(required=False)
    effectiveTo = serializers.DateTimeField(required=False, allow_null=True)
    source = serializers.ChoiceField(choices=Disruption.Source.choices, required=False)
    scope = DisruptionScopeRequestSerializer(required=False)


class DisruptionExtendRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    effectiveTo = serializers.DateTimeField()
    source = serializers.ChoiceField(choices=Disruption.Source.choices, required=False)


class DisruptionCloseRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    source = serializers.ChoiceField(choices=Disruption.Source.choices, required=False)


class DisruptionQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    type = serializers.ChoiceField(choices=Disruption.DisruptionType.choices, required=False)
    status = serializers.ChoiceField(choices=Disruption.Status.choices, required=False)
    lineId = serializers.UUIDField(required=False)
    stopId = serializers.UUIDField(required=False)
    tripId = serializers.UUIDField(required=False)
    at = serializers.DateTimeField(required=False)
    periodFrom = serializers.DateTimeField(required=False)
    periodTo = serializers.DateTimeField(required=False)
    match = serializers.ChoiceField(
        choices=["any", "all"],
        required=False,
        default="any",
        help_text="any (default, FR-091): affecting any given line/stop/trip; all (FR-014): affecting every one given.",
    )


class DisruptionAffectedLineSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class DisruptionAffectedStopSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class DisruptionScopeResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    lineIds = serializers.ListField(child=serializers.UUIDField())
    stopIds = serializers.ListField(child=serializers.UUIDField())
    tripIds = serializers.ListField(child=serializers.UUIDField())
    lines = DisruptionAffectedLineSerializer(many=True)
    stops = DisruptionAffectedStopSerializer(many=True)


class DisruptionResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    id = serializers.UUIDField()
    type = serializers.ChoiceField(choices=Disruption.DisruptionType.choices, source="disruption_type")
    status = serializers.ChoiceField(choices=Disruption.Status.choices)
    title = serializers.CharField()
    description = serializers.CharField()
    delayMinutes = serializers.IntegerField(allow_null=True, source="delay_minutes")
    effectiveFrom = serializers.SerializerMethodField()
    effectiveTo = serializers.SerializerMethodField()
    closedAt = serializers.SerializerMethodField()
    source = serializers.ChoiceField(choices=Disruption.Source.choices)
    version = serializers.IntegerField()
    authorId = serializers.UUIDField(source="author_id")
    scope = serializers.SerializerMethodField()
    createdAt = serializers.SerializerMethodField()
    updatedAt = serializers.SerializerMethodField()

    def to_representation(self, instance: Any) -> dict[str, Any]:  # Any: matches DRF Serializer signature
        data: dict[str, Any] = super().to_representation(instance)
        clock: Clock = self.context.get("clock") or default_clock
        data["status"] = resolve_disruption_status(instance, clock=clock)
        return data

    def get_effectiveFrom(self, obj: Disruption) -> str:
        return to_iso(obj.effective_from)

    def get_effectiveTo(self, obj: Disruption) -> str | None:
        return to_iso(obj.effective_to) if obj.effective_to is not None else None

    def get_closedAt(self, obj: Disruption) -> str | None:
        return to_iso(obj.closed_at) if obj.closed_at is not None else None

    def get_createdAt(self, obj: Disruption) -> str:
        return to_iso(obj.created_at)

    def get_updatedAt(self, obj: Disruption) -> str:
        return to_iso(obj.updated_at)

    @extend_schema_field(DisruptionScopeResponseSerializer)
    def get_scope(self, obj: Disruption) -> dict[str, Any]:  # Any: nested response shape for DRF serializer
        line_ids = []
        stop_ids = []
        trip_ids = []
        lines = []
        stops = []

        for scope_item in obj.scopes.all():
            if scope_item.target_type == DisruptionScope.TargetType.LINE and scope_item.line is not None:
                line = scope_item.line
                line_ids.append(str(line.id))
                lines.append({"id": str(line.id), "code": line.code, "name": line.name})
            elif scope_item.target_type == DisruptionScope.TargetType.STOP and scope_item.stop is not None:
                stop = scope_item.stop
                stop_ids.append(str(stop.id))
                stops.append({"id": str(stop.id), "code": stop.code, "name": stop.name})
            elif scope_item.target_type == DisruptionScope.TargetType.TRIP and scope_item.trip_id is not None:
                trip_ids.append(str(scope_item.trip_id))

        return {
            "lineIds": line_ids,
            "stopIds": stop_ids,
            "tripIds": trip_ids,
            "lines": lines,
            "stops": stops,
        }


class DisruptionChangeSnapshotScopeSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF untyped
    lineIds = serializers.ListField(child=serializers.UUIDField())
    stopIds = serializers.ListField(child=serializers.UUIDField())
    tripIds = serializers.ListField(child=serializers.UUIDField())


class DisruptionChangeSnapshotSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    type = serializers.ChoiceField(choices=Disruption.DisruptionType.choices)
    status = serializers.ChoiceField(choices=Disruption.Status.choices)
    title = serializers.CharField()
    description = serializers.CharField()
    delayMinutes = serializers.IntegerField(allow_null=True)
    effectiveFrom = serializers.CharField()
    effectiveTo = serializers.CharField(allow_null=True)
    closedAt = serializers.CharField(allow_null=True)
    source = serializers.ChoiceField(choices=Disruption.Source.choices)
    version = serializers.IntegerField()
    scope = DisruptionChangeSnapshotScopeSerializer()


class DisruptionChangeResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializer untyped
    id = serializers.UUIDField()
    disruptionId = serializers.UUIDField(source="disruption_id")
    action = serializers.ChoiceField(choices=DisruptionChange.Action.choices)
    actorId = serializers.UUIDField(source="actor_id")
    actorEmail = serializers.SerializerMethodField()
    actorFullName = serializers.SerializerMethodField()
    source = serializers.ChoiceField(choices=Disruption.Source.choices)
    correlationId = serializers.CharField(source="correlation_id")
    occurredAt = serializers.SerializerMethodField()
    snapshot = DisruptionChangeSnapshotSerializer()

    def _actor_tuple(self, obj: DisruptionChange) -> tuple[str, str] | None:
        actors = self.context.get("actors")
        if isinstance(actors, dict):
            return actors.get(obj.actor_id)
        return None

    def get_actorEmail(self, obj: DisruptionChange) -> str | None:
        actor = self._actor_tuple(obj)
        return actor[0] if actor is not None else None

    def get_actorFullName(self, obj: DisruptionChange) -> str | None:
        actor = self._actor_tuple(obj)
        return actor[1] if actor is not None and actor[1] else None

    def get_occurredAt(self, obj: DisruptionChange) -> str:
        return to_iso(obj.occurred_at)
