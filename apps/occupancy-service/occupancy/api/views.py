import uuid

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema
from metro_common.correlation import get_correlation_id
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.clock import default_clock
from common.pagination import LimitCursorPagination
from common.permissions import IsStaff
from common.schema import ErrorResponseSerializer
from occupancy import crowding, selectors, services
from occupancy.api.serializers import (
    ESTIMATION_NOTE,
    CapacityConfigurationRequestSerializer,
    PublicExpectedCrowdingResponseSerializer,
    StaffPeakUsageResponseSerializer,
    StaffStopHourlyUsageResponseSerializer,
    StaffStopUsageResponseSerializer,
    StaffTripUsageResponseSerializer,
    StopHourlyUsageQuerySerializer,
    TripCapacityResponseSerializer,
    TripOccupancyDetailQuerySerializer,
    TripOccupancyEstimateResponseSerializer,
    TripOccupancyQuerySerializer,
    UsagePeriodQuerySerializer,
    VehicleTypeCapacityResponseSerializer,
    VehicleTypeCodePathSerializer,
)
from occupancy.exceptions import TripOccupancyNotFound
from occupancy.models import OccupancyEstimate, VehicleTypeCapacity


class TripOccupancyPagination(LimitCursorPagination):
    ordering = ("-as_of", "trip_id", "service_date")


class VehicleTypePagination(LimitCursorPagination):
    ordering = ("vehicle_type_code", "id")


@extend_schema(
    summary="List trip capacity and boarding-derived occupancy estimates (FR-050, FR-056)",
    parameters=[TripOccupancyQuerySerializer],
    responses={
        200: TripOccupancyEstimateResponseSerializer(many=True),
        401: ErrorResponseSerializer,
        403: ErrorResponseSerializer,
    },
)
class StaffTripOccupancyListView(ListAPIView):  # type: ignore[type-arg]
    permission_classes = [IsStaff]
    serializer_class = TripOccupancyEstimateResponseSerializer
    pagination_class = TripOccupancyPagination

    def get_queryset(self) -> QuerySet[OccupancyEstimate]:
        query = TripOccupancyQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        return selectors.estimate_queryset(
            service_date=query.validated_data.get("serviceDate"),
            line_id=query.validated_data.get("lineId"),
        )

    def list(self, request: Request, *args: object, **kwargs: object) -> Response:
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            snapshots = selectors.serialize_estimates(list(page), clock=default_clock)
            serializer = self.get_serializer(snapshots, many=True)
            return self.get_paginated_response(serializer.data)
        snapshots = selectors.serialize_estimates(list(queryset), clock=default_clock)
        serializer = self.get_serializer(snapshots, many=True)
        return Response(serializer.data)


class StaffTripOccupancyDetailView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary="Get trip capacity and boarding-derived occupancy estimate (FR-050, FR-056)",
        parameters=[TripOccupancyDetailQuerySerializer],
        responses={
            200: TripOccupancyEstimateResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, trip_id: uuid.UUID) -> Response:
        query = TripOccupancyDetailQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        service_date = query.validated_data["serviceDate"]
        snapshot = selectors.get_trip_occupancy_snapshot(
            trip_id,
            service_date=service_date,
            clock=default_clock,
        )
        if snapshot is None:
            raise TripOccupancyNotFound()
        return Response(TripOccupancyEstimateResponseSerializer(snapshot).data)


@extend_schema(
    summary="List configured vehicle-type default capacities for staff (FR-054)",
    responses={
        200: VehicleTypeCapacityResponseSerializer(many=True),
        401: ErrorResponseSerializer,
        403: ErrorResponseSerializer,
    },
)
class StaffVehicleTypeCapacityListView(ListAPIView):  # type: ignore[type-arg]
    permission_classes = [IsStaff]
    serializer_class = VehicleTypeCapacityResponseSerializer
    pagination_class = VehicleTypePagination

    def get_queryset(self) -> QuerySet[VehicleTypeCapacity]:
        return selectors.list_vehicle_type_capacities()


class StaffVehicleTypeCapacityUpdateView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary="Configure default capacity (1..1000) for a vehicle type code (FR-054, FR-101)",
        request=CapacityConfigurationRequestSerializer,
        responses={
            200: VehicleTypeCapacityResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
        },
    )
    def put(self, request: Request, vehicle_type_code: str) -> Response:
        path_serializer = VehicleTypeCodePathSerializer(data={"vehicleTypeCode": vehicle_type_code})
        path_serializer.is_valid(raise_exception=True)
        serializer = CapacityConfigurationRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        veh_cap = services.set_vehicle_type_capacity(
            path_serializer.validated_data["vehicleTypeCode"],
            capacity=serializer.validated_data["capacity"],
            actor_id=request.user.id,
            correlation_id=get_correlation_id() or "",
            clock=default_clock,
        )
        return Response(VehicleTypeCapacityResponseSerializer(veh_cap).data)


