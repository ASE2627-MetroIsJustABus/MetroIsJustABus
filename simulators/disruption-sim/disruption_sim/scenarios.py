"""Deterministic demo and verification scenarios driven exclusively through staff HTTP APIs."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from disruption_sim.client import SIMULATOR_SOURCE, DisruptionScopeInput, DisruptionSimClient


@dataclass(frozen=True)
class ScenarioReport:
    """Structured evidence produced by running a full simulated disruption lifecycle."""

    disruption_id: str
    correlation_id: str
    source: str
    initial_status: str
    updated_delay_minutes: int | None
    extended_to: str | None
    final_status: str
    passenger_visible_while_active: bool
    passenger_hidden_after_close: bool
    history_actions: list[str]
    history_sources: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve_scope(
    client: DisruptionSimClient,
    *,
    line_ids: tuple[str, ...],
    stop_ids: tuple[str, ...],
    trip_ids: tuple[str, ...],
) -> DisruptionScopeInput:
    if line_ids or stop_ids or trip_ids:
        return DisruptionScopeInput(line_ids=line_ids, stop_ids=stop_ids, trip_ids=trip_ids)

    lines = client.list_lines()
    stops = client.list_stops()
    discovered_lines = (str(lines[0]["id"]),) if lines and "id" in lines[0] else ()
    discovered_stops = (str(stops[0]["id"]),) if stops and "id" in stops[0] else ()
    return DisruptionScopeInput(line_ids=discovered_lines, stop_ids=discovered_stops)


def run_disruption_lifecycle_scenario(
    client: DisruptionSimClient,
    *,
    email: str,
    password: str,
    line_ids: tuple[str, ...] = (),
    stop_ids: tuple[str, ...] = (),
    trip_ids: tuple[str, ...] = (),
    now: datetime | None = None,
    duration_minutes: int = 30,
) -> ScenarioReport:
    """Authenticate as staff and run create -> passenger check -> update -> extend -> close -> history."""
    client.login(email=email, password=password)
    scope = _resolve_scope(client, line_ids=line_ids, stop_ids=stop_ids, trip_ids=trip_ids)

    start_at = now or datetime.now(UTC)
    initial_end = start_at + timedelta(minutes=duration_minutes)
    extended_end = initial_end + timedelta(minutes=30)

    created = client.create_disruption(
        disruption_type="DELAY",
        title="Simulated signal delay",
        description="Automated disruption-sim scenario exercising staff API.",
        delay_minutes=10,
        effective_from=start_at,
        effective_to=initial_end,
        scope=scope,
    )
    disruption_id = str(created["id"])

    passenger_detail = client.get_passenger_disruption(disruption_id)
    passenger_list_active = client.list_passenger_disruptions()
    passenger_visible_while_active = passenger_detail.get("id") == disruption_id and any(
        item.get("id") == disruption_id for item in passenger_list_active
    )

    updated = client.update_disruption(
        disruption_id,
        title="Simulated signal delay (escalated)",
        description="Updated delay duration via staff PATCH endpoint.",
        delay_minutes=20,
    )
    extended = client.extend_disruption(disruption_id, effective_to=extended_end)
    closed = client.close_disruption(disruption_id)

    passenger_list_after_close = client.list_passenger_disruptions()
    passenger_hidden_after_close = all(item.get("id") != disruption_id for item in passenger_list_after_close)

    history = client.get_history(disruption_id)
    return ScenarioReport(
        disruption_id=disruption_id,
        correlation_id=client.correlation_id,
        source=str(created.get("source", SIMULATOR_SOURCE)),
        initial_status=str(created.get("status", "")),
        updated_delay_minutes=updated.get("delayMinutes"),
        extended_to=extended.get("effectiveTo"),
        final_status=str(closed.get("status", "")),
        passenger_visible_while_active=passenger_visible_while_active,
        passenger_hidden_after_close=passenger_hidden_after_close,
        history_actions=[str(entry.get("action", "")) for entry in history],
        history_sources=[str(entry.get("source", "")) for entry in history],
    )
