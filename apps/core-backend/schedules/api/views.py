import uuid
from typing import Any

from django.db.models import QuerySet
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
from network.models import Stop
from network.selectors import find_active_line, find_line, find_stop
from schedules import selectors, services
from schedules.api.serializers import (
    LineScheduleResponseSerializer,
    ServiceDateQuerySerializer,
    StaffHolidayCreateRequestSerializer,
    StaffHolidayQuerySerializer,
    StaffHolidayResponseSerializer,
    StaffHolidayUpdateRequestSerializer,
    StaffScheduleCreateRequestSerializer,
    StaffScheduledTripCreateRequestSerializer,
    StaffScheduledTripQuerySerializer,
    StaffScheduledTripResponseSerializer,
    StaffScheduledTripUpdateRequestSerializer,
    StaffSchedulePublishRequestSerializer,
    StaffScheduleQuerySerializer,
    StaffScheduleResolutionQuerySerializer,
    StaffScheduleResolutionResponseSerializer,
    StaffScheduleResponseSerializer,
    StaffScheduleSummaryResponseSerializer,
    StaffScheduleUpdateRequestSerializer,
    StaffScheduleVariantInputSerializer,
    StaffScheduleVariantResponseSerializer,
    StaffScheduleVariantUpdateRequestSerializer,
    StopDeparturesResponseSerializer,
    TripDetailQuerySerializer,
    TripDetailResponseSerializer,
    coerce_variant_fields,
)
from schedules.models import Holiday, Schedule, ScheduledTrip, ScheduleVariant
from schedules.services import StopTimeSpec, VariantSpec


def _variant_spec_from_data(item: dict[str, Any]) -> VariantSpec:
    return VariantSpec(
        code=str(item["code"]),
        name=str(item["name"]),
        condition_type=str(item["conditionType"]),
        weekdays=item.get("weekdays"),
        holiday_dates=item.get("holidayDates"),
        start_date=item.get("startDate"),
        end_date=item.get("endDate"),
    )


def _get_schedule_or_404(schedule_id: uuid.UUID) -> Schedule:
    schedule = selectors.find_schedule(schedule_id)
    if schedule is None:
        raise NotFound("Schedule not found.")
    return schedule


def _get_variant_or_404(schedule: Schedule, variant_id: uuid.UUID) -> ScheduleVariant:
    variant = selectors.find_schedule_variant(schedule, variant_id)
    if variant is None:
        raise NotFound("Schedule variant not found.")
    return variant


def _stop_time_specs_from_data(items: list[dict[str, Any]]) -> list[StopTimeSpec]:
    return [
        StopTimeSpec(
            pattern_stop_id=item["patternStopId"],
            arrival_offset_minutes=int(item["arrivalOffsetMinutes"]),
            departure_offset_minutes=int(item["departureOffsetMinutes"]),
        )
        for item in items
    ]


def _schedule_response(schedule_id: uuid.UUID, *, status_code: int = 200) -> Response:
    refetched = _get_schedule_or_404(schedule_id)
    return Response(StaffScheduleResponseSerializer(refetched).data, status=status_code)


def _variant_response(schedule: Schedule, variant_id: uuid.UUID, *, status_code: int = 200) -> Response:
    refetched = _get_variant_or_404(schedule, variant_id)
    return Response(StaffScheduleVariantResponseSerializer(refetched).data, status=status_code)


def _get_trip_or_404(variant: ScheduleVariant, trip_id: uuid.UUID) -> ScheduledTrip:
    trip = selectors.find_scheduled_trip(variant, trip_id)
    if trip is None:
        raise NotFound("Scheduled trip not found.")
    return trip


def _trip_response(variant: ScheduleVariant, trip_id: uuid.UUID, *, status_code: int = 200) -> Response:
    refetched = _get_trip_or_404(variant, trip_id)
    return Response(StaffScheduledTripResponseSerializer(refetched).data, status=status_code)


