from typing import Any  # Any: DRF validated data

from rest_framework import serializers

from accounts.models import RoleAssignment, User

# DRF serializers are not generic at runtime, hence the type-arg ignores below.


class RegisterRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(min_length=8, max_length=128, write_only=True, trim_whitespace=False)
    fullName = serializers.CharField(max_length=200)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")

    def validate_fullName(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError("Full name must not be blank.")
        return stripped

    def validate_password(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("Password must not be blank.")
        return value


class PassengerAccountResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    email = serializers.EmailField()
    fullName = serializers.CharField()
    contactEmail = serializers.EmailField()
    phone = serializers.CharField()
    role = serializers.ChoiceField(choices=RoleAssignment.Role.choices)
    status = serializers.ChoiceField(choices=User.Status.choices)
    createdAt = serializers.DateTimeField()


class LoginRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(min_length=1, max_length=128, write_only=True, trim_whitespace=False)


class LoginResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    accessToken = serializers.CharField()
    tokenType = serializers.ChoiceField(choices=["Bearer"])
    expiresIn = serializers.IntegerField()
    sessionId = serializers.UUIDField()
    issuedAt = serializers.DateTimeField()
    expiresAt = serializers.DateTimeField()
    user = PassengerAccountResponseSerializer()


class SessionResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    sessionId = serializers.UUIDField()
    role = serializers.ChoiceField(choices=RoleAssignment.Role.choices)
    issuedAt = serializers.DateTimeField()
    expiresAt = serializers.DateTimeField()
    user = PassengerAccountResponseSerializer()


class JWKSerializer(serializers.Serializer):  # type: ignore[type-arg]
    kty = serializers.CharField()
    use = serializers.CharField()
    alg = serializers.CharField()
    kid = serializers.CharField()
    n = serializers.CharField()
    e = serializers.CharField()


class JWKSResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    keys = JWKSerializer(many=True)


# FR-022 / A-14: the passenger's own profile. Identity (id, login email, full name) is read-only; only the contact
# data used for notifications can be changed.
class ProfileResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField(read_only=True)
    email = serializers.EmailField(read_only=True, help_text="Login email; read-only (A-14).")
    fullName = serializers.CharField(read_only=True, help_text="Read-only after registration (A-14).")
    contactEmail = serializers.EmailField(help_text="Where email notifications go; editable.")
    phone = serializers.CharField(help_text="Optional contact phone; editable.")


PROTECTED_PROFILE_FIELDS = ("id", "email", "fullName", "role", "status")


class ProfileUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    contactEmail = serializers.EmailField(max_length=254, required=False)
    phone = serializers.RegexField(
        regex=r"^[0-9 +().-]*$",
        max_length=32,
        required=False,
        allow_blank=True,
        help_text="Up to 32 characters: digits, spaces and + - ( ) . (may be blank).",
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        # Identity fields and anything unknown are refused explicitly, never silently ignored (A-14 §2.3).
        extra = sorted(set(self.initial_data) - {"contactEmail", "phone"})
        if extra:
            protected = [key for key in extra if key in PROTECTED_PROFILE_FIELDS]
            raise serializers.ValidationError(
                {
                    key: "This field cannot be changed here (A-14)." if key in protected else "Unknown field."
                    for key in extra
                }
            )
        if not attrs:
            raise serializers.ValidationError("Give contactEmail, phone or both.")
        return attrs


class AccountDeleteRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """Confirms an account deletion with the current password (FR-023)."""

    password = serializers.CharField(max_length=256, trim_whitespace=False, write_only=True)
