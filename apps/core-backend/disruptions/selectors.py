from uuid import UUID

from django.db.models import Prefetch, QuerySet

from disruptions.exceptions import DisruptionNotFoundError
from disruptions.models import Disruption, DisruptionScope


def _with_scopes(queryset: QuerySet[Disruption]) -> QuerySet[Disruption]:
    scope_qs = DisruptionScope.objects.select_related("line", "stop").order_by("created_at", "id")
    return queryset.prefetch_related(Prefetch("scopes", queryset=scope_qs))


def list_disruptions(
    *,
    include_closed: bool,
    disruption_type: str | None = None,
    status: str | None = None,
    line_id: UUID | None = None,
    stop_id: UUID | None = None,
    trip_id: UUID | None = None,
) -> QuerySet[Disruption]:
    """List disruptions ordered newest first with optional type, status, and scope filters."""
    queryset = _with_scopes(Disruption.objects.all())
    if not include_closed:
        queryset = queryset.exclude(status=Disruption.Status.CLOSED)
    if disruption_type is not None:
        queryset = queryset.filter(disruption_type=disruption_type)
    if status is not None:
        queryset = queryset.filter(status=status)
    if line_id is not None:
        queryset = queryset.filter(scopes__line_id=line_id)
    if stop_id is not None:
        queryset = queryset.filter(scopes__stop_id=stop_id)
    if trip_id is not None:
        queryset = queryset.filter(scopes__trip_id=trip_id)
    if any(value is not None for value in (line_id, stop_id, trip_id)):
        queryset = queryset.distinct()
    return queryset.order_by("-created_at", "-id")


def find_disruption(disruption_id: UUID) -> Disruption:
    """Return a single disruption with prefetched scopes or raise 404."""
    try:
        return _with_scopes(Disruption.objects).get(id=disruption_id)
    except Disruption.DoesNotExist as exc:
        raise DisruptionNotFoundError("Disruption not found.") from exc