@extend_schema(summary="List calendar holidays for staff (FR-072, A-01)", parameters=[StaffHolidayQuerySerializer])
class StaffHolidayListCreateView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    """Staff calendar holiday listing and creation (FR-072, A-01)."""

    permission_classes = [IsStaff]
    serializer_class = StaffHolidayResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[Holiday]:
        query = StaffHolidayQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        return selectors.all_holidays(status=query.validated_data.get("status"))

    @extend_schema(
        summary="Create a calendar holiday entry (FR-072, A-01)",
        request=StaffHolidayCreateRequestSerializer,
        responses={
            201: StaffHolidayResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = StaffHolidayCreateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(
            request, action="holiday.created", entity_type="holiday", snapshot=model_snapshot(Holiday)
        ) as audit:
            holiday = services.create_holiday(service_date=data["serviceDate"], name=data["name"])
            audit.entity_id = holiday.id
        return Response(StaffHolidayResponseSerializer(holiday).data, status=201)


class StaffHolidayDetailView(APIView):
    """Retrieve or edit a calendar holiday for operational staff (FR-072, A-01)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Get holiday details (FR-072, A-01)",
        responses={
            200: StaffHolidayResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, holiday_id: uuid.UUID) -> Response:
        holiday = selectors.find_holiday(holiday_id)
        if holiday is None:
            raise NotFound("Holiday not found.")
        return Response(StaffHolidayResponseSerializer(holiday).data)

    @extend_schema(
        summary="Edit holiday details (FR-072, A-01)",
        request=StaffHolidayUpdateRequestSerializer,
        responses={
            200: StaffHolidayResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def patch(self, request: Request, holiday_id: uuid.UUID) -> Response:
        holiday = selectors.find_holiday(holiday_id)
        if holiday is None:
            raise NotFound("Holiday not found.")
        serializer = StaffHolidayUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(
            request,
            action="holiday.updated",
            entity_type="holiday",
            snapshot=model_snapshot(Holiday),
            entity_id=holiday.id,
        ):
            updated = services.update_holiday(
                holiday,
                service_date=data.get("serviceDate"),
                name=data.get("name"),
            )
        return Response(StaffHolidayResponseSerializer(updated).data)


class StaffHolidayDeactivateView(APIView):
    """Soft-deactivate a calendar holiday entry (FR-072, FR-103)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Deactivate a holiday entry (FR-072)",
        request=None,
        responses={
            200: StaffHolidayResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, holiday_id: uuid.UUID) -> Response:
        holiday = selectors.find_holiday(holiday_id)
        if holiday is None:
            raise NotFound("Holiday not found.")
        with audited(
            request,
            action="holiday.deactivated",
            entity_type="holiday",
            snapshot=model_snapshot(Holiday),
            entity_id=holiday.id,
        ):
            deactivated = services.deactivate_holiday(holiday)
        return Response(StaffHolidayResponseSerializer(deactivated).data)


@extend_schema(
    summary="List schedules and their variants for staff (FR-072)",
    parameters=[StaffScheduleQuerySerializer],
)
class StaffScheduleListCreateView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    """Staff schedule listing and draft creation (FR-072)."""

    permission_classes = [IsStaff]
    serializer_class = StaffScheduleResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[Schedule]:
        query = StaffScheduleQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        return selectors.all_schedules(line_id=params.get("lineId"), status=params.get("status"))

    @extend_schema(
        summary="Create a draft schedule with optional variants (FR-072)",
        request=StaffScheduleCreateRequestSerializer,
        responses={
            201: StaffScheduleResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = StaffScheduleCreateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        line = find_line(data["lineId"])
        if line is None:
            raise NotFound("Line not found.")
        variant_specs = [_variant_spec_from_data(item) for item in data.get("variants", ())]
        with audited(
            request, action="schedule.created", entity_type="schedule", snapshot=model_snapshot(Schedule)
        ) as audit:
            schedule = services.create_schedule(
                line=line,
                name=data["name"],
                valid_from=data.get("validFrom"),
                valid_to=data.get("validTo"),
                variants=variant_specs,
            )
            audit.entity_id = schedule.id
        return _schedule_response(schedule.id, status_code=201)


class StaffScheduleDetailView(APIView):
    """Retrieve or edit a draft schedule (FR-072)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Get schedule details and variants (FR-072)",
        responses={
            200: StaffScheduleResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, schedule_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        return Response(StaffScheduleResponseSerializer(schedule).data)

    @extend_schema(
        summary="Edit draft schedule metadata or validity dates (FR-072)",
        request=StaffScheduleUpdateRequestSerializer,
        responses={
            200: StaffScheduleResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def patch(self, request: Request, schedule_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        serializer = StaffScheduleUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(
            request,
            action="schedule.updated",
            entity_type="schedule",
            snapshot=model_snapshot(Schedule),
            entity_id=schedule.id,
        ):
            services.update_schedule(
                schedule,
                **{
                    key: data[api_key]
                    for api_key, key in (
                        ("name", "name"),
                        ("validFrom", "valid_from"),
                        ("validTo", "valid_to"),
                    )
                    if api_key in data
                },
            )
        return _schedule_response(schedule.id)


class StaffSchedulePublishView(APIView):
    """Publish a draft schedule after validating A-01/FR-074 invariants (FR-072, FR-074)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Publish a draft schedule revision (FR-072, FR-074)",
        request=StaffSchedulePublishRequestSerializer,
        responses={
            200: StaffScheduleResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, schedule_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        serializer = StaffSchedulePublishRequestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        with audited(
            request,
            action="schedule.published",
            entity_type="schedule",
            snapshot=model_snapshot(Schedule),
            entity_id=schedule.id,
        ):
            services.publish_schedule(
                schedule,
                supersede_existing=serializer.validated_data["supersedeExisting"],
                clock=default_clock,
            )
        return _schedule_response(schedule.id)


class StaffScheduleRetireView(APIView):
    """Retire a schedule while preserving historical snapshots (FR-072, FR-075)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Retire a schedule revision (FR-072, FR-075)",
        request=None,
        responses={
            200: StaffScheduleResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, schedule_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        with audited(
            request,
            action="schedule.retired",
            entity_type="schedule",
            snapshot=model_snapshot(Schedule),
            entity_id=schedule.id,
        ):
            services.retire_schedule(schedule, clock=default_clock)
        return _schedule_response(schedule.id)


class StaffScheduleReviseView(APIView):
    """Clone an existing schedule revision and active variants into a new draft (FR-072, FR-075)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Create an editable draft revision from an existing schedule (FR-072, FR-075)",
        request=None,
        responses={
            201: StaffScheduleResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, schedule_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        with audited(
            request, action="schedule.revised", entity_type="schedule", snapshot=model_snapshot(Schedule)
        ) as audit:
            draft = services.revise_schedule(schedule)
            audit.entity_id = draft.id
        return _schedule_response(draft.id, status_code=201)


class StaffScheduleVariantCreateView(APIView):
    """Add an operating-condition variant to a draft schedule (FR-072, A-01)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Add a schedule variant to a draft schedule (FR-072)",
        request=StaffScheduleVariantInputSerializer,
        responses={
            201: StaffScheduleVariantResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, schedule_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        serializer = StaffScheduleVariantInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with audited(
            request,
            action="schedule_variant.created",
            entity_type="schedule_variant",
            snapshot=model_snapshot(ScheduleVariant),
        ) as audit:
            variant = services.add_schedule_variant(schedule, _variant_spec_from_data(serializer.validated_data))
            audit.entity_id = variant.id
        return _variant_response(schedule, variant.id, status_code=201)


class StaffScheduleVariantDetailView(APIView):
    """Edit an operating-condition variant on a draft schedule (FR-072, FR-074)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Edit a schedule variant in a draft schedule (FR-072)",
        request=StaffScheduleVariantUpdateRequestSerializer,
        responses={
            200: StaffScheduleVariantResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def patch(self, request: Request, schedule_id: uuid.UUID, variant_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        variant = _get_variant_or_404(schedule, variant_id)
        serializer = StaffScheduleVariantUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = coerce_variant_fields(serializer.validated_data)
        with audited(
            request,
            action="schedule_variant.updated",
            entity_type="schedule_variant",
            snapshot=model_snapshot(ScheduleVariant),
            entity_id=variant.id,
        ):
            updated = services.update_schedule_variant(schedule, variant, **fields)
        return _variant_response(schedule, updated.id)


class StaffScheduleVariantDeactivateView(APIView):
    """Soft-deactivate a schedule variant inside a draft schedule (FR-072, FR-103)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Deactivate a schedule variant in a draft schedule (FR-072)",
        request=None,
        responses={
            200: StaffScheduleVariantResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, schedule_id: uuid.UUID, variant_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        variant = _get_variant_or_404(schedule, variant_id)
        with audited(
            request,
            action="schedule_variant.deactivated",
            entity_type="schedule_variant",
            snapshot=model_snapshot(ScheduleVariant),
            entity_id=variant.id,
        ):
            deactivated = services.deactivate_schedule_variant(schedule, variant)
        return _variant_response(schedule, deactivated.id)


@extend_schema(
    summary="List scheduled trips of a schedule variant (FR-073)",
    parameters=[StaffScheduledTripQuerySerializer],
)
class StaffScheduleVariantTripListCreateView(ListAPIView):  # type: ignore[type-arg]
    """List or define scheduled trips and expected stop times in a schedule variant (FR-073)."""

    permission_classes = [IsStaff]
    serializer_class = StaffScheduledTripResponseSerializer
    pagination_class = LimitCursorPagination

    def _get_parent_variant(self) -> tuple[Schedule, ScheduleVariant]:
        schedule = _get_schedule_or_404(self.kwargs["schedule_id"])
        variant = _get_variant_or_404(schedule, self.kwargs["variant_id"])
        return (schedule, variant)

    def get_queryset(self) -> QuerySet[ScheduledTrip]:
        _, variant = self._get_parent_variant()
        query = StaffScheduledTripQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        return selectors.variant_trips(variant, status=query.validated_data.get("status"))

    @extend_schema(
        summary="Create a scheduled trip with expected stop times (FR-073, FR-074)",
        request=StaffScheduledTripCreateRequestSerializer,
        responses={
            201: StaffScheduledTripResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, schedule_id: uuid.UUID, variant_id: uuid.UUID) -> Response:
        schedule, variant = self._get_parent_variant()
        serializer = StaffScheduledTripCreateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        pattern = selectors.find_pattern(data["patternId"])
        if pattern is None:
            raise NotFound("Route pattern not found.")
        with audited(
            request,
            action="scheduled_trip.created",
            entity_type="scheduled_trip",
            snapshot=model_snapshot(ScheduledTrip),
        ) as audit:
            trip = services.create_scheduled_trip(
                schedule,
                variant,
                pattern=pattern,
                public_identifier=data["publicIdentifier"],
                start_time=data["startTime"],
                stop_times=_stop_time_specs_from_data(data["stopTimes"]),
            )
            audit.entity_id = trip.id
        return _trip_response(variant, trip.id, status_code=201)


class StaffScheduleVariantTripDetailView(APIView):
    """Retrieve or edit a scheduled trip and its expected stop times (FR-073, FR-074)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Get scheduled trip details and stop times (FR-073)",
        responses={
            200: StaffScheduledTripResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, schedule_id: uuid.UUID, variant_id: uuid.UUID, trip_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        variant = _get_variant_or_404(schedule, variant_id)
        trip = _get_trip_or_404(variant, trip_id)
        return Response(StaffScheduledTripResponseSerializer(trip).data)

    @extend_schema(
        summary="Edit a scheduled trip or its expected stop times (FR-073, FR-074)",
        request=StaffScheduledTripUpdateRequestSerializer,
        responses={
            200: StaffScheduledTripResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def patch(self, request: Request, schedule_id: uuid.UUID, variant_id: uuid.UUID, trip_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        variant = _get_variant_or_404(schedule, variant_id)
        trip = _get_trip_or_404(variant, trip_id)
        serializer = StaffScheduledTripUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        pattern = None
        if "patternId" in data:
            pattern = selectors.find_pattern(data["patternId"])
            if pattern is None:
                raise NotFound("Route pattern not found.")
        with audited(
            request,
            action="scheduled_trip.updated",
            entity_type="scheduled_trip",
            snapshot=model_snapshot(ScheduledTrip),
            entity_id=trip.id,
        ):
            updated = services.update_scheduled_trip(
                schedule,
                variant,
                trip,
                pattern=pattern,
                public_identifier=data.get("publicIdentifier"),
                start_time=data.get("startTime"),
                stop_times=_stop_time_specs_from_data(data["stopTimes"]) if "stopTimes" in data else None,
                status=data.get("status"),
            )
        return _trip_response(variant, updated.id)


class StaffScheduleVariantTripDeactivateView(APIView):
    """Soft-deactivate a scheduled trip inside a draft schedule variant (FR-073, FR-103)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Deactivate a scheduled trip in a draft schedule variant (FR-073)",
        request=None,
        responses={
            200: StaffScheduledTripResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, schedule_id: uuid.UUID, variant_id: uuid.UUID, trip_id: uuid.UUID) -> Response:
        schedule = _get_schedule_or_404(schedule_id)
        variant = _get_variant_or_404(schedule, variant_id)
        trip = _get_trip_or_404(variant, trip_id)
        with audited(
            request,
            action="scheduled_trip.deactivated",
            entity_type="scheduled_trip",
            snapshot=model_snapshot(ScheduledTrip),
            entity_id=trip.id,
        ):
            deactivated = services.deactivate_scheduled_trip(schedule, variant, trip)
        return _trip_response(variant, deactivated.id)


class StaffLineScheduleResolutionView(APIView):
    """Resolve the active published schedule and winning A-01 variant for a line and date (FR-072, A-01)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Resolve applicable schedule and variant for a line and service date (FR-072, A-01)",
        parameters=[StaffScheduleResolutionQuerySerializer],
        responses={
            200: StaffScheduleResolutionResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, line_id: uuid.UUID) -> Response:
        line = find_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        query = StaffScheduleResolutionQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        service_date = selectors.resolve_service_date(
            query.validated_data.get("serviceDate"),
            clock=default_clock,
        )
        schedule, variant = selectors.resolve_schedule_and_variant(line, service_date=service_date)
        return Response(
            {
                "lineId": str(line.id),
                "lineCode": line.code,
                "serviceDate": service_date.isoformat(),
                "schedule": StaffScheduleSummaryResponseSerializer(schedule).data if schedule is not None else None,
                "variant": StaffScheduleVariantResponseSerializer(variant).data if variant is not None else None,
            }
        )


class LineScheduleView(APIView):
    """Public resolved schedule and disruption-adjusted timetable for a line, date, and optional window (FR-004, FR-007, FR-011..013, FR-073, A-01)."""

    permission_classes = [AllowAny]  # public on purpose: visitors consult published line schedules (FR-004, FR-024)
    authentication_classes = []

    @extend_schema(
        summary="Show published schedule, active variant, disruptions, and optional time-window filtered trips (FR-004, FR-007, FR-011..013, A-01)",
        parameters=[ServiceDateQuerySerializer],
        responses={
            200: LineScheduleResponseSerializer,
            400: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, line_id: uuid.UUID) -> Response:
        """Validate serviceDate and time window and return the published schedule, variant, disruptions, and matching trips."""
        line = find_active_line(line_id)
        if line is None:
            raise NotFound("Line not found.")
        query = ServiceDateQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        service_date = selectors.resolve_service_date(
            query.validated_data.get("serviceDate"),
            clock=default_clock,
        )
        payload = selectors.line_schedule_body(
            line,
            service_date=service_date,
            from_time=query.validated_data.get("fromTime"),
            to_time=query.validated_data.get("toTime"),
            clock=default_clock,
        )
        return Response(LineScheduleResponseSerializer(payload).data)


class StopDeparturesView(APIView):
    """Public stop departure board filtered by optional date/time window and ordered chronologically (FR-005, FR-007, FR-011..013, A-01)."""

    permission_classes = [AllowAny]  # public on purpose: visitors consult stop departure boards (FR-005, FR-024)
    authentication_classes = []

    @extend_schema(
        summary="Show stop departure board filtered by optional time window and ordered by expected departure (FR-005, FR-007, FR-011..013, A-01)",
        parameters=[ServiceDateQuerySerializer],
        responses={
            200: StopDeparturesResponseSerializer,
            400: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, stop_id: uuid.UUID) -> Response:
        """Validate serviceDate and time window and return chronological stop departures."""
        stop = find_stop(stop_id)
        if stop is None or stop.status != Stop.Status.ACTIVE:
            raise NotFound("Stop not found.")
        query = ServiceDateQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        service_date = selectors.resolve_service_date(
            query.validated_data.get("serviceDate"),
            clock=default_clock,
        )
        payload = selectors.stop_departures_body(
            stop,
            service_date=service_date,
            from_time=query.validated_data.get("fromTime"),
            to_time=query.validated_data.get("toTime"),
            clock=default_clock,
        )
        return Response(StopDeparturesResponseSerializer(payload).data)


class TripDetailView(APIView):
    """Public details of one scheduled trip on a service date (FR-009, FR-011, FR-013, FR-024)."""

    permission_classes = [AllowAny]  # public on purpose: visitors consult a trip's times and status (FR-009, FR-024)
    authentication_classes = []

    @extend_schema(
        summary="One scheduled trip on a service date: line, direction, stop times, status (FR-009)",
        parameters=[TripDetailQuerySerializer],
        responses={200: TripDetailResponseSerializer, 400: ErrorResponseSerializer, 404: ErrorResponseSerializer},
    )
    def get(self, request: Request, trip_id: uuid.UUID) -> Response:
        query = TripDetailQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        service_date = selectors.resolve_service_date(query.validated_data.get("serviceDate"), clock=default_clock)
        body = selectors.trip_detail_body(trip_id, service_date=service_date, clock=default_clock)
        if body is None:
            raise NotFound("Trip not found on this service date.")
        return Response(TripDetailResponseSerializer(body).data)
