"""Read queries for public network consultation (conventions.md, Code)."""

import uuid
from datetime import datetime
from typing import Any  # Any: nested line-pattern-stops JSON response structure

from django.db.models import Prefetch, QuerySet

from common.clock import Clock, default_clock
from disruptions.selectors import disruption_impacts_by_target
from network.models import Line, PatternStop, RoutePattern, Stop


def active_lines() -> QuerySet[Line]:
    return Line.objects.filter(status=Line.Status.ACTIVE)


def active_stops() -> QuerySet[Stop]:
    return Stop.objects.filter(status=Stop.Status.ACTIVE)


def all_lines() -> QuerySet[Line]:
    return Line.objects.all()


def find_line(line_id: uuid.UUID) -> Line | None:
    return Line.objects.filter(id=line_id).first()


def all_stops() -> QuerySet[Stop]:
    return Stop.objects.all()


def find_stop(stop_id: uuid.UUID) -> Stop | None:
    return Stop.objects.filter(id=stop_id).first()


def find_active_line(line_id: uuid.UUID) -> Line | None:
    return active_lines().filter(id=line_id).first()


def line_ordered_stops_body(
    line: Line,
    *,
    at: datetime | None = None,
    period_from: datetime | None = None,
    period_to: datetime | None = None,
    clock: Clock = default_clock,
) -> dict[str, Any]:
    """Return published directional stop sequences and affecting disruptions for an active line (FR-002, FR-010)."""
    patterns = list(
        RoutePattern.objects.filter(line=line, status=RoutePattern.Status.PUBLISHED)
        .prefetch_related(
            Prefetch(
                "pattern_stops",
                queryset=PatternStop.objects.select_related("stop").order_by("position", "id"),
            )
        )
        .order_by("direction_label", "revision", "id")
    )
    stop_ids = [item.stop.id for pattern in patterns for item in pattern.pattern_stops.all()]
    by_line, by_stop = disruption_impacts_by_target(
        line_ids=[line.id],
        stop_ids=stop_ids,
        at=at,
        period_from=period_from,
        period_to=period_to,
        clock=clock,
    )
    return {
        "lineId": str(line.id),
        "lineCode": line.code,
        "lineName": line.name,
        "disruptions": by_line.get(line.id, []),
        "patterns": [
            {
                "id": str(pattern.id),
                "directionLabel": pattern.direction_label,
                "revision": pattern.revision,
                "stops": [
                    {
                        "position": item.position,
                        "stopId": str(item.stop.id),
                        "code": item.stop.code,
                        "name": item.stop.name,
                        "disruptions": by_stop.get(item.stop.id, []),
                    }
                    for item in pattern.pattern_stops.all()
                ],
            }
            for pattern in patterns
        ],
    }
