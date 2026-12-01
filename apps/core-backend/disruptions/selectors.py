from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet
from django.utils import timezone

from accounts.models import User
from disruptions.exceptions import DisruptionNotFoundError, InvalidDisruptionPeriodError
from disruptions.models import Disruption, DisruptionChange, DisruptionScope


def ensure_aware_datetime(value: datetime, *, field_name: str) -> datetime:
    """Require timezone-aware timestamps so half-open period comparisons are unambiguous."""
    if timezone.is_naive(value):
        raise InvalidDisruptionPeriodError(f"{field_name} must include a timezone offset.")
    return value


def _validate_time_filter(
    *,
    at: datetime | None,
    period_from: datetime | None,
    period_to: datetime | None,
) -> tuple[datetime | None, datetime | None, datetime | None]:
    aware_at = ensure_aware_datetime(at, field_name="at") if at is not None else None
    aware_from = ensure_aware_datetime(period_from, field_name="periodFrom") if period_from is not None else None
    aware_to = ensure_aware_datetime(period_to, field_name="periodTo") if period_to is not None else None
    if aware_at is not None and (aware_from is not None or aware_to is not None):
        raise InvalidDisruptionPeriodError(
            "Specify either 'at' or a period window ('periodFrom'/'periodTo'), not both."
        )
    if aware_from is not None and aware_to is not None and aware_to <= aware_from:
        raise InvalidDisruptionPeriodError("periodTo must be after periodFrom.")
    return aware_at, aware_from, aware_to


def _with_scopes(queryset: QuerySet[Disruption]) -> QuerySet[Disruption]:
    scope_qs = DisruptionScope.objects.select_related("line", "stop").order_by("created_at", "id")
    return queryset.prefetch_related(Prefetch("scopes", queryset=scope_qs))


def disruption_matches_impact(
    disruption: Disruption,
    *,
    line_id: UUID | None = None,
    stop_id: UUID | None = None,
    trip_id: UUID | None = None,
    at: datetime | None = None,
    period_from: datetime | None = None,
    period_to: datetime | None = None,
    include_closed: bool = False,
) -> bool:
    """Return whether a disruption impacts the given entities and/or time window (FR-091).

    Semantics:
    - Operating periods use half-open intervals [effective_from, effective_to): start is inclusive,
      end is exclusive (unbounded when effective_to is None).
    - Period overlap checks half-open intersection against [period_from, period_to).
    - Entity matching takes the union across any requested (line_id, stop_id, trip_id) and intersects
      it with the time window; disruptions without entity rows are period-only (network-wide).
    """
    aware_at, aware_from, aware_to = _validate_time_filter(
        at=at,
        period_from=period_from,
        period_to=period_to,
    )
    if not include_closed and disruption.status == Disruption.Status.CLOSED:
        return False

    if aware_at is not None:
        if aware_at < disruption.effective_from:
            return False
        if disruption.effective_to is not None and aware_at >= disruption.effective_to:
            return False
    else:
        if aware_to is not None and disruption.effective_from >= aware_to:
            return False
        if aware_from is not None and disruption.effective_to is not None and disruption.effective_to <= aware_from:
            return False

    if any(value is not None for value in (line_id, stop_id, trip_id)):
        scopes = list(disruption.scopes.all())
        if scopes:
            target_type = DisruptionScope.TargetType
            matched_entity = any(
                (line_id is not None and item.target_type == target_type.LINE and item.line_id == line_id)
                or (stop_id is not None and item.target_type == target_type.STOP and item.stop_id == stop_id)
                or (trip_id is not None and item.target_type == target_type.TRIP and item.trip_id == trip_id)
                for item in scopes
            )
            if not matched_entity:
                return False

    return True


def list_disruptions(
    *,
    include_closed: bool,
    disruption_type: str | None = None,
    status: str | None = None,
    line_id: UUID | None = None,
    stop_id: UUID | None = None,
    trip_id: UUID | None = None,
    at: datetime | None = None,
    period_from: datetime | None = None,
    period_to: datetime | None = None,
) -> QuerySet[Disruption]:
    """List disruptions newest first using union-of-entities intersected with operating period (FR-091)."""
    aware_at, aware_from, aware_to = _validate_time_filter(
        at=at,
        period_from=period_from,
        period_to=period_to,
    )

    queryset = _with_scopes(Disruption.objects.all())
    if not include_closed:
        queryset = queryset.exclude(status=Disruption.Status.CLOSED)
    if disruption_type is not None:
        queryset = queryset.filter(disruption_type=disruption_type)
    if status is not None:
        queryset = queryset.filter(status=status)

    if aware_at is not None:
        queryset = queryset.filter(effective_from__lte=aware_at).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gt=aware_at)
        )
    else:
        if aware_to is not None:
            queryset = queryset.filter(effective_from__lt=aware_to)
        if aware_from is not None:
            queryset = queryset.filter(Q(effective_to__isnull=True) | Q(effective_to__gt=aware_from))

    scope_match_q = Q()
    if line_id is not None:
        scope_match_q |= Q(line_id=line_id)
    if stop_id is not None:
        scope_match_q |= Q(stop_id=stop_id)
    if trip_id is not None:
        scope_match_q |= Q(trip_id=trip_id)
    if scope_match_q:
        has_any_scope = DisruptionScope.objects.filter(disruption_id=OuterRef("pk"))
        has_matching_scope = DisruptionScope.objects.filter(disruption_id=OuterRef("pk")).filter(scope_match_q)
        queryset = queryset.filter(Exists(has_matching_scope) | ~Exists(has_any_scope))

    return queryset.order_by("-created_at", "-id")


def find_disruption(disruption_id: UUID) -> Disruption:
    """Return a single disruption with prefetched scopes or raise 404."""
    try:
        return _with_scopes(Disruption.objects).get(id=disruption_id)
    except Disruption.DoesNotExist as exc:
        raise DisruptionNotFoundError("Disruption not found.") from exc


def list_disruption_changes(disruption_id: UUID) -> QuerySet[DisruptionChange]:
    """Return chronological append-only change records for a disruption or raise 404."""
    if not Disruption.objects.filter(id=disruption_id).exists():
        raise DisruptionNotFoundError("Disruption not found.")
    return DisruptionChange.objects.filter(disruption_id=disruption_id).order_by("occurred_at", "id")


def actor_identity_by_id(actor_ids: Sequence[UUID]) -> dict[UUID, tuple[str, str]]:
    """Resolve actor email and full name in one query for history authorship display."""
    unique_ids = set(actor_ids)
    if not unique_ids:
        return {}
    users = User.objects.select_related("profile").filter(id__in=unique_ids)
    result: dict[UUID, tuple[str, str]] = {}
    for user in users:
        profile = getattr(user, "profile", None)
        full_name = profile.full_name if profile is not None else ""
        result[user.id] = (user.email, full_name)
    return result
