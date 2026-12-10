import uuid
from datetime import datetime
from typing import Any, Literal

from django.db.models import Q, QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import audited, model_snapshot
from common.clock import default_clock
from common.pagination import LimitCursorPagination
from common.permissions import IsStaff
from common.schema import ErrorResponseSerializer
from disruptions.selectors import disruption_impacts_by_target
from network import selectors, services
from network.api.serializers import (
    LineOrderedStopsResponseSerializer,
    LineResponseSerializer,
    NetworkListQuerySerializer,
    NetworkPeriodQuerySerializer,
    StaffLineCreateRequestSerializer,
    StaffLinePatternUpdateRequestSerializer,
    StaffLineResponseSerializer,
    StaffLineUpdateRequestSerializer,
    StaffStopCreateRequestSerializer,
    StaffStopResponseSerializer,
    StaffStopUpdateRequestSerializer,
    StopLinesResponseSerializer,
    StopResponseSerializer,
)
from network.models import Line, PatternStop, Stop


def line_patterns_snapshot(line_id: uuid.UUID) -> dict[str, Any]:
    """Audit snapshot of a line's patterns: ordered stop ids per direction label (NFR-057)."""
    snapshot: dict[str, list[str]] = {}
    rows = (
        PatternStop.objects.filter(pattern__line_id=line_id)
        .order_by("pattern__direction_label", "position")
        .values_list("pattern__direction_label", "stop_id")
    )
    for direction, stop_id in rows:
        snapshot.setdefault(direction, []).append(str(stop_id))
    return snapshot


def _parse_period_query(request: Request) -> tuple[datetime | None, datetime | None, datetime | None]:
    query = NetworkPeriodQuerySerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    params = query.validated_data
    return params.get("at"), params.get("periodFrom"), params.get("periodTo")


def _search(queryset: QuerySet[Any], request: Request) -> QuerySet[Any]:
    """FR-008: name contains or code starts with `q`, case-insensitive; one filter on the same query, no extra round trip."""
    query = NetworkListQuerySerializer(data=request.query_params)
    query.is_valid(raise_exception=True)
    text = query.validated_data.get("q")
    if not text:
        return queryset
    return queryset.filter(Q(name__icontains=text) | Q(code__istartswith=text))


def _list_with_disruptions(
    view: ListAPIView,  # type: ignore[type-arg]
    request: Request,
    *,
    target: Literal["line", "stop"],
) -> Response:
    at, period_from, period_to = _parse_period_query(request)
    queryset = _search(view.filter_queryset(view.get_queryset()), request)
    page = view.paginate_queryset(queryset)
    items = list(page) if page is not None else list(queryset)
    ids = [item.id for item in items]
    if target == "line":
        by_line, _ = disruption_impacts_by_target(
            line_ids=ids,
            at=at,
            period_from=period_from,
            period_to=period_to,
            clock=default_clock,
        )
        context: dict[str, Any] = {"disruptions_by_line": by_line}
    else:
        _, by_stop = disruption_impacts_by_target(
            stop_ids=ids,
            at=at,
            period_from=period_from,
            period_to=period_to,
            clock=default_clock,
        )
        context = {"disruptions_by_stop": by_stop}
    serializer = view.get_serializer(items, many=True, context=context)
    if page is not None:
        return view.get_paginated_response(serializer.data)
    return Response(serializer.data)


@extend_schema(
    summary="List all active lines, optionally searched (FR-001, FR-008, FR-010)",
    parameters=[NetworkListQuerySerializer],
)
class LineListView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    permission_classes = [AllowAny]  # public on purpose: any visitor can list lines (FR-001, FR-024)
    authentication_classes = []
    serializer_class = LineResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[Line]:
        return selectors.active_lines()

    def list(self, request: Request, *args: object, **kwargs: object) -> Response:
        return _list_with_disruptions(self, request, target="line")


