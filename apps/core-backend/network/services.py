"""Staff network maintenance services (FR-070, FR-101, FR-103)."""

from django.db import IntegrityError, transaction

from network.exceptions import DuplicateStopError, InvalidStopDataError
from network.models import Stop


def _normalize_required_text(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise InvalidStopDataError()
    return stripped


def create_stop(*, code: str, name: str) -> Stop:
    """Create and persist a new active stop (FR-070)."""
    normalized_code = _normalize_required_text(code)
    normalized_name = _normalize_required_text(name)

    try:
        with transaction.atomic():
            return Stop.objects.create(
                code=normalized_code,
                name=normalized_name,
                status=Stop.Status.ACTIVE,
            )
    except IntegrityError as exc:
        raise DuplicateStopError() from exc


def update_stop(stop: Stop, *, code: str | None = None, name: str | None = None) -> Stop:
    """Update stop details and bump version when any field changes (FR-070)."""
    changed_fields: list[str] = []

    if code is not None:
        normalized_code = _normalize_required_text(code)
        if normalized_code != stop.code:
            stop.code = normalized_code
            changed_fields.append("code")

    if name is not None:
        normalized_name = _normalize_required_text(name)
        if normalized_name != stop.name:
            stop.name = normalized_name
            changed_fields.append("name")

    if not changed_fields:
        return stop

    stop.version += 1
    changed_fields.extend(["version", "updated_at"])

    try:
        with transaction.atomic():
            stop.save(update_fields=changed_fields)
    except IntegrityError as exc:
        raise DuplicateStopError() from exc

    return stop


def deactivate_stop(stop: Stop) -> Stop:
    """Soft-deactivate a stop while preserving historical references (FR-070, FR-103)."""
    if stop.status == Stop.Status.INACTIVE:
        return stop

    stop.status = Stop.Status.INACTIVE
    stop.version += 1
    stop.save(update_fields=["status", "version", "updated_at"])
    return stop
