from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet
from django.utils import timezone

from accounts.models import User
from common.clock import Clock, default_clock, to_iso
from disruptions.exceptions import DisruptionNotFoundError, InvalidDisruptionPeriodError
from disruptions.models import Disruption, DisruptionChange, DisruptionScope

_OPERATIONAL_STATE_PRECEDENCE: dict[str, tuple[int, str]] = {
    "DELAY": (1, "DELAYED"),
    "DIVERSION": (2, "DIVERTED"),
    "CANCELLATION": (3, "CANCELLED"),
}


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


def resolve_disruption_status(
    disruption: Disruption,
    *,
    clock: Clock = default_clock,
    at: datetime | None = None,
) -> str:
    """Resolve effective disruption status at reference time from its operating period (FR-094)."""
    if disruption.status == Disruption.Status.CLOSED:
        return Disruption.Status.CLOSED
    reference_time = ensure_aware_datetime(at, field_name="at") if at is not None else clock.now()
    if reference_time < disruption.effective_from:
        return Disruption.Status.PLANNED
    if disruption.effective_to is not None and reference_time >= disruption.effective_to:
        return Disruption.Status.CLOSED
    return Disruption.Status.ACTIVE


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
    clock: Clock = default_clock,
) -> bool:
    """Return whether a disruption impacts the given entities and/or time window (FR-091, FR-094).

    Semantics:
    - Operating periods use half-open intervals [effective_from, effective_to): start is inclusive,
      end is exclusive (unbounded when effective_to is None).
    - When neither 'at' nor a period window is given, checks against clock.now() so planned disruptions
      do not apply before their effective start.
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

    if aware_at is None and aware_from is None and aware_to is None:
        aware_at = clock.now()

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
    match_all: bool = False,
    clock: Clock = default_clock,
) -> QuerySet[Disruption]:
    """List disruptions newest first using union-of-entities and effective lifecycle status (FR-091, FR-094).

    match_all (FR-014): every given line/stop/trip must be in the scope instead of any of them. Unscoped
    (network-wide) disruptions match either way.
    """
    aware_at, aware_from, aware_to = _validate_time_filter(
        at=at,
        period_from=period_from,
        period_to=period_to,
    )
    now = clock.now()

    queryset = _with_scopes(Disruption.objects.all())
    if not include_closed:
        if status == Disruption.Status.CLOSED:
            return queryset.none()
        queryset = queryset.exclude(status=Disruption.Status.CLOSED)
        if aware_at is None and aware_from is None and aware_to is None and status is None:
            queryset = queryset.filter(Q(effective_to__isnull=True) | Q(effective_to__gt=now))
    if disruption_type is not None:
        queryset = queryset.filter(disruption_type=disruption_type)
    if status is not None:
        if status == Disruption.Status.PLANNED:
            queryset = queryset.exclude(status=Disruption.Status.CLOSED).filter(effective_from__gt=now)
        elif status == Disruption.Status.ACTIVE:
            queryset = (
                queryset.exclude(status=Disruption.Status.CLOSED)
                .filter(effective_from__lte=now)
                .filter(Q(effective_to__isnull=True) | Q(effective_to__gt=now))
            )
        elif status == Disruption.Status.CLOSED:
            queryset = queryset.filter(Q(status=Disruption.Status.CLOSED) | Q(effective_to__lte=now))

    if aware_at is not None:
        queryset = queryset.filter(effective_from__lte=aware_at).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gt=aware_at)
        )
    else:
        if aware_to is not None:
            queryset = queryset.filter(effective_from__lt=aware_to)
        if aware_from is not None:
            queryset = queryset.filter(Q(effective_to__isnull=True) | Q(effective_to__gt=aware_from))

    if match_all:
        unscoped = ~Exists(DisruptionScope.objects.filter(disruption_id=OuterRef("pk")))
        for entity in (Q(line_id=line_id) if line_id else None, Q(stop_id=stop_id) if stop_id else None,
                       Q(trip_id=trip_id) if trip_id else None):  # fmt: skip
            if entity is not None:
                in_scope = Exists(DisruptionScope.objects.filter(disruption_id=OuterRef("pk")).filter(entity))
                queryset = queryset.filter(in_scope | unscoped)
        return queryset.order_by("-created_at", "-id")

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


def serialize_disruption_summary(
    disruption: Disruption,
    *,
    clock: Clock = default_clock,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Serialize compact passenger-facing disruption metadata for network views (FR-010)."""
    return {
        "id": str(disruption.id),
        "type": disruption.disruption_type,
        "status": resolve_disruption_status(disruption, clock=clock, at=at),
        "title": disruption.title,
        "description": disruption.description,
        "delayMinutes": disruption.delay_minutes,
        "effectiveFrom": to_iso(disruption.effective_from),
        "effectiveTo": to_iso(disruption.effective_to) if disruption.effective_to is not None else None,
    }


