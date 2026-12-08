"""Event envelope parser and dispatcher for occupancy-service (FR-051, FR-055, NFR-014, NFR-022)."""

import json
import uuid
from datetime import datetime, time, timedelta
from typing import Any  # Any: heterogeneous AMQP JSON payloads and status summary dicts
from zoneinfo import ZoneInfo

import structlog
from django.conf import settings
from django.db import IntegrityError, transaction
from metro_common.correlation import reset_correlation_id, set_correlation_id
from metro_common.events import (
    EventEnvelope,
    ScheduleChangedV1,
    TicketValidatedV1,
    TripCancelledV1,
    TripDelayedV1,
    TripDivertedV1,
    TripEventV1,
    TripRestoredV1,
)

from common.clock import Clock, default_clock
from occupancy import services
from occupancy.clients import CoreScheduleClient
from occupancy.exceptions import CoreDependencyUnavailableError
from occupancy.models import InboxEvent, OperationalStatus, TripScheduleProjection, TripStopProjection

logger = structlog.get_logger(__name__)

_TRIP_EVENT_MODELS: dict[str, type[TripEventV1]] = {
    TripCancelledV1.TYPE: TripCancelledV1,
    TripDelayedV1.TYPE: TripDelayedV1,
    TripDivertedV1.TYPE: TripDivertedV1,
    TripRestoredV1.TYPE: TripRestoredV1,
}


class PoisonEventError(ValueError):
    """Raised when an incoming message cannot be parsed or fails required envelope/payload validation."""


def handle_event_message(
    raw_body: bytes | str,
    *,
    clock: Clock = default_clock,
    core_client: CoreScheduleClient | None = None,
) -> dict[str, Any]:
    """Parse an AMQP JSON message and dispatch TicketValidated, ScheduleChanged, or Trip* events."""
    try:
        parsed = json.loads(raw_body.decode("utf-8") if isinstance(raw_body, bytes) else raw_body)
        envelope = EventEnvelope.model_validate(parsed)
    except Exception as exc:
        raise PoisonEventError(f"Malformed event envelope: {exc}") from exc

    correlation_id = envelope.correlation_id or str(uuid.uuid4())
    token = set_correlation_id(correlation_id)
    structlog.contextvars.bind_contextvars(correlation_id=correlation_id, event_id=str(envelope.event_id))
    try:
        if envelope.type == TicketValidatedV1.TYPE:
            if envelope.version != TicketValidatedV1.VERSION:
                raise PoisonEventError(f"Unsupported TicketValidated version: {envelope.version}")
            try:
                payload = TicketValidatedV1.model_validate(envelope.payload)
            except Exception as exc:
                raise PoisonEventError(f"Invalid TicketValidated payload: {exc}") from exc

            result = services.attribute_boarding_event(
                services.BoardingEventInput(
                    event_id=envelope.event_id,
                    stop_id=payload.stop_id,
                    validated_at=payload.validated_at,
                    correlation_id=correlation_id,
                    event_type=envelope.type,
                ),
                clock=clock,
            )
            status = "DUPLICATE" if result.duplicate else "PROCESSED"
            logger.info(
                "occupancy_boarding_event_handled",
                status=status,
                attributed=result.attributed,
                allocation_mode=result.allocation_mode,
            )
            return {
                "status": status,
                "eventId": str(envelope.event_id),
                "attributed": result.attributed,
                "allocationMode": result.allocation_mode,
            }

        if envelope.type in _TRIP_EVENT_MODELS:
            return _handle_trip_operational_event(
                envelope,
                model_cls=_TRIP_EVENT_MODELS[envelope.type],
                correlation_id=correlation_id,
                clock=clock,
            )

        if envelope.type == ScheduleChangedV1.TYPE:
            return _handle_schedule_changed_event(
                envelope,
                correlation_id=correlation_id,
                clock=clock,
                core_client=core_client,
            )

        logger.info("occupancy_event_ignored", event_type=envelope.type)
        return {"status": "IGNORED", "eventId": str(envelope.event_id)}
    finally:
        structlog.contextvars.unbind_contextvars("correlation_id", "event_id")
        reset_correlation_id(token)


