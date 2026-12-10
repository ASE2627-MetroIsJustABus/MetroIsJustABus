"""The only place that reads the environment for core-backend (conventions.md: configuration)."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def read_secret(path: Path | None, default: str = "") -> str:
    if path and path.exists():
        return path.read_text(encoding="utf-8").strip()
    return default


class Env(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore",
        env_file=(".env", ".env.test"),
        env_file_encoding="utf-8",
    )

    secret_key_file: Path | None = None
    debug: bool = False
    data01_target: str = ""
    data01_password_file: Path | None = None
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "core-backend"]

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "test_core"
    postgres_user: str = "postgres"
    postgres_password_file: Path | None = None
    postgres_connect_timeout_seconds: int = 5  # bounds start-up and readiness waits (NFR-012)

    jwt_private_key_file: Path | None = None
    jwt_public_key_file: Path | None = None
    jwt_issuer: str | None = None
    jwt_access_ttl_seconds: int = 3600
    jwt_key_id: str = "core-rs256-v1"
    operating_timezone: str = "Europe/Lisbon"

    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = ""
    rabbitmq_vhost: str = "/"
    rabbitmq_password_file: Path | None = None
    # RabbitMQ connection bounds (NFR-012, .ai/sdd/specs/call-timeouts/design.md)
    rabbitmq_socket_timeout_seconds: float = 5.0
    rabbitmq_stack_timeout_seconds: float = 10.0
    rabbitmq_connection_attempts: int = 3
    rabbitmq_retry_delay_seconds: float = 2.0
    rabbitmq_heartbeat_seconds: int = 60
    rabbitmq_blocked_connection_timeout_seconds: float = 300.0

    prometheus_multiproc_dir: Path | None = None  # NFR-071, set in the Dockerfile

    # NFR-094 build identity, baked into the image by CI (Dockerfile ARG -> ENV); empty outside CI, reported "unknown".
    git_sha: str = ""
    build_run_id: str = ""
    build_time: str = ""
    image_ref: str = ""


env = Env()  # type: ignore[call-arg]  # values come from the environment, validated at startup
