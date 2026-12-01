from uuid import UUID

from drf_spectacular.utils import extend_schema
from metro_common.correlation import get_correlation_id
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.pagination import LimitCursorPagination
from common.permissions import IsStaff
from common.schema import ErrorResponseSerializer
from disruptions.api.serializers import (
    DisruptionQuerySerializer,
    DisruptionRegisterRequestSerializer,
    DisruptionResponseSerializer,
)
from disruptions.selectors import find_disruption, list_disruptions
from disruptions.services import register_disruption


class NewestFirstCursorPagination(LimitCursorPagination):
    """Order disruption listings newest first (conventions.md, API)."""

    ordering = ("-created_at", "-id")


def _paginated_disruption_list(view: APIView, request: Request, *, include_closed: bool) -> Response:
    query = DisruptionQuerySerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    filters = query.validated_data

    queryset = list_disruptions(
        include_closed=include_closed,
        disruption_type=filters.get("type"),
        status=filters.get("status"),
        line_id=filters.get("lineId"),
        stop_id=filters.get("stopId"),
        trip_id=filters.get("tripId"),
        at=filters.get("at"),
        period_from=filters.get("periodFrom"),
        period_to=filters.get("periodTo"),
    )
    paginator = NewestFirstCursorPagination()
    page = paginator.paginate_queryset(queryset, request, view=view)
    if page is None:
        return Response(DisruptionResponseSerializer(queryset, many=True).data)
    data = DisruptionResponseSerializer(page, many=True).data
    return paginator.get_paginated_response(data)


class StaffDisruptionListCreateView(APIView):
    permission_classes = [IsStaff]
    pagination_class = NewestFirstCursorPagination

    @extend_schema(
        parameters=[DisruptionQuerySerializer],
        responses={
            200: DisruptionResponseSerializer(many=True),
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        return _paginated_disruption_list(self, request, include_closed=True)

    @extend_schema(
        request=DisruptionRegisterRequestSerializer,
        responses={
            201: DisruptionResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = DisruptionRegisterRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        scope = payload.get("scope") or {}

        disruption = register_disruption(
            author_id=request.user.id,
            disruption_type=payload["type"],
            title=payload["title"],
            description=payload["description"],
            delay_minutes=payload["delayMinutes"],
            effective_from=payload["effectiveFrom"],
            effective_to=payload["effectiveTo"],
            line_ids=scope.get("lineIds", ()),
            stop_ids=scope.get("stopIds", ()),
            trip_ids=scope.get("tripIds", ()),
            source=payload["source"],
            correlation_id=get_correlation_id() or "",
        )
        return Response(DisruptionResponseSerializer(disruption).data, status=status.HTTP_201_CREATED)


class StaffDisruptionDetailView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        responses={
            200: DisruptionResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, disruption_id: UUID) -> Response:
        disruption = find_disruption(disruption_id)
        return Response(DisruptionResponseSerializer(disruption).data)


class PassengerDisruptionListView(APIView):
    permission_classes = [AllowAny]
    pagination_class = NewestFirstCursorPagination

    @extend_schema(
        parameters=[DisruptionQuerySerializer],
        responses={
            200: DisruptionResponseSerializer(many=True),
            400: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request) -> Response:
        return _paginated_disruption_list(self, request, include_closed=False)


class PassengerDisruptionDetailView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses={200: DisruptionResponseSerializer, 404: ErrorResponseSerializer})
    def get(self, request: Request, disruption_id: UUID) -> Response:
        disruption = find_disruption(disruption_id)
        return Response(DisruptionResponseSerializer(disruption).data)
