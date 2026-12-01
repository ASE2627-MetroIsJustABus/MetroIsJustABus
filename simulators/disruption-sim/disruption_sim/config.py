"""Configuration for the disruption simulator (non-production test/demo use only)."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class SimulatorSettings(BaseSettings):
    """Environment-driven settings for driving core-backend staff disruption endpoints."""

    model_config = SettingsConfigDict(extra="ignore")

    core_backend_url: str = "http://localhost:8000"
    disruption_sim_staff_email: str = ""
    disruption_sim_staff_password: str = ""
    disruption_sim_staff_password_file: str | None = None
    disruption_sim_timeout_seconds: float = 10.0

    def resolve_staff_password(self) -> str:
        """Read the staff credential from the configured secret file or environment variable."""
        if self.disruption_sim_staff_password_file:
            return Path(self.disruption_sim_staff_password_file).read_text(encoding="utf-8").strip()
        if self.disruption_sim_staff_password:
            return self.disruption_sim_staff_password
        raise ValueError(
            "Staff password missing: set DISRUPTION_SIM_STAFF_PASSWORD_FILE or DISRUPTION_SIM_STAFF_PASSWORD."
        )
