from rest_framework import serializers

from occupancy.models import MAX_VEHICLE_CAPACITY, VEHICLE_TYPE_CODE_REGEX

ESTIMATION_NOTE = "Estimated from entrance boardings under A-03; alighting is not tracked."
ATTRIBUTION_CONFIDENCE_CHOICES = [
    "NONE",
    "SINGLE_CANDIDATE",
    "HISTORICAL_DEMAND_SPLIT",
    "COLD_START_EQUAL_SHARE_SPLIT",
]


class TripOccupancyQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    serviceDate = serializers.DateField(required=False)
    lineId = serializers.UUIDField(required=False)


class TripOccupancyEstimateResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    tripId = serializers.UUIDField(source="trip_id")
    lineId = serializers.UUIDField(source="line_id", allow_null=True)
    lineCode = serializers.CharField(source="line_code", allow_blank=True)
    serviceDate = serializers.DateField(source="service_date", allow_null=True)
    publicIdentifier = serializers.CharField(source="public_identifier", allow_blank=True)
    vehicleTypeCode = serializers.CharField(source="vehicle_type_code", allow_null=True)
    operationalStatus = serializers.CharField(source="operational_status", allow_null=True)
    capacity = serializers.IntegerField(allow_null=True)
    capacitySource = serializers.CharField(source="capacity_source", allow_null=True)
    estimatedBoardings = serializers.FloatField(source="estimated_boardings", allow_null=True)
    estimatedAvailableCapacity = serializers.IntegerField(
        source="estimated_available_capacity",
        allow_null=True,
    )
    completeness = serializers.ChoiceField(choices=["COMPLETE", "UNKNOWN_CAPACITY", "NO_BOARDING_DATA", "STALE"])
    isEstimated = serializers.BooleanField(source="is_estimated")
    alightingTracked = serializers.BooleanField(source="alighting_tracked")
    estimationNote = serializers.SerializerMethodField()
    allocationModes = serializers.ListField(source="allocation_modes", child=serializers.CharField())
    directAttributionCount = serializers.IntegerField(source="direct_attribution_count")
    splitAttributionCount = serializers.IntegerField(source="split_attribution_count")
    attributionConfidence = serializers.ChoiceField(
        source="attribution_confidence",
        choices=ATTRIBUTION_CONFIDENCE_CHOICES,
    )
    asOf = serializers.DateTimeField(source="as_of")
    ruleVersion = serializers.CharField(source="rule_version")
    version = serializers.IntegerField()

    def get_estimationNote(self, obj: object) -> str:
        return ESTIMATION_NOTE


class VehicleTypeCodePathSerializer(serializers.Serializer):  # type: ignore[type-arg]
    vehicleTypeCode = serializers.RegexField(
        regex=VEHICLE_TYPE_CODE_REGEX,
        min_length=1,
        max_length=64,
        trim_whitespace=True,
    )


class CapacityConfigurationRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    capacity = serializers.IntegerField(min_value=1, max_value=MAX_VEHICLE_CAPACITY)


class VehicleTypeCapacityResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    vehicleTypeCode = serializers.CharField(source="vehicle_type_code")
    capacity = serializers.IntegerField()
    version = serializers.IntegerField()
    updatedAt = serializers.DateTimeField(source="updated_at")


class TripCapacityResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    tripId = serializers.UUIDField(source="trip_id")
    capacity = serializers.IntegerField()
    source = serializers.ChoiceField(choices=["TRIP_OVERRIDE", "VEHICLE_TYPE"])
    vehicleTypeCode = serializers.CharField(source="vehicle_type_code", allow_null=True)
    version = serializers.IntegerField()
    updatedAt = serializers.DateTimeField(source="updated_at")
