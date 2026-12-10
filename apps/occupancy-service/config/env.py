"""The only place that reads the environment for occupancy-service (conventions.md: configuration)."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def read_secret(path: Path | None, default: str = "") -> str:
    if path and path.exists():
        return path.read_text(encoding="utf-8").strip()
    return default


class Env(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    secret_key_file: Path | None = None
    debug: bool = False
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "occupancy-service"]
    operating_timezone: str = "Europe/Lisbon"

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "test_occupancy"
    postgres_user: str = "postgres"
    postgres_password_file: Path | None = None

    jwt_public_key_file: Path | None = None
    jwt_issuer: str | None = None

    # Core-backend schedule projection ingestion settings
    core_backend_url: str = "http://localhost:8001"
    core_service_token_file: Path | None = None

    # RabbitMQ settings
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "guest"
    rabbitmq_password_file: Path | None = None

    # A-03 occupancy attribution & staleness defaults
    attribution_window_minutes: int = 60
    projection_stale_after_minutes: int = 60
    occupancy_rule_version: str = "a03-v1"

    # NFR-094 build identity, baked into the image by CI (Dockerfile ARG -> ENV); empty outside CI, reported "unknown".
    git_sha: str = ""
    build_run_id: str = ""
    build_time: str = ""
    image_ref: str = ""


env = Env()  # type: ignore[call-arg]  # values come from the environment, validated at startup
