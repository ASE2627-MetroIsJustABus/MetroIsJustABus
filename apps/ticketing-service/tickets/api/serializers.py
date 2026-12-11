from typing import Any  # Any: validated query data and model instances

from rest_framework import serializers


class TicketTypeSummarySerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField(required=False, allow_blank=True)


class ValidationHistoryItemSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    result = serializers.ChoiceField(choices=["ACCEPTED", "REJECTED"])
    reason = serializers.CharField(allow_null=True, required=False)
    decidedAt = serializers.DateTimeField(source="decided_at")
    stopId = serializers.UUIDField(source="stop_id", allow_null=True, required=False)
    validatorId = serializers.UUIDField(source="validator_id", allow_null=True, required=False)
    deviceTime = serializers.DateTimeField(source="device_time", allow_null=True, required=False)


class TicketStateChangeSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    fromStatus = serializers.CharField(source="from_status", allow_null=True, required=False)
    toStatus = serializers.CharField(source="to_status")
    reason = serializers.CharField()
    occurredAt = serializers.DateTimeField(source="created_at")


class TicketResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    ticketType = TicketTypeSummarySerializer(source="ticket_type")
    status = serializers.ChoiceField(choices=["ISSUED", "ACTIVE", "USED_UP", "EXPIRED", "CANCELLED"])
    terms = serializers.JSONField(source="terms_snapshot")
    priceCents = serializers.IntegerField(source="price_cents")
    currency = serializers.CharField()
    remainingJourneys = serializers.IntegerField(source="remaining_journeys", allow_null=True)
    activatedAt = serializers.DateTimeField(source="activated_at", allow_null=True)
    validUntil = serializers.DateTimeField(source="valid_until", allow_null=True)
    issuedAt = serializers.DateTimeField(source="issued_at")
    createdAt = serializers.DateTimeField(source="created_at")
    validationHistory = ValidationHistoryItemSerializer(source="validation_attempts", many=True)
    stateChanges = TicketStateChangeSerializer(source="state_changes", many=True, required=False)


# Entrance validation request payload without line or trip identifiers (FR-040, A-13).
class ValidationRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    ticketId = serializers.UUIDField()
    validatorId = serializers.UUIDField()
    usedAt = serializers.DateTimeField()


# Validation intake response containing the derived stop and recorded decision (FR-040).
class ValidationResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    attemptId = serializers.UUIDField(source="attempt_id")
    result = serializers.ChoiceField(choices=["ACCEPTED", "REJECTED"])
    reason = serializers.CharField(allow_null=True)
    ticketId = serializers.UUIDField(source="ticket_id")
    validatorId = serializers.UUIDField(source="validator_id")
    stopId = serializers.UUIDField(source="stop_id")
    usedAt = serializers.DateTimeField(source="used_at")
    decidedAt = serializers.DateTimeField(source="decided_at")


# Staff support lookup of one ticket (FR-084). UUIDs only: no passenger name, e-mail or payment data (FR-102, NFR-056).
class StaffTicketTypeRefSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class StaffJourneysSerializer(serializers.Serializer):  # type: ignore[type-arg]
    permitted = serializers.IntegerField(allow_null=True, help_text="terms.journeys; null means unlimited")
    used = serializers.IntegerField(help_text="Accepted validations")
    remaining = serializers.IntegerField(allow_null=True, help_text="As the validation evaluator computes it")


class StaffValidityWindowSerializer(serializers.Serializer):  # type: ignore[type-arg]
    firstUseAt = serializers.DateTimeField(allow_null=True)
    periodEndsAt = serializers.DateTimeField(allow_null=True, help_text="Earliest end of the validity period")
    absoluteExpiry = serializers.DateTimeField(allow_null=True, help_text="terms.expires_at")
    expiredNow = serializers.BooleanField(help_text="Whether a validation now would be rejected as EXPIRED")


class StaffValidationCountsSerializer(serializers.Serializer):  # type: ignore[type-arg]
    total = serializers.IntegerField()
    accepted = serializers.IntegerField()
    rejected = serializers.IntegerField()


