"""Cross-cutting AMQP configuration validation; no domain logic or secret I/O."""


def require_broker_credentials(user: str, password: str) -> None:
    """Fail before network I/O; never echo a credential in the exception."""
    if not user or user == "guest" or not password:
        raise ValueError("Explicit non-guest broker credentials are required")
