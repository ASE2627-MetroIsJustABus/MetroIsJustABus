from common.errors import DomainError


class InvalidStopDataError(DomainError):
    code = "INVALID_STOP_DATA"
    http_status = 400
    message = "Non-empty stop code and name are required."


class DuplicateStopError(DomainError):
    code = "STOP_ALREADY_EXISTS"
    http_status = 409
    message = "A stop with this code already exists."
