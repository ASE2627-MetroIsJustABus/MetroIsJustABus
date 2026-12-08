"""`TicketValidated` v1 (ticket-validation design §3.2, ADR A-03 §2.1).

Semantics: activity event, one per accepted validation, processed once per `eventId`.
Carries no ticket or passenger identifier (D-08, NFR-056) and no inferred line or trip (A-13).
"""

from datetime import datetime
from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class TicketValidatedV1(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)

    TYPE: ClassVar[str] = "TicketValidated"
    VERSION: ClassVar[int] = 1
    ROUTING_KEY: ClassVar[str] = "ticketing.ticket.validated"

    validation_id: UUID
    validator_id: UUID
    stop_id: UUID
    validated_at: datetime