def disruption_impacts_by_target(
    *,
    line_ids: Sequence[UUID] = (),
    stop_ids: Sequence[UUID] = (),
    at: datetime | None = None,
    period_from: datetime | None = None,
    period_to: datetime | None = None,
    clock: Clock = default_clock,
) -> tuple[dict[UUID, list[dict[str, Any]]], dict[UUID, list[dict[str, Any]]]]:
    """Load non-closed active and planned disruptions mapped to requested lines and stops in one query (FR-010)."""
    unique_lines = list(dict.fromkeys(line_ids))
    unique_stops = list(dict.fromkeys(stop_ids))
    by_line: dict[UUID, list[dict[str, Any]]] = {line_id: [] for line_id in unique_lines}
    by_stop: dict[UUID, list[dict[str, Any]]] = {stop_id: [] for stop_id in unique_stops}
    if not unique_lines and not unique_stops:
        _validate_time_filter(at=at, period_from=period_from, period_to=period_to)
        return by_line, by_stop

    queryset = list_disruptions(
        include_closed=False,
        at=at,
        period_from=period_from,
        period_to=period_to,
        clock=clock,
    )
    target_q = Q()
    if unique_lines:
        target_q |= Q(line_id__in=unique_lines)
    if unique_stops:
        target_q |= Q(stop_id__in=unique_stops)
    has_any_scope = DisruptionScope.objects.filter(disruption_id=OuterRef("pk"))
    has_target_scope = DisruptionScope.objects.filter(disruption_id=OuterRef("pk")).filter(target_q)
    queryset = queryset.filter(Exists(has_target_scope) | ~Exists(has_any_scope))

    for disruption in queryset:
        summary = serialize_disruption_summary(disruption, clock=clock, at=at)
        scopes = list(disruption.scopes.all())
        if not scopes:
            for line_id in unique_lines:
                by_line[line_id].append(summary)
            for stop_id in unique_stops:
                by_stop[stop_id].append(summary)
            continue

        matched_lines = {
            item.line_id
            for item in scopes
            if item.target_type == DisruptionScope.TargetType.LINE and item.line_id in by_line
        }
        matched_stops = {
            item.stop_id
            for item in scopes
            if item.target_type == DisruptionScope.TargetType.STOP and item.stop_id in by_stop
        }
        for line_id in matched_lines:
            by_line[line_id].append(summary)
        for stop_id in matched_stops:
            by_stop[stop_id].append(summary)

    return by_line, by_stop


def _disruption_overlaps_window(disruption: Disruption, *, window_start: datetime, window_end: datetime) -> bool:
    """Return True when a disruption's [effective_from, effective_to) intersects the trip window."""
    if window_end <= window_start:
        if disruption.effective_from > window_start:
            return False
        return disruption.effective_to is None or disruption.effective_to > window_start
    if disruption.effective_from >= window_end:
        return False
    return disruption.effective_to is None or disruption.effective_to > window_start


def _disruption_matches_trip_scope(
    disruption: Disruption,
    *,
    line_id: UUID,
    trip_id: UUID,
    stop_ids: Collection[UUID],
) -> bool:
    """Return True when a disruption targets the trip, its line, one of its stops, or is network-wide."""
    scopes = list(disruption.scopes.all())
    if not scopes:
        return True
    target_type = DisruptionScope.TargetType
    return any(
        (item.target_type == target_type.TRIP and item.trip_id == trip_id)
        or (item.target_type == target_type.LINE and item.line_id == line_id)
        or (item.target_type == target_type.STOP and item.stop_id in stop_ids)
        for item in scopes
    )


def _matching_trip_disruptions(
    disruptions: Sequence[Disruption],
    *,
    line_id: UUID,
    trip_id: UUID,
    stop_ids: Collection[UUID],
    window_start: datetime,
    window_end: datetime,
) -> list[Disruption]:
    """Return non-closed disruptions whose period and scope affect a materialized trip (FR-011, FR-012)."""
    return [
        disruption
        for disruption in disruptions
        if disruption.status != Disruption.Status.CLOSED
        and _disruption_overlaps_window(disruption, window_start=window_start, window_end=window_end)
        and _disruption_matches_trip_scope(
            disruption,
            line_id=line_id,
            trip_id=trip_id,
            stop_ids=stop_ids,
        )
    ]


def resolve_trip_disruptions(
    disruptions: Sequence[Disruption],
    *,
    line_id: UUID,
    trip_id: UUID,
    stop_ids: Collection[UUID],
    window_start: datetime,
    window_end: datetime,
    clock: Clock = default_clock,
) -> list[dict[str, Any]]:
    """Serialize compact summaries of all non-closed disruptions affecting a materialized trip (FR-012)."""
    matched = _matching_trip_disruptions(
        disruptions,
        line_id=line_id,
        trip_id=trip_id,
        stop_ids=stop_ids,
        window_start=window_start,
        window_end=window_end,
    )
    return [serialize_disruption_summary(disruption, clock=clock) for disruption in matched]


def resolve_trip_operational_state(
    disruptions: Sequence[Disruption],
    *,
    line_id: UUID,
    trip_id: UUID,
    stop_ids: Collection[UUID],
    window_start: datetime,
    window_end: datetime,
) -> tuple[str, int | None]:
    """Derive (operationalStatus, delayMinutes) for a materialized trip from non-closed disruptions (FR-011)."""
    best_rank = 0
    best_status = "ON_TIME"
    max_delay_minutes: int | None = None

    for disruption in _matching_trip_disruptions(
        disruptions,
        line_id=line_id,
        trip_id=trip_id,
        stop_ids=stop_ids,
        window_start=window_start,
        window_end=window_end,
    ):
        mapped = _OPERATIONAL_STATE_PRECEDENCE.get(disruption.disruption_type)
        if mapped is None:
            continue

        rank, status_name = mapped
        if disruption.disruption_type == Disruption.DisruptionType.DELAY and disruption.delay_minutes is not None:
            max_delay_minutes = (
                disruption.delay_minutes
                if max_delay_minutes is None
                else max(max_delay_minutes, disruption.delay_minutes)
            )
        if rank > best_rank:
            best_rank = rank
            best_status = status_name

    return (best_status, max_delay_minutes if best_status == "DELAYED" else None)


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
