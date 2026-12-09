"""Unit tests for validation idempotency payload hashing (FR-045, NFR-013, TV-REQ-06, TV-AC-10b)."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from tickets.services import (
    ValidationInput,
    build_validation_idempotency_payload,
    compute_validation_payload_hash,
    hash_canonical_payload,
)

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-013"), pytest.mark.req("FR-045")]


def test_build_validation_idempotency_payload_includes_only_ticket_id() -> None:
    """Validation idempotency payload contains ticketId only, excluding deviceTime and validatorId (TV-REQ-06)."""
    ticket_id = uuid.uuid4()

    payload = build_validation_idempotency_payload(ticket_id)

    assert payload == {"ticketId": str(ticket_id)}
    assert set(payload.keys()) == {"ticketId"}


def test_hash_canonical_payload_is_deterministic_regardless_of_key_order() -> None:
    """Canonical JSON serialization hashes identically regardless of dict insertion order."""
    first = hash_canonical_payload({"ticketId": "abc", "extra": "1"})
    reordered = hash_canonical_payload({"extra": "1", "ticketId": "abc"})

    assert first == reordered
    assert first == hashlib.sha256(b'{"extra":"1","ticketId":"abc"}').hexdigest()


def test_compute_validation_payload_hash_ignores_later_device_time() -> None:
    """A retry with the same ticketId and a later usedAt produces the same idempotency hash (TV-AC-10b)."""
    ticket_id = uuid.uuid4()
    validator_id = uuid.uuid4()
    idempotency_key = uuid.uuid4()
    first_time = datetime(2026, 12, 4, 18, 0, 0, tzinfo=UTC)

    first = ValidationInput(
        ticket_id=ticket_id,
        validator_id=validator_id,
        used_at=first_time,
        idempotency_key=idempotency_key,
    )
    retry = ValidationInput(
        ticket_id=ticket_id,
        validator_id=validator_id,
        used_at=first_time + timedelta(seconds=5),
        idempotency_key=idempotency_key,
    )

    assert compute_validation_payload_hash(first) == compute_validation_payload_hash(retry)


def test_compute_validation_payload_hash_differs_for_different_ticket() -> None:
    """Reusing an Idempotency-Key with a different ticketId produces a different hash (TV-REQ-06)."""
    validator_id = uuid.uuid4()
    idempotency_key = uuid.uuid4()
    used_at = datetime(2026, 12, 4, 18, 0, 0, tzinfo=UTC)

    first = ValidationInput(
        ticket_id=uuid.uuid4(),
        validator_id=validator_id,
        used_at=used_at,
        idempotency_key=idempotency_key,
    )
    other = ValidationInput(
        ticket_id=uuid.uuid4(),
        validator_id=validator_id,
        used_at=used_at,
        idempotency_key=idempotency_key,
    )

    assert compute_validation_payload_hash(first) != compute_validation_payload_hash(other)
