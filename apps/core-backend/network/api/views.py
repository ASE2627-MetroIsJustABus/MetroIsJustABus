import uuid

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.pagination import LimitCursorPagination
from common.permissions import IsStaff
from common.schema import ErrorResponseSerializer
from network import selectors, services
from network.api.serializers import (
    LineOrderedStopsResponseSerializer,
    LineResponseSerializer,
    StaffLineCreateRequestSerializer,
    StaffLinePatternUpdateRequestSerializer,
    StaffLineResponseSerializer,
    StaffLineUpdateRequestSerializer,
    StaffStopCreateRequestSerializer,
    StaffStopResponseSerializer,
    StaffStopUpdateRequestSerializer,
    StopResponseSerializer,
)
from network.models import Line, Stop


@extend_schema(summary="List all active lines (FR-001)")
class LineListView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    permission_classes = [AllowAny]  # public on purpose: any visitor can list lines (FR-001, FR-024)
    authentication_classes = []
    serializer_class = LineResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[Line]:
        return selectors.active_lines()


class LineOrderedStopsView(APIView):
    """Public ordered stop sequence per direction for an active line (FR-002)."""

    permission_classes = [AllowAny]  # public on purpose: visitors inspect line stops (FR-002, FR-024)
    authentication_classes = []

    @extend_schema(
        summary="Show ordered stops of a line (FR-002)",
        responses={
            200: LineOrderedStopsResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, line_id: uuid.UUID) -> Response:
        line = selectors.find_active_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        return Response(selectors.line_ordered_stops_body(line))


@extend_schema(summary="List all active stops (FR-001)")
class StopListView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    permission_classes = [AllowAny]  # public on purpose: any visitor can list stops (FR-001, FR-024)
    authentication_classes = []
    serializer_class = StopResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[Stop]:
        return selectors.active_stops()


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
        stop = services.create_stop(code=data["code"], name=data["name"])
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
        line = services.create_line(code=data["code"], name=data["name"])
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
        services.set_line_pattern_stops(
            line,
            direction_label=data["directionLabel"],
            stop_ids=data["stopIds"],
        )
        return Response(selectors.line_ordered_stops_body(line))