class LineOrderedStopsView(APIView):
    """Public ordered stop sequence per direction for an active line (FR-002, FR-010)."""

    permission_classes = [AllowAny]  # public on purpose: visitors inspect line stops (FR-002, FR-024)
    authentication_classes = []

    @extend_schema(
        summary="Show ordered stops and affecting disruptions of a line (FR-002, FR-010)",
        parameters=[NetworkPeriodQuerySerializer],
        responses={
            200: LineOrderedStopsResponseSerializer,
            400: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, line_id: uuid.UUID) -> Response:
        at, period_from, period_to = _parse_period_query(request)
        line = selectors.find_active_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        return Response(
            selectors.line_ordered_stops_body(
                line,
                at=at,
                period_from=period_from,
                period_to=period_to,
                clock=default_clock,
            )
        )


@extend_schema(
    summary="List all active stops, optionally searched (FR-001, FR-008, FR-010)",
    parameters=[NetworkListQuerySerializer],
)
class StopListView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    permission_classes = [AllowAny]  # public on purpose: any visitor can list stops (FR-001, FR-024)
    authentication_classes = []
    serializer_class = StopResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[Stop]:
        return selectors.active_stops()

    def list(self, request: Request, *args: object, **kwargs: object) -> Response:
        return _list_with_disruptions(self, request, target="stop")


class StopLinesView(APIView):
    """Public list of active lines serving an active stop (FR-003, FR-010)."""

    permission_classes = [AllowAny]  # public on purpose: visitors consult lines serving a stop (FR-003, FR-024)
    authentication_classes: list[Any] = []

    @extend_schema(
        summary="Show active lines and affecting disruptions for a stop (FR-003, FR-010)",
        parameters=[NetworkPeriodQuerySerializer],
        responses={
            200: StopLinesResponseSerializer,
            400: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, stop_id: uuid.UUID) -> Response:
        """Return deduplicated active lines and disruptions affecting the selected stop."""
        at, period_from, period_to = _parse_period_query(request)
        stop = selectors.find_active_stop(stop_id)
        if stop is None:
            raise NotFound("Stop not found.")
        return Response(
            selectors.stop_serving_lines_body(
                stop,
                at=at,
                period_from=period_from,
                period_to=period_to,
                clock=default_clock,
            )
        )


class StaffStopListCreateView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    """Staff stop listing (active + inactive) and creation (FR-070, FR-101)."""

    permission_classes = [IsStaff]
    serializer_class = StaffStopResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[Stop]:
        return selectors.all_stops()

    @extend_schema(summary="List all stops including inactive for staff (FR-070)")
    def get(self, request: Request, *args: object, **kwargs: object) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        summary="Create a stop (FR-070)",
        request=StaffStopCreateRequestSerializer,
        responses={
            201: StaffStopResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = StaffStopCreateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(request, action="stop.created", entity_type="stop", snapshot=model_snapshot(Stop)) as audit:
            stop = services.create_stop(code=data["code"], name=data["name"])
            audit.entity_id = stop.id
        return Response(StaffStopResponseSerializer(stop).data, status=201)


class StaffStopDetailView(APIView):
    """Retrieve or edit a stop for operational staff (FR-070, FR-101)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Get stop details for staff (FR-070)",
        responses={
            200: StaffStopResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, stop_id: uuid.UUID) -> Response:
        stop = selectors.find_stop(stop_id)
        if stop is None:
            raise NotFound("Stop not found.")
        return Response(StaffStopResponseSerializer(stop).data)

    @extend_schema(
        summary="Edit stop details (FR-070)",
        request=StaffStopUpdateRequestSerializer,
        responses={
            200: StaffStopResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
        },
    )
    def patch(self, request: Request, stop_id: uuid.UUID) -> Response:
        stop = selectors.find_stop(stop_id)
        if stop is None:
            raise NotFound("Stop not found.")
        serializer = StaffStopUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(
            request, action="stop.updated", entity_type="stop", snapshot=model_snapshot(Stop), entity_id=stop.id
        ):
            updated = services.update_stop(stop, code=data.get("code"), name=data.get("name"))
        return Response(StaffStopResponseSerializer(updated).data)


class StaffStopDeactivateView(APIView):
    """Soft-deactivate a stop while preserving historical references (FR-070, FR-101, FR-103)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Deactivate a stop (FR-070)",
        request=None,
        responses={
            200: StaffStopResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, stop_id: uuid.UUID) -> Response:
        stop = selectors.find_stop(stop_id)
        if stop is None:
            raise NotFound("Stop not found.")
        with audited(
            request, action="stop.deactivated", entity_type="stop", snapshot=model_snapshot(Stop), entity_id=stop.id
        ):
            deactivated = services.deactivate_stop(stop)
        return Response(StaffStopResponseSerializer(deactivated).data)


class StaffLineListCreateView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    """Staff line listing (active + inactive) and creation (FR-071, FR-101)."""

    permission_classes = [IsStaff]
    serializer_class = StaffLineResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[Line]:
        return selectors.all_lines()

    @extend_schema(summary="List all lines including inactive for staff (FR-071)")
    def get(self, request: Request, *args: object, **kwargs: object) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        summary="Create a line (FR-071)",
        request=StaffLineCreateRequestSerializer,
        responses={
            201: StaffLineResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = StaffLineCreateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(request, action="line.created", entity_type="line", snapshot=model_snapshot(Line)) as audit:
            line = services.create_line(code=data["code"], name=data["name"])
            audit.entity_id = line.id
        return Response(StaffLineResponseSerializer(line).data, status=201)


class StaffLineDetailView(APIView):
    """Retrieve or edit a line for operational staff (FR-071, FR-101)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Get line details for staff (FR-071)",
        responses={
            200: StaffLineResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, line_id: uuid.UUID) -> Response:
        line = selectors.find_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        return Response(StaffLineResponseSerializer(line).data)

    @extend_schema(
        summary="Edit line details (FR-071)",
        request=StaffLineUpdateRequestSerializer,
        responses={
            200: StaffLineResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
        },
    )
    def patch(self, request: Request, line_id: uuid.UUID) -> Response:
        line = selectors.find_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        serializer = StaffLineUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(
            request, action="line.updated", entity_type="line", snapshot=model_snapshot(Line), entity_id=line.id
        ):
            updated = services.update_line(line, code=data.get("code"), name=data.get("name"))
        return Response(StaffLineResponseSerializer(updated).data)


class StaffLineDeactivateView(APIView):
    """Soft-deactivate a line while preserving historical patterns (FR-071, FR-101, FR-103)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Deactivate a line (FR-071)",
        request=None,
        responses={
            200: StaffLineResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, line_id: uuid.UUID) -> Response:
        line = selectors.find_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        with audited(
            request, action="line.deactivated", entity_type="line", snapshot=model_snapshot(Line), entity_id=line.id
        ):
            deactivated = services.deactivate_line(line)
        return Response(StaffLineResponseSerializer(deactivated).data)


class StaffLinePatternsView(APIView):
    """View or configure ordered stop sequences for a line (FR-071, FR-101)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Get published ordered stop patterns for a line (FR-071)",
        responses={
            200: LineOrderedStopsResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, line_id: uuid.UUID) -> Response:
        line = selectors.find_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        return Response(selectors.line_ordered_stops_body(line))

    @extend_schema(
        summary="Set ordered stop sequence for a line direction (FR-071)",
        request=StaffLinePatternUpdateRequestSerializer,
        responses={
            200: LineOrderedStopsResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def put(self, request: Request, line_id: uuid.UUID) -> Response:
        line = selectors.find_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        serializer = StaffLinePatternUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(
            request, action="line.pattern_set", entity_type="line", snapshot=line_patterns_snapshot, entity_id=line.id
        ):
            services.set_line_pattern_stops(
                line,
                direction_label=data["directionLabel"],
                stop_ids=data["stopIds"],
            )
        return Response(selectors.line_ordered_stops_body(line))