def _projection_operating_window(proj: TripScheduleProjection) -> tuple[datetime, datetime]:
    """Return the UTC operating window [start, end] for a dated TripScheduleProjection."""
    stops = list(proj.stop_projections.all())
    if stops:
        start = min(s.scheduled_departure_at for s in stops)
        end = max(s.scheduled_departure_at for s in stops)
        return start, end
    tz = ZoneInfo(str(getattr(settings, "OPERATING_TIMEZONE", "Europe/Lisbon")))
    day_start = datetime.combine(proj.service_date, time.min, tzinfo=tz)
    day_end = datetime.combine(proj.service_date + timedelta(days=1), time.min, tzinfo=tz)
    return day_start, day_end


def _disruption_overlaps_projection(
    proj: TripScheduleProjection,
    *,
    effective_from: datetime,
    effective_to: datetime | None,
) -> bool:
    """Match core-backend half-open [effective_from, effective_to) overlap against the trip's dated window."""
    win_start, win_end = _projection_operating_window(proj)
    if effective_to is not None and effective_to <= win_start:
        return False
    if win_end > win_start:
        return effective_from < win_end
    return effective_from <= win_end


def _is_stale_trip_event(
    proj: TripScheduleProjection,
    *,
    disruption_id: uuid.UUID,
    disruption_version: int,
    occurred_at: datetime,
) -> bool:
    """Reject out-of-order older state updates without rejecting newer revisions (NFR-014)."""
    if proj.disruption_id == disruption_id:
        return disruption_version < proj.disruption_version
    if proj.status_updated_at is not None and occurred_at < proj.status_updated_at:
        return True
    return False


def _handle_trip_operational_event(
    envelope: EventEnvelope,
    *,
    model_cls: type[TripEventV1],
    correlation_id: str,
    clock: Clock,
) -> dict[str, Any]:
    if envelope.version != model_cls.VERSION:
        raise PoisonEventError(f"Unsupported {envelope.type} version: {envelope.version}")
    try:
        payload = model_cls.model_validate(envelope.payload)
    except Exception as exc:
        raise PoisonEventError(f"Invalid {envelope.type} payload: {exc}") from exc

    if InboxEvent.objects.filter(event_id=envelope.event_id).exists():
        return {"status": "DUPLICATE", "eventId": str(envelope.event_id)}

    now: datetime = clock.now()
    try:
        with transaction.atomic():
            if InboxEvent.objects.filter(event_id=envelope.event_id).exists():
                return {"status": "DUPLICATE", "eventId": str(envelope.event_id)}

            InboxEvent.objects.create(
                event_id=envelope.event_id,
                event_type=envelope.type,
                occurred_at=envelope.occurred_at,
                processed_at=now,
                correlation_id=correlation_id,
            )

            projections = list(
                TripScheduleProjection.objects.select_for_update()
                .prefetch_related("stop_projections")
                .filter(trip_id=payload.trip_id)
                .order_by("service_date")
            )
            if not projections:
                return {"status": "PROCESSED", "eventId": str(envelope.event_id), "applied": False}

            delay_minutes = (
                int(payload.delay_minutes)
                if payload.operational_status == OperationalStatus.DELAYED and payload.delay_minutes
                else None
            )
            applied_any = False
            for proj in projections:
                if not _disruption_overlaps_projection(
                    proj,
                    effective_from=payload.effective_from,
                    effective_to=payload.effective_to,
                ):
                    continue

                if _is_stale_trip_event(
                    proj,
                    disruption_id=payload.disruption_id,
                    disruption_version=payload.disruption_version,
                    occurred_at=envelope.occurred_at,
                ):
                    continue

                proj.operational_status = payload.operational_status
                proj.delay_minutes = delay_minutes
                proj.disruption_id = payload.disruption_id
                proj.disruption_version = payload.disruption_version
                proj.status_updated_at = envelope.occurred_at
                proj.last_synced_at = now
                proj.save(
                    update_fields=[
                        "operational_status",
                        "delay_minutes",
                        "disruption_id",
                        "disruption_version",
                        "status_updated_at",
                        "last_synced_at",
                        "updated_at",
                    ]
                )

                stop_rows = list(TripStopProjection.objects.select_for_update().filter(trip=proj))
                for stop_row in stop_rows:
                    stop_row.effective_departure_at = (
                        stop_row.scheduled_departure_at + timedelta(minutes=delay_minutes)
                        if delay_minutes is not None
                        else stop_row.scheduled_departure_at
                    )
                if stop_rows:
                    TripStopProjection.objects.bulk_update(stop_rows, ["effective_departure_at", "updated_at"])

                services.recalculate_trip_occupancy_estimate(proj.trip_id, proj.service_date, clock=clock)
                applied_any = True

            return {"status": "PROCESSED", "eventId": str(envelope.event_id), "applied": applied_any}
    except IntegrityError:
        if InboxEvent.objects.filter(event_id=envelope.event_id).exists():
            return {"status": "DUPLICATE", "eventId": str(envelope.event_id)}
        raise


