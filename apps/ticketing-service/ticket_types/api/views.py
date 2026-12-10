import uuid

from django.db.models import QuerySet
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import audited, model_snapshot
from common.pagination import LimitCursorPagination
from common.permissions import IsStaff
from common.schema import ErrorResponseSerializer
from ticket_types import selectors, services
from ticket_types.api.serializers import (
    StaffTicketTypeCreateRequestSerializer,
    StaffTicketTypeResponseSerializer,
    StaffTicketTypeUpdateRequestSerializer,
    TicketTypeResponseSerializer,
)
from ticket_types.exceptions import TicketTypeNotFound
from ticket_types.models import TicketType


@extend_schema(summary="List ticket types that can be bought (FR-031)")
class TicketTypeListView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    permission_classes = [AllowAny]  # public on purpose (N-01)
    authentication_classes = []
    serializer_class = TicketTypeResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[TicketType]:
        return selectors.active_ticket_types()


class StaffTicketTypeListCreateView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    """Staff ticket-type listing (active + retired) and creation (FR-080, FR-101)."""

    permission_classes = [IsStaff]
    serializer_class = StaffTicketTypeResponseSerializer
    pagination_class = LimitCursorPagination

    def get_queryset(self) -> QuerySet[TicketType]:
        status_filter = self.request.query_params.get("status")
        if status_filter is not None and status_filter not in TicketType.Status.values:
            raise ValidationError({"status": "Status must be ACTIVE or RETIRED."})
        return selectors.list_all_ticket_types(status=status_filter)

    @extend_schema(
        summary="List all ticket types including retired for staff (FR-080)",
        parameters=[
            OpenApiParameter(
                "status",
                OpenApiTypes.STR,
                OpenApiParameter.QUERY,
                required=False,
                enum=["ACTIVE", "RETIRED"],
            )
        ],
        responses={
            200: StaffTicketTypeResponseSerializer(many=True),
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, *args: object, **kwargs: object) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        summary="Create a ticket type (FR-080)",
        request=StaffTicketTypeCreateRequestSerializer,
        responses={
            201: StaffTicketTypeResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            409: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        serializer = StaffTicketTypeCreateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(
            request, action="ticket_type.created", entity_type="ticket_type", snapshot=model_snapshot(TicketType)
        ) as audit:
            ticket_type = services.create_ticket_type(
                services.TicketTypeCreate(
                    code=data["code"],
                    name=data["name"],
                    description=data["description"],
                    price_cents=data["priceCents"],
                    currency=data.get("currency", "EUR"),
                    terms=data.get("terms", {}),
                )
            )
            audit.entity_id = ticket_type.id
        return Response(StaffTicketTypeResponseSerializer(ticket_type).data, status=201)


class StaffTicketTypeDetailView(APIView):
    """Retrieve or edit a ticket type for operational staff (FR-080, FR-081, FR-101)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Retrieve ticket type details for staff (FR-080)",
        responses={
            200: StaffTicketTypeResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, ticket_type_id: uuid.UUID) -> Response:
        ticket_type = selectors.find_ticket_type(ticket_type_id)
        if ticket_type is None:
            raise TicketTypeNotFound()
        return Response(StaffTicketTypeResponseSerializer(ticket_type).data)

    @extend_schema(
        summary="Edit a ticket type without altering issued tickets (FR-080, FR-081)",
        request=StaffTicketTypeUpdateRequestSerializer,
        responses={
            200: StaffTicketTypeResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def patch(self, request: Request, ticket_type_id: uuid.UUID) -> Response:
        serializer = StaffTicketTypeUpdateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with audited(
            request,
            action="ticket_type.updated",
            entity_type="ticket_type",
            snapshot=model_snapshot(TicketType),
            entity_id=ticket_type_id,
        ):
            updated = services.update_ticket_type(
                ticket_type_id,
                services.TicketTypeUpdate(
                    name=data.get("name"),
                    description=data.get("description"),
                    price_cents=data.get("priceCents"),
                    currency=data.get("currency"),
                    terms=data.get("terms"),
                ),
            )
        return Response(StaffTicketTypeResponseSerializer(updated).data)


class StaffTicketTypeRetireView(APIView):
    """Retire a ticket type from sale while preserving historical data (FR-080, FR-101, FR-103)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Retire a ticket type (FR-080)",
        request=None,
        responses={
            200: StaffTicketTypeResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request, ticket_type_id: uuid.UUID) -> Response:
        with audited(
            request,
            action="ticket_type.retired",
            entity_type="ticket_type",
            snapshot=model_snapshot(TicketType),
            entity_id=ticket_type_id,
        ):
            retired = services.retire_ticket_type(ticket_type_id)
        return Response(StaffTicketTypeResponseSerializer(retired).data)