class StaffTripCapacityOverrideView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary=(
            "Configure per-trip capacity override (1..1000) taking precedence over "
            "vehicle type default (FR-054, FR-101)"
        ),
        parameters=[TripOccupancyDetailQuerySerializer],
        request=CapacityConfigurationRequestSerializer,
        responses={
            200: TripCapacityResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def put(self, request: Request, trip_id: uuid.UUID) -> Response:
        query = TripOccupancyDetailQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        serializer = CapacityConfigurationRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        trip_cap = services.set_trip_capacity_override(
            trip_id,
            query.validated_data["serviceDate"],
            capacity=serializer.validated_data["capacity"],
            actor_id=request.user.id,
            correlation_id=get_correlation_id() or "",
            clock=default_clock,
        )
        return Response(TripCapacityResponseSerializer(trip_cap).data)


class StaffStopUsageAnalyticsView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary="View boardings per stop and period for staff (FR-052, FR-101)",
        parameters=[UsagePeriodQuerySerializer],
        responses={
            200: StaffStopUsageResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = UsagePeriodQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        items = selectors.stop_boarding_counts(
            start=data.get("from"),
            end=data.get("to"),
            stop_id=data.get("stopId"),
        )
        return Response(
            {
                "isEstimated": True,
                "alightingTracked": False,
                "estimationNote": ESTIMATION_NOTE,
                "items": items,
            }
        )


class StaffTripUsageAnalyticsView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary="View trips ranked by estimated occupancy with capacity and dataset reconciliation (FR-052, FR-101)",
        parameters=[UsagePeriodQuerySerializer],
        responses={
            200: StaffTripUsageResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = UsagePeriodQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        summary = selectors.busiest_trips_usage(
            start=data.get("from"),
            end=data.get("to"),
            line_id=data.get("lineId"),
            limit=int(data.get("limit", 50)),
            clock=default_clock,
        )
        return Response(
            {
                "isEstimated": True,
                "alightingTracked": False,
                "estimationNote": ESTIMATION_NOTE,
                **summary,
            }
        )


class StaffPeakUsageAnalyticsView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary="View peak local operating hours derived from historical boarding observations (FR-052, NFR-033)",
        parameters=[UsagePeriodQuerySerializer],
        responses={
            200: StaffPeakUsageResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = UsagePeriodQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        tz_name, items = selectors.peak_hours_usage(
            start=data.get("from"),
            end=data.get("to"),
            stop_id=data.get("stopId"),
        )
        return Response(
            {
                "isEstimated": True,
                "alightingTracked": False,
                "estimationNote": ESTIMATION_NOTE,
                "operatingTimezone": tz_name,
                "items": items,
            }
        )


class StaffStopHourlyUsageAnalyticsView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary="View entrance boardings aggregated by stop and local operating hour (FR-083, FR-101, NFR-033)",
        parameters=[StopHourlyUsageQuerySerializer],
        responses={
            200: StaffStopHourlyUsageResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        query = StopHourlyUsageQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        summary = selectors.stop_hourly_boarding_counts(
            start=data.get("from"),
            end=data.get("to"),
            stop_id=data.get("stopId"),
        )
        return Response(
            {
                "isEstimated": True,
                "alightingTracked": False,
                "estimationNote": ESTIMATION_NOTE,
                **summary,
            }
        )


class PublicTripExpectedCrowdingView(APIView):
    """Public coarse historical expected-crowding endpoint for upcoming trips (FR-053, A-11)."""

    permission_classes = [AllowAny]  # public on purpose: visitors and passengers share coarse crowding (A-11)
    authentication_classes: list[type[object]] = []

    @extend_schema(
        summary="Get public coarse historical expected crowding for a trip occurrence (FR-053, A-11)",
        parameters=[TripOccupancyDetailQuerySerializer],
        responses={
            200: PublicExpectedCrowdingResponseSerializer,
            400: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, trip_id: uuid.UUID) -> Response:
        query = TripOccupancyDetailQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        result = crowding.get_public_expected_crowding(
            trip_id,
            query.validated_data["serviceDate"],
            clock=default_clock,
        )
        return Response(PublicExpectedCrowdingResponseSerializer(result).data)
