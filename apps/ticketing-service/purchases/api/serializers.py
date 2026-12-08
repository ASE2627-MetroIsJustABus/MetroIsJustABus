from rest_framework import serializers

# DRF serializers are not generic at runtime, hence the type-arg ignores below.


class PurchaseCreateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    ticketTypeId = serializers.UUIDField()
    expectedPriceCents = serializers.IntegerField(min_value=0)
    # Opaque simulated token (N-11). The allowed format is not specified anywhere yet; this regex is a placeholder.
    paymentMethodToken = serializers.RegexField(regex=r"^[A-Za-z0-9_]{1,64}$")


class PurchaseResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=["PENDING", "COMPLETED", "FAILED"])
    ticketTypeId = serializers.UUIDField()
    priceCents = serializers.IntegerField()
    currency = serializers.CharField()
    createdAt = serializers.DateTimeField()
    ticketId = serializers.UUIDField(required=False)
    completedAt = serializers.DateTimeField(required=False)
    failureCode = serializers.CharField(required=False)


def _validate_sales_year_bounds(value: object, field_name: str) -> None:
    """Reject timestamps outside 1900..9998 so period formatting and timezone conversions cannot overflow."""
    from datetime import datetime

    if isinstance(value, datetime) and (value.year < 1900 or value.year > 9998):
        raise serializers.ValidationError({field_name: "Timestamp year must be between 1900 and 9998."})


class StaffSalesUsageQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    from_ = serializers.DateTimeField(required=False)
    to = serializers.DateTimeField(required=False)
    ticketTypeId = serializers.UUIDField(required=False)
    ticketTypeStatus = serializers.ChoiceField(choices=["ACTIVE", "RETIRED"], required=False)

    def get_fields(self) -> dict[str, serializers.Field]:  # type: ignore[type-arg]
        fields = super().get_fields()
        fields["from"] = fields.pop("from_")
        return fields

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        from datetime import datetime

        start = attrs.get("from")
        end = attrs.get("to")
        _validate_sales_year_bounds(start, "from")
        _validate_sales_year_bounds(end, "to")
        if isinstance(start, datetime) and isinstance(end, datetime) and end < start:
            raise serializers.ValidationError("Query parameter 'to' must be on or after 'from'.")
        return attrs


class SalesPeriodDescriptorSerializer(serializers.Serializer):  # type: ignore[type-arg]
    basis = serializers.ChoiceField(choices=["ALL_TIME", "PERIOD"])
    from_ = serializers.DateTimeField(allow_null=True)
    to = serializers.DateTimeField(allow_null=True)

    def get_fields(self) -> dict[str, serializers.Field]:  # type: ignore[type-arg]
        fields = super().get_fields()
        fields["from"] = fields.pop("from_")
        return fields


class CurrencyRevenueSummarySerializer(serializers.Serializer):  # type: ignore[type-arg]
    currency = serializers.CharField()
    ticketsSold = serializers.IntegerField(min_value=0)
    grossRevenueCents = serializers.IntegerField(min_value=0)


class SalesTotalsSerializer(serializers.Serializer):  # type: ignore[type-arg]
    totalTicketsSold = serializers.IntegerField(min_value=0)
    revenueByCurrency = CurrencyRevenueSummarySerializer(many=True)


class TicketTypeSalesItemSerializer(serializers.Serializer):  # type: ignore[type-arg]
    ticketTypeId = serializers.UUIDField()
    ticketTypeCode = serializers.CharField()
    ticketTypeName = serializers.CharField()
    ticketTypeStatus = serializers.ChoiceField(choices=["ACTIVE", "RETIRED"])
    currentPriceCents = serializers.IntegerField(min_value=0, allow_null=True)
    currency = serializers.CharField()
    ticketsSold = serializers.IntegerField(min_value=0)
    grossRevenueCents = serializers.IntegerField(min_value=0)


class StaffSalesUsageResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    grouping = serializers.ListField(child=serializers.CharField())
    period = SalesPeriodDescriptorSerializer()
    totals = SalesTotalsSerializer()
    items = TicketTypeSalesItemSerializer(many=True)
