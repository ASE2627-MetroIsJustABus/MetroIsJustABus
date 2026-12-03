from common.errors import DomainError


class TicketNotFound(DomainError):
    """Raised when a requested ticket does not exist or is not owned by the caller."""

    code = "TICKET_NOT_FOUND"
    http_status = 404
    message = "This ticket was not found."


class ValidatorNotFound(DomainError):
    """Raised when a validation request references an unknown validator (FR-040)."""

    code = "VALIDATOR_NOT_FOUND"
    http_status = 404
    message = "This validator was not found."


class ValidatorInactive(DomainError):
    """Raised when a validation request targets an inactive validator (FR-040)."""

    code = "VALIDATOR_INACTIVE"
    http_status = 422
    message = "This validator is inactive."
