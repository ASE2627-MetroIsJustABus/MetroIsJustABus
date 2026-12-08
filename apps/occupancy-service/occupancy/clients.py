"""HTTP client for ingesting published lines and dated schedule projections from core-backend (FR-050, NFR-012)."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any  # Any: decoded JSON response payloads from core-backend REST API
from urllib.parse import parse_qs, urlparse

import httpx
from django.conf import settings

from common.http import ServiceHttpClient
from occupancy.exceptions import CoreDependencyUnavailableError


@dataclass(frozen=True)
class CoreStopTimePayload:
    stop_id: uuid.UUID
    position: int
    scheduled_departure_at: datetime
    effective_departure_at: datetime


@dataclass(frozen=True)
class CoreTripPayload:
    trip_id: uuid.UUID
    line_id: uuid.UUID
    line_code: str
    route_pattern_id: uuid.UUID | None
    service_date: date
    public_identifier: str
    operational_status: str
    delay_minutes: int | None
    version: int
    stops: tuple[CoreStopTimePayload, ...]


class CoreScheduleClient:
    """Fetches active lines and disruption-adjusted dated trip timetables from core-backend."""

    def __init__(self, http_client: ServiceHttpClient | None = None) -> None:
        self._owns_client = http_client is None
        self._http = http_client or ServiceHttpClient(
            base_url=str(settings.CORE_BACKEND_URL),
            service_token=str(getattr(settings, "CORE_SERVICE_TOKEN", "")),
        )

    def close(self) -> None:
        if self._owns_client:
            self._http.close()

    def fetch_active_line_ids(self) -> list[uuid.UUID]:
        """List all active line UUIDs across cursor-paginated /api/core/v1/lines pages."""
        line_ids: list[uuid.UUID] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        while True:
            params = {"limit": "200"}
            if cursor:
                params["cursor"] = cursor
            try:
                response = self._http.get_json("/api/core/v1/lines", params=params)
            except httpx.HTTPError as exc:
                raise CoreDependencyUnavailableError() from exc

            if response.status_code != 200:
                raise CoreDependencyUnavailableError()

            try:
                body: Any = response.json()
                results: list[dict[str, Any]] = (
                    body["results"] if isinstance(body, dict) and "results" in body else body
                )
                if not isinstance(results, list):
                    raise CoreDependencyUnavailableError()
                for item in results:
                    line_ids.append(uuid.UUID(str(item["id"])))
                next_url = body.get("next") if isinstance(body, dict) else None
            except (KeyError, TypeError, ValueError) as exc:
                raise CoreDependencyUnavailableError() from exc

            if not next_url or not isinstance(next_url, str):
                break
            parsed_cursor = parse_qs(urlparse(next_url).query).get("cursor", [None])[0]
            if not parsed_cursor or parsed_cursor in seen_cursors:
                break
            seen_cursors.add(parsed_cursor)
            cursor = parsed_cursor
        return line_ids

    def fetch_line_trips(self, line_id: uuid.UUID, *, service_date: date) -> list[CoreTripPayload] | None:
        """Fetch dated trips for one line from /api/core/v1/lines/{line_id}/schedule?serviceDate=..."""
        try:
            response = self._http.get_json(
                f"/api/core/v1/lines/{line_id}/schedule",
                params={"serviceDate": service_date.isoformat()},
            )
        except httpx.HTTPError as exc:
            raise CoreDependencyUnavailableError() from exc

        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise CoreDependencyUnavailableError()

        try:
            body: dict[str, Any] = response.json()
            resolved_line_id = uuid.UUID(str(body["lineId"]))
            line_code = str(body.get("lineCode") or "")
            resolved_date = date.fromisoformat(str(body["serviceDate"]))
            schedule_meta = body.get("schedule")
            schedule_version = int(schedule_meta["version"]) if isinstance(schedule_meta, dict) else 1

            trips: list[CoreTripPayload] = []
            for raw_trip in body.get("trips", []):
                stops: list[CoreStopTimePayload] = []
                for raw_stop in raw_trip.get("stopTimes", []):
                    sched_dep = datetime.fromisoformat(str(raw_stop["scheduledDepartureAt"]))
                    raw_exp_dep = raw_stop.get("expectedDepartureAt")
                    eff_dep = datetime.fromisoformat(str(raw_exp_dep)) if raw_exp_dep else sched_dep
                    stops.append(
                        CoreStopTimePayload(
                            stop_id=uuid.UUID(str(raw_stop["stopId"])),
                            position=int(raw_stop["position"]),
                            scheduled_departure_at=sched_dep,
                            effective_departure_at=eff_dep,
                        )
                    )
                pattern_raw = raw_trip.get("patternId")
                delay_raw = raw_trip.get("delayMinutes")
                trips.append(
                    CoreTripPayload(
                        trip_id=uuid.UUID(str(raw_trip["id"])),
                        line_id=resolved_line_id,
                        line_code=line_code,
                        route_pattern_id=uuid.UUID(str(pattern_raw)) if pattern_raw else None,
                        service_date=resolved_date,
                        public_identifier=str(raw_trip.get("publicIdentifier") or ""),
                        operational_status=str(raw_trip.get("operationalStatus") or "ON_TIME"),
                        delay_minutes=int(delay_raw) if delay_raw is not None else None,
                        version=max(1, schedule_version),
                        stops=tuple(stops),
                    )
                )
            return trips
        except (KeyError, TypeError, ValueError) as exc:
            raise CoreDependencyUnavailableError() from exc
