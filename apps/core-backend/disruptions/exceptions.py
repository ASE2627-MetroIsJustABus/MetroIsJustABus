from common.errors import DomainError


class InvalidDisruptionDataError(DomainError):
    code = "INVALID_DISRUPTION_DATA"
    http_status = 422


class InvalidDisruptionPeriodError(DomainError):
    code = "INVALID_DISRUPTION_PERIOD"
    http_status = 422


class InvalidDisruptionScopeError(DomainError):
    code = "INVALID_DISRUPTION_SCOPE"
    http_status = 422


class DisruptionNotFoundError(DomainError):
    code = "DISRUPTION_NOT_FOUND"
    http_status = 404


class DisruptionAlreadyClosedError(DomainError):
    code = "DISRUPTION_ALREADY_CLOSED"
    http_status = 409
