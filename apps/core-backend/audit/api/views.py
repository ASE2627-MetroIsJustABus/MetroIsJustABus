from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework.generics import ListAPIView

from audit.api.serializers import AuditQuerySerializer, AuditRecordSerializer
from audit.models import AuditRecord
from common.pagination import LimitCursorPagination
from common.permissions import IsStaff
from common.schema import ErrorResponseSerializer


class AuditPagination(LimitCursorPagination):
    ordering = ("-occurred_at", "-id")


@extend_schema(
    summary="Staff audit trail of network and schedule changes, newest first; disruptions: staff/disruptions/{id}/history (NFR-057, FR-095)",
    parameters=[AuditQuerySerializer],
    responses={
        200: AuditRecordSerializer(many=True),
        400: ErrorResponseSerializer,
        401: ErrorResponseSerializer,
        403: ErrorResponseSerializer,
    },
)
class StaffAuditListView(ListAPIView):  # type: ignore[type-arg]  # DRF views are not generic at runtime
    permission_classes = [IsStaff]
    serializer_class = AuditRecordSerializer
    pagination_class = AuditPagination

    def get_queryset(self) -> QuerySet[AuditRecord]:
        query = AuditQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        records = AuditRecord.objects.all()
        if "entityType" in data:
            records = records.filter(entity_type=data["entityType"])
        if "entityId" in data:
            records = records.filter(entity_id=data["entityId"])
        if "actorId" in data:
            records = records.filter(actor_id=data["actorId"])
        if "from" in data:
            records = records.filter(occurred_at__gte=data["from"])
        if "to" in data:
            records = records.filter(occurred_at__lt=data["to"])
        return records
