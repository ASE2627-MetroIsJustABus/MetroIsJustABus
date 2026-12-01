from common.errors import DomainError


class InvalidHolidayDataError(DomainError):
    code = "INVALID_HOLIDAY_DATA"
    http_status = 422
    message = "Holiday date and non-empty name are required."


class DuplicateHolidayError(DomainError):
    code = "HOLIDAY_ALREADY_EXISTS"
    http_status = 409
    message = "A holiday entry for this date already exists."


class InvalidScheduleDataError(DomainError):
    code = "INVALID_SCHEDULE_DATA"
    http_status = 422
    message = "Invalid schedule details or validity dates."


class InactiveScheduleLineError(DomainError):
    code = "INACTIVE_SCHEDULE_LINE"
    http_status = 422
    message = "Schedules can only be created or published for active lines."


class ScheduleNotEditableError(DomainError):
    code = "SCHEDULE_NOT_EDITABLE"
    http_status = 409
    message = "Only draft schedules can be modified directly; create a new revision instead."


class SchedulePublishError(DomainError):
    code = "INVALID_SCHEDULE_PUBLISH"
    http_status = 422
    message = "Schedule cannot be published in its current state."


class ScheduleWindowOverlapError(DomainError):
    code = "SCHEDULE_WINDOW_OVERLAP"
    http_status = 409
    message = "Another published schedule already covers part of this validity period."


class InvalidVariantConditionError(DomainError):
    code = "INVALID_VARIANT_CONDITION"
    http_status = 422
    message = "Schedule variant operating condition is invalid."


class DuplicateVariantCodeError(DomainError):
    code = "VARIANT_ALREADY_EXISTS"
    http_status = 409
    message = "A variant with this code already exists in the schedule."


class ScheduleVariantOverlapError(DomainError):
    code = "SCHEDULE_VARIANT_OVERLAP"
    http_status = 422
    message = "Active schedule variants at the same priority tier cannot cover overlapping dates or weekdays."
