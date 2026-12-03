"""Environment-driven settings for the validator simulator (NFR-054)."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def read_secret_file(path: Path | None, default: str = "") -> str:
    """Read a trimmed secret value from a file path if present."""
    if path and path.exists():
        return path.read_text(encoding="utf-8").strip()
    return default


class ValidatorSimulatorSettings(BaseSettings):
    """Runtime configuration for connecting to ticketing-service."""

    model_config = SettingsConfigDict(extra="ignore", env_file=".env", env_file_encoding="utf-8")

    ticketing_service_url: str = "http://localhost:8000"
    validator_sim_token: str = ""
    validator_sim_token_file: Path | None = None
    validator_sim_timeout_seconds: float = 10.0

    def resolve_token(self) -> str:
        """Return the validator device bearer token from env or secret file."""
        if self.validator_sim_token:
            return self.validator_sim_token
        return read_secret_file(self.validator_sim_token_file)