class StaffStateChangeSerializer(serializers.Serializer):  # type: ignore[type-arg]
    fromStatus = serializers.CharField(source="from_status", allow_null=True)
    toStatus = serializers.CharField(source="to_status")
    reason = serializers.CharField()
    occurredAt = serializers.DateTimeField(source="created_at")


class StaffTicketLookupSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField(source="ticket.id")
    passengerId = serializers.UUIDField(source="ticket.passenger_id")
    purchaseId = serializers.UUIDField(source="ticket.purchase_id")
    ticketType = StaffTicketTypeRefSerializer(source="ticket.ticket_type")
    status = serializers.ChoiceField(
        source="ticket.status", choices=["ISSUED", "ACTIVE", "USED_UP", "EXPIRED", "CANCELLED"]
    )
    terms = serializers.JSONField(source="ticket.terms_snapshot")
    journeys = StaffJourneysSerializer()
    validity = StaffValidityWindowSerializer()
    validations = StaffValidationCountsSerializer()
    issuedAt = serializers.DateTimeField(source="ticket.issued_at")
    updatedAt = serializers.DateTimeField(source="ticket.updated_at")
    stateChanges = StaffStateChangeSerializer(source="ticket.state_changes.all", many=True)


class StaffValidationAttemptSerializer(serializers.Serializer):  # type: ignore[type-arg]
    attemptId = serializers.UUIDField(source="id")
    decidedAt = serializers.DateTimeField(source="decided_at")
    deviceTime = serializers.DateTimeField(source="device_time", allow_null=True)
    validatorId = serializers.UUIDField(source="validator_id", allow_null=True)
    stopId = serializers.UUIDField(source="stop_id", allow_null=True)
    result = serializers.ChoiceField(choices=["ACCEPTED", "REJECTED"])
    reason = serializers.CharField(allow_null=True)


# FR-104 (MET-81): staff query of past validations in [from, to). Both bounds are required; UTC in, ISO 8601 out.
class StaffValidationHistoryQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    to = serializers.DateTimeField(help_text="Exclusive upper bound of decidedAt (ISO 8601, UTC)")
    result = serializers.ChoiceField(choices=["ACCEPTED", "REJECTED"], required=False)
    validatorId = serializers.UUIDField(required=False)
    stopId = serializers.UUIDField(required=False)
    ticketTypeId = serializers.UUIDField(required=False)

    def get_fields(self) -> dict[str, serializers.Field]:  # type: ignore[type-arg]
        fields = super().get_fields()
        # "from" is a Python keyword, so it is added by name (as in the staff audit query).
        fields["from"] = serializers.DateTimeField(help_text="Inclusive lower bound of decidedAt (ISO 8601, UTC)")
        return fields

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["from"] >= attrs["to"]:
            raise serializers.ValidationError("Query parameter 'to' must be after 'from'.")
        return attrs


# One past validation attempt for staff (FR-104). Ticket and type identifiers only: no passenger data (NFR-056).
class StaffValidationHistoryItemSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    decidedAt = serializers.DateTimeField(source="decided_at")
    deviceTime = serializers.DateTimeField(source="device_time", allow_null=True)
    result = serializers.ChoiceField(choices=["ACCEPTED", "REJECTED"])
    reason = serializers.CharField(allow_null=True)
    validatorId = serializers.UUIDField(source="validator_id", allow_null=True)
    stopId = serializers.UUIDField(source="stop_id", allow_null=True)
    ticketId = serializers.UUIDField(source="ticket_id", allow_null=True)
    presentedTicketId = serializers.UUIDField(source="presented_ticket_id", allow_null=True)
    ticketTypeId = serializers.SerializerMethodField()
    ticketTypeCode = serializers.SerializerMethodField()

    def get_ticketTypeId(self, attempt: Any) -> str | None:  # noqa: N802 - DRF method name follows the field
        return str(attempt.ticket.ticket_type_id) if attempt.ticket_id else None

    def get_ticketTypeCode(self, attempt: Any) -> str | None:  # noqa: N802 - DRF method name follows the field
        return attempt.ticket.ticket_type.code if attempt.ticket_id else None
