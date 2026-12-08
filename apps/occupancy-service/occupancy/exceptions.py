from common.errors import DomainError
from occupancy.models import MAX_VEHICLE_CAPACITY


class TripOccupancyNotFound(DomainError):
    code = "TRIP_OCCUPANCY_NOT_FOUND"
    http_status = 404
    message = "No occupancy record was found for this trip."


class InvalidCapacityError(DomainError):
    code = "INVALID_CAPACITY"
    http_status = 422
    message = f"Capacity must be an integer between 1 and {MAX_VEHICLE_CAPACITY}, with a valid vehicle type code."


class CoreDependencyUnavailableError(DomainError):
    code = "DEPENDENCY_UNAVAILABLE"
    http_status = 503
    message = "The core schedule service is temporarily unavailable."
