import uuid

from drf_spectacular.utils import extend_schema
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.auth import ValidatorTokenAuthentication
from common.pagination import LimitCursorPagination
from common.permissions import IsPassenger, IsStaff, IsValidatorDevice
from common.schema import ErrorResponseSerializer
from tickets import selectors, services
from tickets.api.serializers import (
    StaffTicketLookupSerializer,
    StaffValidationAttemptSerializer,
    TicketResponseSerializer,
    ValidationRequestSerializer,
    ValidationResponseSerializer,
)
from tickets.exceptions import TicketNotFound, ValidationIdempotencyKeyInvalid

IDEMPOTENCY_HEADER = "Idempotency-Key"


def extract_optional_idempotency_key(request: Request) -> uuid.UUID | None:
    """Parse the optional Idempotency-Key UUID header from a validation request (FR-045)."""
    raw = request.headers.get(IDEMPOTENCY_HEADER)
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise ValidationIdempotencyKeyInvalid() from exc


class TicketPagination(LimitCursorPagination):
    ordering = ("-created_at", "-id")


@extend_schema(
    summary="List passenger tickets (FR-034)",
    responses={
        200: TicketResponseSerializer(many=True),
        401: ErrorResponseSerializer,
        403: ErrorResponseSerializer,
    },
)
class TicketListView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    permission_classes = [IsPassenger]
    serializer_class = TicketResponseSerializer
    pagination_class = TicketPagination

    def get_queryset(self):  # type: ignore[no-untyped-def]  # signature fixed by DRF
        return selectors.list_passenger_tickets(self.request.user.id)


class TicketDetailView(APIView):
    permission_classes = [IsPassenger]

    @extend_schema(
        summary="Retrieve passenger ticket and validation history (FR-034)",
        responses={
            200: TicketResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, ticket_id: uuid.UUID) -> Response:
        ticket = selectors.get_passenger_ticket(ticket_id, request.user.id)
        if ticket is None:
            raise TicketNotFound()
        serializer = TicketResponseSerializer(ticket)
        return Response(serializer.data)


# Accept entrance validation requests from fixed validators (FR-040, A-05, A-13).
class ValidationCreateView(APIView):
    authentication_classes = [ValidatorTokenAuthentication]
    permission_classes = [IsValidatorDevice]

    @extend_schema(
        summary="Accept a ticket validation request (FR-040)",
        request=ValidationRequestSerializer,
        responses={
            200: ValidationResponseSerializer,
            400: ErrorResponseSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
            422: ErrorResponseSerializer,
        },
    )
    def post(self, request: Request) -> Response:
        # Validate the request payload, derive the stop from the validator, and record the attempt.
        idempotency_key = extract_optional_idempotency_key(request)
        serializer = ValidationRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        outcome = services.accept_validation_request(
            services.ValidationInput(
                ticket_id=data["ticketId"],
                validator_id=data["validatorId"],
                used_at=data["usedAt"],
                idempotency_key=idempotency_key,
            )
        )
        return Response(ValidationResponseSerializer(outcome).data, status=200)


class StaffValidationAttemptPagination(LimitCursorPagination):
    ordering = ("-decided_at", "-id")


class StaffTicketLookupView(APIView):
    """Staff support lookup of any ticket: state, journeys, validity window, state changes (FR-084, FR-101)."""

    permission_classes = [IsStaff]

    @extend_schema(
        summary="Look up a ticket for support (FR-084)",
        responses={
            200: StaffTicketLookupSerializer,
            401: ErrorResponseSerializer,
            403: ErrorResponseSerializer,
            404: ErrorResponseSerializer,
        },
    )
    def get(self, request: Request, ticket_id: uuid.UUID) -> Response:
        ticket = selectors.get_ticket_for_staff(ticket_id)
        if ticket is None:
            raise TicketNotFound()
        return Response(StaffTicketLookupSerializer(services.build_staff_ticket_view(ticket)).data)


@extend_schema(
    summary="List a ticket's validation attempts newest first for support (FR-084)",
    responses={
        200: StaffValidationAttemptSerializer(many=True),
        401: ErrorResponseSerializer,
        403: ErrorResponseSerializer,
        404: ErrorResponseSerializer,
    },
)
class StaffTicketValidationListView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    permission_classes = [IsStaff]
    serializer_class = StaffValidationAttemptSerializer
    pagination_class = StaffValidationAttemptPagination

    def get_queryset(self):  # type: ignore[no-untyped-def]  # signature fixed by DRF
        ticket_id = self.kwargs["ticket_id"]
        if selectors.get_ticket_by_id(ticket_id) is None:
            raise TicketNotFound()
        return selectors.list_ticket_validation_attempts(ticket_id)
