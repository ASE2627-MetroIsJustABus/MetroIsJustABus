"""Core-backend domain event v1 models (FR-064, FR-093, conventions.md)."""

from datetime import date, datetime
from typing import ClassVar
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from metro_common.events.envelope import EventEnvelope

CORE_PRODUCER = "core-backend"
CORE_EVENT_NAMESPACE = UUID("3d6e1d7a-7d98-4b7b-9d9b-7f83f96e4c11")


class _CoreEventPayload(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)

    TYPE: ClassVar[str]
    VERSION: ClassVar[int] = 1
    ROUTING_KEY: ClassVar[str]


class DisruptionEventV1(_CoreEventPayload):
    """Shared payload schema for disruption lifecycle events (FR-064)."""

    change_type: str = "DISRUPTION"
    disruption_id: UUID
    disruption_type: str
    action: str
    status: str
    version: int
    title: str
    description: str = ""
    delay_minutes: int | None = None
    effective_from: datetime
    effective_to: datetime | None = None
    closed_at: datetime | None = None
    source: str
    entity_type: str
    entity_id: str
    line_id: str = ""
    line_ids: list[str] = Field(default_factory=list)
    stop_ids: list[str] = Field(default_factory=list)
    trip_ids: list[str] = Field(default_factory=list)
    related_entities: list[tuple[str, str]] = Field(default_factory=list)


class DisruptionCreatedV1(DisruptionEventV1):
    TYPE: ClassVar[str] = "DisruptionCreated"
    ROUTING_KEY: ClassVar[str] = "core.disruption.created"


class DisruptionUpdatedV1(DisruptionEventV1):
    TYPE: ClassVar[str] = "DisruptionUpdated"
    ROUTING_KEY: ClassVar[str] = "core.disruption.updated"


class DisruptionClosedV1(DisruptionEventV1):
    TYPE: ClassVar[str] = "DisruptionClosed"
    ROUTING_KEY: ClassVar[str] = "core.disruption.closed"


class TripEventV1(_CoreEventPayload):
    """Shared payload schema for trip operational state changes (FR-064)."""

    change_type: str = "DELAY"
    entity_type: str = "TRIP"
    entity_id: str
    trip_id: UUID
    public_identifier: str = ""
    disruption_id: UUID
    disruption_version: int
    operational_status: str
    delay_minutes: int | None = None
    effective_from: datetime
    effective_to: datetime | None = None
    title: str
    description: str = ""
    line_id: str = ""
    stop_ids: list[str] = Field(default_factory=list)
    related_entities: list[tuple[str, str]] = Field(default_factory=list)


class TripDelayedV1(TripEventV1):
    TYPE: ClassVar[str] = "TripDelayed"
    ROUTING_KEY: ClassVar[str] = "core.trip.delayed"


class TripCancelledV1(TripEventV1):
    TYPE: ClassVar[str] = "TripCancelled"
    ROUTING_KEY: ClassVar[str] = "core.trip.cancelled"


class TripDivertedV1(TripEventV1):
    TYPE: ClassVar[str] = "TripDiverted"
    ROUTING_KEY: ClassVar[str] = "core.trip.diverted"


class TripRestoredV1(TripEventV1):
    TYPE: ClassVar[str] = "TripRestored"
    ROUTING_KEY: ClassVar[str] = "core.trip.restored"


class ScheduleChangedV1(_CoreEventPayload):
    """Published/retired schedule revision affecting subscribed line, stops, and trips (FR-064)."""

    TYPE: ClassVar[str] = "ScheduleChanged"
    ROUTING_KEY: ClassVar[str] = "core.schedule.changed"

    change_type: str = "SCHEDULE_CHANGE"
    entity_type: str = "LINE"
    entity_id: str
    schedule_id: UUID
    action: str
    status: str
    revision: int
    version: int
    valid_from: date | None = None
    valid_to: date | None = None
    title: str
    description: str = ""
    line_id: str
    stop_ids: list[str] = Field(default_factory=list)
    trip_ids: list[str] = Field(default_factory=list)
    related_entities: list[tuple[str, str]] = Field(default_factory=list)


class NetworkChangedV1(_CoreEventPayload):
    """Published line, stop, or route-pattern change affecting passenger-used entities (FR-069)."""

    TYPE: ClassVar[str] = "NetworkChanged"
    ROUTING_KEY: ClassVar[str] = "core.network.changed"

    change_type: str = "SCHEDULE_CHANGE"
    entity_type: str
    entity_id: str
    action: str
    status: str
    version: int
    title: str
    description: str = ""
    line_id: str = ""
    line_ids: list[str] = Field(default_factory=list)
    stop_ids: list[str] = Field(default_factory=list)
    trip_ids: list[str] = Field(default_factory=list)
    related_entities: list[tuple[str, str]] = Field(default_factory=list)


class PassengerAccountDeletedV1(_CoreEventPayload):
    """A passenger deleted their own account (FR-023, NFR-056, A-09).

    Carries only the pseudonymous passenger id and the deletion time: no name, email or phone. Consumers end what they
    hold for that passenger and stop delivering to it; retained history keeps the id as its reference.
    """

    TYPE: ClassVar[str] = "PassengerAccountDeleted"
    ROUTING_KEY: ClassVar[str] = "core.account.deleted"

    passenger_id: UUID
    deleted_at: datetime


def build_core_event_envelope(
    payload: _CoreEventPayload,
    *,
    event_key: str,
    occurred_at: datetime,
    correlation_id: str,
) -> EventEnvelope:
    """Wrap a typed core-backend payload in a standard EventEnvelope with a deterministic eventId."""
    return EventEnvelope(
        event_id=uuid5(CORE_EVENT_NAMESPACE, event_key),
        type=payload.TYPE,
        version=payload.VERSION,
        producer=CORE_PRODUCER,
        occurred_at=occurred_at,
        correlation_id=correlation_id,
        payload=payload.model_dump(mode="json", by_alias=True),
    )
