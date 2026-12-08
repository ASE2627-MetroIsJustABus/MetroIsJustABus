"""Service-owned DATA-01 observations/operations; expected outcomes live separately."""

from datetime import date, timedelta
from typing import Any  # Any: public selector/management JSON

from metro_common.testdata import AT, FixedClock, id_for

from accounts.models import RoleAssignment
from disruptions.models import Disruption
from network.models import Line, PatternStop
from outbox.models import OutboxEvent
from schedules.models import ScheduledTrip, StopTime
from schedules.selectors import materialize_service_instant, resolve_schedule_and_variant


def inspect_dataset() -> dict[str, Any]:
    line_order = {}
    for label in ("A", "B"):
        line_order["D01-" + label] = list(
            PatternStop.objects.filter(pattern_id=id_for("pattern:" + label))
            .order_by("position")
            .values_list("stop__code", flat=True)
        )
    line = Line.objects.get(pk=id_for("line:A"))
    variants = {}
    for day in ("2026-03-16", "2026-03-19", "2026-03-20", "2026-03-21", "2027-01-04"):
        _, variant = resolve_schedule_and_variant(line, service_date=date.fromisoformat(day))
        variants[day] = variant.code if variant else None
    trip = ScheduledTrip.objects.get(pk=id_for("trip:A:WEEKLY"))
    offsets = {
        "D01-" + label: list(
            StopTime.objects.filter(scheduled_trip_id=id_for("trip:" + label + ":WEEKLY"))
            .order_by("pattern_stop__position")
            .values_list("departure_offset_minutes", flat=True)
        )
        for label in ("A", "B")
    }
    return {
        "line_order": line_order,
        "variants": variants,
        "trip_offsets": offsets,
        "winter_departure_utc": materialize_service_instant(date(2026, 3, 16), trip.start_time, 0)[0].isoformat(),
        "summer_departure_utc": materialize_service_instant(date(2026, 7, 6), trip.start_time, 0)[0].isoformat(),
        "roles": list(RoleAssignment.objects.order_by("role").values_list("role", flat=True)),
        "baseline_disruptions": list(
            Disruption.objects.filter(id__in=[id_for("disruption:ACTIVE"), id_for("disruption:PLANNED")])
            .order_by("status")
            .values_list("status", flat=True)
        ),
    }


def run_action(action: str) -> dict[str, Any]:
    if action == "mutate":
        Line.objects.filter(pk=id_for("line:A")).update(name="DATA-01 deliberately modified")
        return {"mutated": True}
    from disruptions.services import register_disruption

    disruption = register_disruption(
        author_id=id_for("user:staff"),
        disruption_type="OTHER",
        title="DATA-01 integrated change",
        effective_from=AT,
        effective_to=AT + timedelta(minutes=30),
        line_ids=[id_for("line:A")],
        correlation_id="data01-integrated",
        clock=FixedClock(),
    )
    events = list(OutboxEvent.objects.filter(body__correlationId="data01-integrated").values_list("body", flat=True))
    return {
        "disruption_id": str(disruption.id),
        "events": [{"event_id": e["eventId"], "type": e["type"]} for e in events],
    }
