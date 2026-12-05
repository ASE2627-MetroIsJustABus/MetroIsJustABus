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


class ValidationIdempotencyKeyInvalid(DomainError):
    """Raised when an Idempotency-Key header on a validation request is not a valid UUID (FR-045)."""

    code = "IDEMPOTENCY_KEY_INVALID"
    http_status = 400
    message = "The Idempotency-Key header must contain a valid UUID."


class ValidationIdempotencyKeyReused(DomainError):
    """Raised when an Idempotency-Key is reused with a different validation payload (FR-045)."""

    code = "IDEMPOTENCY_KEY_REUSED"
    http_status = 409
    message = "This Idempotency-Key was already used for a different validation request."


class InvalidTicketTransition(DomainError):
    """Raised when a ticket lifecycle state transition is not permitted (FR-035)."""

    code = "INVALID_TICKET_TRANSITION"
    http_status = 409
    message = "This ticket state transition is not allowed."

    def __init__(self, *, from_status: str | None = None, to_status: str | None = None) -> None:
        """Store the rejected source and target statuses for diagnostics and testing."""
        self.from_status = from_status
        self.to_status = to_status
        self.detail = {"fromStatus": from_status, "toStatus": to_status}
        super().__init__(self.message)
