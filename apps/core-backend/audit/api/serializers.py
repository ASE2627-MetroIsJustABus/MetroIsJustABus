from rest_framework import serializers


class AuditQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    entityType = serializers.CharField(required=False, max_length=32)
    entityId = serializers.UUIDField(required=False)
    actorId = serializers.UUIDField(required=False)
    to = serializers.DateTimeField(required=False, help_text="Exclusive upper bound of occurredAt")

    def get_fields(self) -> dict[str, serializers.Field]:  # type: ignore[type-arg]
        fields = super().get_fields()
        # "from" is a Python keyword, so it is added by name.
        fields["from"] = serializers.DateTimeField(required=False, help_text="Inclusive lower bound of occurredAt")
        return fields


class AuditRecordSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    occurredAt = serializers.DateTimeField(source="occurred_at")
    actorId = serializers.UUIDField(source="actor_id")
    actorRole = serializers.CharField(source="actor_role")
    action = serializers.CharField()
    entityType = serializers.CharField(source="entity_type")
    entityId = serializers.UUIDField(source="entity_id")
    changes = serializers.JSONField()
    correlationId = serializers.CharField(source="correlation_id")
