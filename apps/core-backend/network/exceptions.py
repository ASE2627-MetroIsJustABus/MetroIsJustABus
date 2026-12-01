from common.errors import DomainError


class InvalidStopDataError(DomainError):
    code = "INVALID_STOP_DATA"
    http_status = 400
    message = "Non-empty stop code and name are required."


class DuplicateStopError(DomainError):
    code = "STOP_ALREADY_EXISTS"
    http_status = 409
    message = "A stop with this code already exists."


class InvalidLineDataError(DomainError):
    code = "INVALID_LINE_DATA"
    http_status = 400
    message = "Non-empty line code and name are required."


class DuplicateLineError(DomainError):
    code = "LINE_ALREADY_EXISTS"
    http_status = 409
    message = "A line with this code already exists."


class InvalidPatternDataError(DomainError):
    code = "INVALID_PATTERN_DATA"
    http_status = 400
    message = "Direction label and a non-empty list of stops are required."


class InvalidStopReferenceError(DomainError):
    code = "INVALID_STOP_REFERENCE"
    http_status = 400
    message = "One or more referenced stops do not exist or are inactive."
