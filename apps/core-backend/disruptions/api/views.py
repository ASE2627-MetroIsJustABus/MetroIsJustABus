from uuid import UUID

from drf_spectacular.utils import extend_schema
from metro_common.correlation import get_correlation_id
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.clock import default_clock
from common.pagination import LimitCursorPagination
from common.permissions import IsStaff
from common.retention import RETENTION_NOTICE_HEADER, retention_notice
from common.schema import ErrorResponseSerializer
from disruptions.api.serializers import (
    DisruptionChangeResponseSerializer,
    DisruptionCloseRequestSerializer,
    DisruptionExtendRequestSerializer,
    DisruptionQuerySerializer,
    DisruptionRegisterRequestSerializer,
    DisruptionResponseSerializer,
    DisruptionUpdateRequestSerializer,
)
from disruptions.models import Disruption
from disruptions.selectors import (
    actor_identity_by_id,
    find_disruption,
    list_disruption_changes,
    list_disruptions,
)
from disruptions.services import (
    UNSET,
    close_disruption,
    extend_disruption,
    register_disruption,
    update_disruption,
)


class NewestFirstCursorPagination(LimitCursorPagination):
    """Order disruption listings newest first (conventions.md, API)."""

    ordering = ("-created_at", "-id")


class DisruptionHistoryCursorPagination(LimitCursorPagination):
    """Order append-only disruption change history chronologically (FR-095)."""

    ordering = ("occurred_at", "id")


def _disruption_response(disruption: Disruption, *, status_code: int = status.HTTP_200_OK) -> Response:
    data = DisruptionResponseSerializer(disruption, context={"clock": default_clock}).data
    return Response(data, status=status_code)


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
        match_all=filters.get("match") == "all",
        clock=default_clock,
    )
    paginator = NewestFirstCursorPagination()
    page = paginator.paginate_queryset(queryset, request, view=view)
    serializer_context = {"clock": default_clock}
    if page is None:
        return Response(DisruptionResponseSerializer(queryset, many=True, context=serializer_context).data)
    data = DisruptionResponseSerializer(page, many=True, context=serializer_context).data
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
        response = _paginated_disruption_list(self, request, include_closed=True)
        # FR-104 / A-09: a period that starts before the 12-month retention window is answered with what is retained,
        # plus a notice header (nothing expires automatically yet).
        query = DisruptionQuerySerializer(data=request.query_params)
        query.is_valid()
        start = query.validated_data.get("periodFrom") or query.validated_data.get("at")
        if notice := retention_notice(start, default_clock.now()):
            response[RETENTION_NOTICE_HEADER] = notice
        return response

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
            clock=default_clock,
        )
        return _disruption_response(disruption, status_code=status.HTTP_201_CREATED)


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
        return _disruption_response(disruption)

    @extend_schema(
        summary="Update disruption details, period, or scope (FR-092)",
        request=DisruptionUpdateRequestSerializer,
        responses={
            200: DisruptionResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def patch(self, request: Request, disruption_id: UUID) -> Response:
        serializer = DisruptionUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        scope = payload["scope"] if "scope" in payload else None

        disruption = update_disruption(
            disruption_id=disruption_id,
            actor_id=request.user.id,
            disruption_type=payload["type"] if "type" in payload else UNSET,
            title=payload["title"] if "title" in payload else UNSET,
            description=payload["description"] if "description" in payload else UNSET,
            delay_minutes=payload["delayMinutes"] if "delayMinutes" in payload else UNSET,
            effective_from=payload["effectiveFrom"] if "effectiveFrom" in payload else UNSET,
            effective_to=payload["effectiveTo"] if "effectiveTo" in payload else UNSET,
            line_ids=scope["lineIds"] if scope is not None else UNSET,
            stop_ids=scope["stopIds"] if scope is not None else UNSET,
            trip_ids=scope["tripIds"] if scope is not None else UNSET,
            source=payload.get("source"),
            correlation_id=get_correlation_id() or "",
            clock=default_clock,
        )
        return _disruption_response(disruption)


class StaffDisruptionExtendView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary="Extend disruption effective period (FR-092)",
        request=DisruptionExtendRequestSerializer,
        responses={
            200: DisruptionResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, disruption_id: UUID) -> Response:
        serializer = DisruptionExtendRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        disruption = extend_disruption(
            disruption_id=disruption_id,
            actor_id=request.user.id,
            effective_to=serializer.validated_data["effectiveTo"],
            source=serializer.validated_data.get("source"),
            correlation_id=get_correlation_id() or "",
            clock=default_clock,
        )
        return _disruption_response(disruption)


class StaffDisruptionCloseView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        summary="Close a disruption (FR-092)",
        request=DisruptionCloseRequestSerializer,
        responses={
            200: DisruptionResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, disruption_id: UUID) -> Response:
        source: str | None = None
        if request.data:
            serializer = DisruptionCloseRequestSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            source = serializer.validated_data.get("source")
        disruption = close_disruption(
            disruption_id=disruption_id,
            actor_id=request.user.id,
            source=source,
            correlation_id=get_correlation_id() or "",
            clock=default_clock,
        )
        return _disruption_response(disruption)


class StaffDisruptionHistoryView(APIView):
    permission_classes = [IsStaff]
    pagination_class = DisruptionHistoryCursorPagination

    @extend_schema(
        summary="List disruption change history and authorship (FR-095)",
        responses={
            200: DisruptionChangeResponseSerializer(many=True),
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, disruption_id: UUID) -> Response:
        queryset = list_disruption_changes(disruption_id)
        paginator = DisruptionHistoryCursorPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        items = page if page is not None else list(queryset)
        actors = actor_identity_by_id([item.actor_id for item in items])
        data = DisruptionChangeResponseSerializer(items, many=True, context={"actors": actors}).data
        if page is not None:
            return paginator.get_paginated_response(data)
        return Response(data)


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
        return _disruption_response(disruption)
