"""Account credential, password hashing and session services (NFR-051, FR-020, FR-021)."""

import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta

import structlog
from argon2.exceptions import InvalidHashError
from django.conf import settings
from django.contrib.auth.hashers import check_password, get_hasher, identify_hasher, make_password
from django.db import IntegrityError, transaction
from metro_common.correlation import get_correlation_id
from metro_common.events import PassengerAccountDeletedV1, build_core_event_envelope

from accounts.exceptions import (
    DuplicateAccountError,
    InvalidAccountDataError,
    InvalidCredentialsError,
    InvalidPasswordError,
)
from accounts.models import AccountProfile, AuthSession, RoleAssignment, User
from accounts.selectors import active_role_for_user
from accounts.tokens import issue_access_token
from common.clock import Clock, default_clock
from outbox.services import enqueue

logger = structlog.get_logger(__name__)

_ARGON2ID_PREFIX = "argon2$argon2id$"


def hash_password(raw_password: str) -> str:
    """Hash a raw password with the configured salted Argon2id hasher (NFR-051)."""
    if not raw_password or not raw_password.strip():
        raise InvalidPasswordError()
    encoded = make_password(raw_password)
    if not encoded.startswith(_ARGON2ID_PREFIX):
        raise RuntimeError("Configured password hasher did not produce an Argon2id hash.")
    return encoded


def verify_password(raw_password: str, encoded_hash: str) -> bool:
    """Verify a raw password against a stored salted hash (NFR-051)."""
    if not raw_password or not encoded_hash or not encoded_hash.startswith(_ARGON2ID_PREFIX):
        return False
    return check_password(raw_password, encoded_hash)


def password_needs_rehash(encoded_hash: str) -> bool:
    """Return True if an existing stored hash does not match current Argon2id parameters."""
    if not encoded_hash or not encoded_hash.startswith(_ARGON2ID_PREFIX):
        return True
    preferred = get_hasher()
    try:
        current = identify_hasher(encoded_hash)
    except ValueError:
        return True
    if type(current) is not type(preferred):
        return True
    try:
        return preferred.must_update(encoded_hash)
    except (InvalidHashError, ValueError):
        return True


def create_user_credentials(
    *,
    email: str,
    raw_password: str,
    full_name: str,
    phone: str = "",
    role: str = RoleAssignment.Role.PASSENGER,
    clock: Clock = default_clock,
) -> User:
    """Persist a new user, profile and role assignment using salted Argon2id password storage (NFR-051)."""
    normalized_email = email.strip().lower()
    normalized_name = full_name.strip()
    if not normalized_email or not normalized_name:
        raise InvalidAccountDataError()
    encoded_hash = hash_password(raw_password)
    now = clock.now()

    try:
        with transaction.atomic():
            user = User.objects.create(
                email=normalized_email,
                password_hash=encoded_hash,
                status=User.Status.ACTIVE,
            )
            AccountProfile.objects.create(
                user=user,
                full_name=normalized_name,
                contact_email=normalized_email,
                phone=phone.strip(),
            )
            RoleAssignment.objects.create(
                user=user,
                role=role,
                active=True,
                assigned_at=now,
            )
    except IntegrityError as exc:
        raise DuplicateAccountError() from exc

    logger.info("user_credentials_created", user_id=str(user.id), role=role)
    return user


@dataclass(frozen=True)
class LoginOutcome:
    user: User
    session: AuthSession
    access_token: str
    expires_in: int


def authenticate_user(*, email: str, raw_password: str, clock: Clock = default_clock) -> LoginOutcome:
    """Authenticate an active account and open a revocable JWT session (FR-021)."""
    normalized_email = email.strip().lower()
    if not normalized_email or not raw_password:
        raise InvalidCredentialsError()

    user = User.objects.select_related("profile").filter(email=normalized_email).first()
    if user is None or user.status != User.Status.ACTIVE:
        raise InvalidCredentialsError()
    if not verify_password(raw_password, user.password_hash):
        raise InvalidCredentialsError()

    role = active_role_for_user(user)
    if not role:
        raise InvalidCredentialsError()

    issued_at = clock.now()
    expires_in = int(settings.JWT_ACCESS_TTL_SECONDS)
    expires_at = issued_at + timedelta(seconds=expires_in)

    session = AuthSession.objects.create(
        user=user,
        role=role,
        issued_at=issued_at,
        expires_at=expires_at,
    )
    access_token = issue_access_token(
        user_id=user.id,
        session_id=session.id,
        role=role,
        issued_at=issued_at,
        expires_at=expires_at,
    )
    logger.info("user_session_started", user_id=str(user.id), session_id=str(session.id), role=role)
    return LoginOutcome(user=user, session=session, access_token=access_token, expires_in=expires_in)


def end_session(*, session_id: uuid.UUID, user_id: uuid.UUID, clock: Clock = default_clock) -> None:
    """Revoke an active authentication session so its token can no longer authenticate (FR-021)."""
    revoked = AuthSession.objects.filter(
        id=session_id,
        user_id=user_id,
        revoked_at__isnull=True,
    ).update(revoked_at=clock.now())
    if revoked:
        logger.info("user_session_ended", user_id=str(user_id), session_id=str(session_id))


def update_contact_data(
    *, user_id: uuid.UUID, contact_email: str | None = None, phone: str | None = None
) -> AccountProfile:
    """Change only the contact data used for notifications (FR-022); identity stays as registered (A-14)."""
    with transaction.atomic():
        profile = AccountProfile.objects.select_for_update().select_related("user").get(user_id=user_id)
        fields = []
        if contact_email is not None:
            profile.contact_email = contact_email
            fields.append("contact_email")
        if phone is not None:
            profile.phone = phone
            fields.append("phone")
        profile.save(update_fields=[*fields, "updated_at"])
    return profile


DELETED_EMAIL_DOMAIN = "account-deleted.invalid"


def delete_passenger_account(*, user_id: uuid.UUID, raw_password: str, clock: Clock = default_clock) -> None:
    """Delete the caller's own passenger account after confirming the password (FR-023, NFR-056, A-09).

    One transaction: revoke every open session and the role, disable the user, replace the login email and the
    password hash, delete the profile (full name, contact email, phone), and enqueue PassengerAccountDeleted v1 with
    only passengerId and deletedAt. The user row and id stay as the reference that retained history needs (A-09).
    """
    with transaction.atomic():
        user = User.objects.select_for_update().filter(id=user_id, status=User.Status.ACTIVE).first()
        if user is None or not verify_password(raw_password, user.password_hash):
            raise InvalidCredentialsError()
        now = clock.now()
        AuthSession.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)
        RoleAssignment.objects.filter(user=user, active=True).update(active=False, revoked_at=now)
        AccountProfile.objects.filter(user=user).delete()
        user.email = f"deleted-{user.id}@{DELETED_EMAIL_DOMAIN}"
        user.password_hash = hash_password(secrets.token_urlsafe(32))  # unknown to anyone; the old hash is gone
        user.status = User.Status.DISABLED
        user.save(update_fields=["email", "password_hash", "status", "updated_at"])
        payload = PassengerAccountDeletedV1(passenger_id=user.id, deleted_at=now)
        enqueue(
            envelope=build_core_event_envelope(
                payload,
                event_key=f"{payload.TYPE}:{user.id}",
                occurred_at=now,
                correlation_id=get_correlation_id() or "",
            ),
            routing_key=payload.ROUTING_KEY,
        )
    logger.info("passenger_account_deleted", user_id=str(user_id))
