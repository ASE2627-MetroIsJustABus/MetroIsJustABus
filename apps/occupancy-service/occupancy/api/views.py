import uuid

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.clock import default_clock
from common.pagination import LimitCursorPagination
from common.permissions import IsStaff
from common.schema import ErrorResponseSerializer
from occupancy import selectors
from occupancy.api.serializers import (
    TripOccupancyDetailQuerySerializer,
    TripOccupancyEstimateResponseSerializer,
    TripOccupancyQuerySerializer,
)
from occupancy.exceptions import TripOccupancyNotFound
from occupancy.models import OccupancyEstimate


class TripOccupancyPagination(LimitCursorPagination):
    ordering = ("-as_of", "trip_id", "service_date")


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