def _handle_schedule_changed_event(
    envelope: EventEnvelope,
    *,
    correlation_id: str,
    clock: Clock,
    core_client: CoreScheduleClient | None = None,
) -> dict[str, Any]:
    if envelope.version != ScheduleChangedV1.VERSION:
        raise PoisonEventError(f"Unsupported ScheduleChanged version: {envelope.version}")
    try:
        payload = ScheduleChangedV1.model_validate(envelope.payload)
        line_uuid = uuid.UUID(str(payload.line_id))
    except Exception as exc:
        raise PoisonEventError(f"Invalid ScheduleChanged payload: {exc}") from exc

    if InboxEvent.objects.filter(event_id=envelope.event_id).exists():
        return {"status": "DUPLICATE", "eventId": str(envelope.event_id)}

    now = clock.now()
    # Fetch outside the DB lock first if possible; mark projections stale if core-backend is temporarily down.
    owns_client = core_client is None
    active_client = core_client or CoreScheduleClient()
    target_date = services.operating_today(now)
    core_trips = None
    core_failed = False
    try:
        core_trips = active_client.fetch_line_trips(line_uuid, service_date=target_date)
    except CoreDependencyUnavailableError:
        core_failed = True
    finally:
        if owns_client:
            active_client.close()

    try:
        with transaction.atomic():
            if InboxEvent.objects.filter(event_id=envelope.event_id).exists():
                return {"status": "DUPLICATE", "eventId": str(envelope.event_id)}

            InboxEvent.objects.create(
                event_id=envelope.event_id,
                event_type=envelope.type,
                occurred_at=envelope.occurred_at,
                processed_at=now,
                correlation_id=correlation_id,
            )

            if core_failed:
                stale_projs = list(
                    TripScheduleProjection.objects.select_for_update().filter(
                        line_id=line_uuid,
                        service_date=target_date,
                    )
                )
                for proj in stale_projs:
                    proj.is_stale = True
                    proj.save(update_fields=["is_stale", "updated_at"])
                    services.recalculate_trip_occupancy_estimate(proj.trip_id, proj.service_date, clock=clock)
                return {"status": "PROCESSED", "eventId": str(envelope.event_id), "synced": False}

            active_trip_ids: set[uuid.UUID] = set()
            if core_trips:
                for trip_payload in core_trips:
                    active_trip_ids.add(trip_payload.trip_id)
                    services.sync_trip_projection(
                        services._trip_input_from_core_payload(trip_payload),
                        clock=clock,
                    )

            retired = list(
                TripScheduleProjection.objects.select_for_update()
                .filter(line_id=line_uuid, service_date=target_date)
                .exclude(trip_id__in=active_trip_ids)
            )
            for proj in retired:
                proj.operational_status = OperationalStatus.CANCELLED
                proj.is_stale = False
                proj.last_synced_at = now
                proj.save(update_fields=["operational_status", "is_stale", "last_synced_at", "updated_at"])
                services.recalculate_trip_occupancy_estimate(proj.trip_id, proj.service_date, clock=clock)

            return {"status": "PROCESSED", "eventId": str(envelope.event_id), "synced": True}
    except IntegrityError:
        if InboxEvent.objects.filter(event_id=envelope.event_id).exists():
            return {"status": "DUPLICATE", "eventId": str(envelope.event_id)}
        raise
