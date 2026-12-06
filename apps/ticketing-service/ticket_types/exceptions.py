"""Domain exceptions for staff ticket-type management (FR-080)."""

from common.errors import DomainError


class TicketTypeNotFound(DomainError):
    """Raised when a requested ticket type does not exist (FR-080)."""

    code = "TICKET_TYPE_NOT_FOUND"
    http_status = 404
    message = "This ticket type was not found."


class TicketTypeCodeConflict(DomainError):
    """Raised when creating a ticket type with a code that already exists (FR-080)."""

    code = "TICKET_TYPE_CODE_CONFLICT"
    http_status = 409
    message = "A ticket type with this code already exists."


class InvalidTicketTypeData(DomainError):
    """Raised when ticket-type price, currency, code, or validity terms are invalid (FR-080)."""

    code = "INVALID_TICKET_TYPE_DATA"
    http_status = 422
    message = "The ticket type configuration is not valid."

    def __init__(self, message: str | None = None) -> None:
        """Optionally override the default validation failure message."""
        if message is not None:
            self.message = message
        super().__init__(self.message)
