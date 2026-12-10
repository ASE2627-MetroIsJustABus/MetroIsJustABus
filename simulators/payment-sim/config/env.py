from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def read_secret(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip()


def read_service_token(path: Path) -> str:
    token = read_secret(path)
    if not token or not token.isascii() or any(c.isspace() for c in token):
        raise ValueError("SERVICE_TOKEN_FILE must contain a non-empty bearer credential")
    return token


class Env(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    secret_key_file: Path
    debug: bool = False
    allowed_hosts: list[str] = ["localhost"]
    sim_db_path: Path
    service_token_file: Path
    sim_slow_seconds: float = 4.0

    prometheus_multiproc_dir: Path | None = None  # NFR-071, set in the Dockerfile

    # NFR-094 build identity, baked into the image by CI (Dockerfile ARG -> ENV); empty outside CI, reported "unknown".
    git_sha: str = ""
    build_run_id: str = ""
    build_time: str = ""
    image_ref: str = ""


env = Env()  # type: ignore[call-arg]  # values come from the environment, validated at startup
