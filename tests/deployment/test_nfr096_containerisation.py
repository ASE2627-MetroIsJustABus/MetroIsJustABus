"""NFR-096: every component and every supporting service (database, broker, ...) is containerised.

Static guards on the committed container definitions; no Docker needed. The runtime check that the environment
starts, is isolated and keeps its data is tests/system/run_containerised_environment.py.

    uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/deployment -q
"""

import json
import re
from pathlib import Path
from typing import Any  # Any: parsed YAML documents

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = ROOT / "deploy/compose/compose.yml"
CI_FILE = ROOT / ".github/workflows/ci.yml"
OWNERSHIP = json.loads((ROOT / "docs/architecture/entity-ownership.json").read_text(encoding="utf-8"))

pytestmark = pytest.mark.req("NFR-096")

DIGEST = re.compile(r"^[^\s@]+:[^\s@]+@sha256:[0-9a-f]{64}$")


def _components() -> dict[str, Path]:
    """Every application component in the repository: apps/* and simulators/* with a project file."""
    found: dict[str, Path] = {}
    for parent in ("apps", "simulators"):
        for path in sorted((ROOT / parent).iterdir()):
            if path.is_dir() and ((path / "pyproject.toml").exists() or (path / "package.json").exists()):
                found[path.name] = path
    return found


COMPONENTS = _components()
# Components that own a PostgreSQL database (docs/architecture/entity-ownership.json), by database name.
POSTGRES_OWNERS = {
    name: spec["database"].split(" ")[0]
    for name, spec in OWNERSHIP["components"].items()
    if "PostgreSQL" in spec["database"]
}


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    return yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def services(compose: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return compose["services"]


def _dockerfile_of(service: dict[str, Any]) -> str | None:
    build = service.get("build")
    return build.get("dockerfile") if isinstance(build, dict) else None


def _stages(dockerfile: Path) -> list[tuple[str, list[str]]]:
    """(FROM line, instructions) per build stage."""
    stages: list[tuple[str, list[str]]] = []
    for raw in dockerfile.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.upper().startswith("FROM "):
            stages.append((line, []))
        elif stages:
            stages[-1][1].append(line)
    return stages


def test_the_component_list_is_not_empty() -> None:
    # Guards the discovery itself: the four backends, web and the three simulators.
    assert {
        "core-backend",
        "ticketing-service",
        "notification-service",
        "occupancy-service",
        "web",
        "payment-sim",
        "validator-sim",
        "disruption-sim",
    } <= set(COMPONENTS)


@pytest.mark.parametrize("name", sorted(COMPONENTS))
def test_every_component_has_a_dockerfile(name: str) -> None:
    assert (COMPONENTS[name] / "Dockerfile").is_file(), f"{name} has no Dockerfile"


@pytest.mark.parametrize("name", sorted(COMPONENTS))
def test_dockerfiles_follow_the_container_conventions(name: str) -> None:
    """conventions.md (Containers): multi-stage, non-root, base images pinned by tag and digest, never latest."""
    stages = _stages(COMPONENTS[name] / "Dockerfile")
    assert len(stages) >= 2, f"{name}: not a multi-stage build"
    stage_names = {line.split()[-1] for line, _ in stages if " AS " in line.upper()}
    for line, _ in stages:
        base = line.split()[1]
        if base in stage_names:
            continue  # FROM an earlier stage
        assert DIGEST.match(base), f"{name}: base image {base} is not pinned by tag and digest"
        assert ":latest" not in base, f"{name}: uses latest"
    runner_line, runner = stages[-1]
    users = [i.split()[1] for i in runner if i.upper().startswith("USER ")]
    assert users, f"{name}: final stage ({runner_line}) sets no USER"
    assert users[-1] not in {"root", "0", "0:0"}, f"{name}: final stage runs as root"
    assert any(i.upper().startswith("HEALTHCHECK") for i in runner), f"{name}: final stage declares no HEALTHCHECK"


@pytest.mark.parametrize("name", sorted(COMPONENTS))
def test_every_component_is_defined_in_the_local_environment(name: str, services: dict[str, Any]) -> None:
    dockerfile = (COMPONENTS[name] / "Dockerfile").relative_to(ROOT).as_posix()
    users = [s for s, spec in services.items() if _dockerfile_of(spec) == dockerfile]
    assert users, f"no service in {COMPOSE_FILE.name} builds {dockerfile}"


@pytest.mark.parametrize("name", sorted(COMPONENTS))
def test_ci_builds_an_image_for_every_component(name: str) -> None:
    ci = yaml.safe_load(CI_FILE.read_text(encoding="utf-8"))
    matrix = ci["jobs"]["build-images"]["strategy"]["matrix"]["include"]
    dockerfile = (COMPONENTS[name] / "Dockerfile").relative_to(ROOT).as_posix()
    assert any(entry["dockerfile"] == dockerfile for entry in matrix), f"build-images does not build {dockerfile}"


@pytest.mark.parametrize("owner", sorted(POSTGRES_OWNERS))
def test_every_owned_database_is_a_persistent_isolated_container(
    owner: str, compose: dict[str, Any], services: dict[str, Any]
) -> None:
    """One PostgreSQL per owning service (NFR-004, NFR-032), with a named volume, a health check and a network
    that only that owner's roles join."""
    database = POSTGRES_OWNERS[owner]
    db = services.get(f"{database}-db")
    assert db, f"no {database}-db service for {owner}"
    assert db["image"].startswith("postgres:") and DIGEST.match(db["image"]), db["image"]
    assert f"{database}-db-data:/var/lib/postgresql/data" in db["volumes"]
    assert f"{database}-db-data" in compose["volumes"]
    assert "healthcheck" in db and "ports" not in db

    networks = db["networks"]
    assert networks == [f"{database}-data"], f"{database}-db must sit only on its own data network"
    assert compose["networks"][f"{database}-data"].get("internal") is True
    owner_dockerfile = f"{OWNERSHIP['components'][owner]['path']}/Dockerfile"
    members = {s for s, spec in services.items() if f"{database}-data" in spec.get("networks", [])}
    strangers = {s for s in members - {f"{database}-db"} if _dockerfile_of(services[s]) != owner_dockerfile}
    assert not strangers, f"{strangers} can reach {owner}'s database"


def test_the_broker_and_mail_sandbox_are_persistent_containers(
    compose: dict[str, Any], services: dict[str, Any]
) -> None:
    rabbitmq = services["rabbitmq"]
    assert rabbitmq["image"].startswith("rabbitmq:4") and DIGEST.match(rabbitmq["image"])
    assert "rabbitmq-data:/var/lib/rabbitmq" in rabbitmq["volumes"]
    assert rabbitmq.get("hostname") == "rabbitmq", "a changing node name loses the persisted broker data"
    assert "healthcheck" in rabbitmq
    assert compose["networks"]["broker"].get("internal") is True
    # Only relays and consumers share the broker network; its published UI has a network of its own.
    on_broker = {s for s, spec in services.items() if "broker" in spec.get("networks", [])}
    assert {s for s in on_broker if not re.search(r"-(relay|consumer)$", s)} == {"rabbitmq"}
    for ui_network, owner in (("rabbitmq-ui", "rabbitmq"), ("mailpit-ui", "mailpit")):
        members = {s for s, spec in services.items() if ui_network in spec.get("networks", [])}
        assert members == {owner}, f"{ui_network} must have only {owner}"

    mailpit = services["mailpit"]
    assert DIGEST.match(mailpit["image"])
    assert "mailpit-data:/data" in mailpit["volumes"]
    assert "payment-sim-data:/data" in services["payment-sim"]["volumes"]  # payment-sim's SQLite file


def test_every_backend_role_waits_for_its_migration_job(services: dict[str, Any]) -> None:
    """Migrations run as a step before the roles start, never at application start-up (conventions.md)."""
    for name, spec in services.items():
        dockerfile = _dockerfile_of(spec) or ""
        if name.endswith("-migrate") or "Dockerfile" not in dockerfile or "apps/web" in dockerfile:
            continue
        if "profiles" in spec:  # command-line simulators, run on demand
            continue
        jobs = [d for d, cond in spec.get("depends_on", {}).items() if d.endswith("-migrate")]
        assert jobs, f"{name} does not wait for a migration job"
        assert all(spec["depends_on"][j]["condition"] == "service_completed_successfully" for j in jobs)
        assert "migrate" not in " ".join(map(str, spec.get("command", []))), f"{name} migrates at start-up"


def test_long_running_services_restart_and_jobs_do_not(services: dict[str, Any]) -> None:
    for name, spec in services.items():
        if name.endswith("-migrate") or "profiles" in spec:
            assert spec.get("restart") == "no", name
        else:
            assert spec.get("restart") == "unless-stopped", name


def test_published_ports_are_local_only(services: dict[str, Any]) -> None:
    for name, spec in services.items():
        for port in spec.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name} publishes {port} beyond this machine"


def test_secrets_arrive_as_files_never_as_values(compose: dict[str, Any], services: dict[str, Any]) -> None:
    """NFR-054: secret-like variables are *_FILE paths; secret files come from the git-ignored local folder."""
    secret_like = re.compile(r"(PASSWORD|PASS|SECRET|TOKEN|PRIVATE_KEY|SECRET_KEY)$")
    for name, spec in services.items():
        for key in spec.get("environment", {}) or {}:
            assert not secret_like.search(key), f"{name} sets {key} as a value; use {key}_FILE"
    for name, secret in compose["secrets"].items():
        assert secret["file"].startswith("${METRO_LOCAL_SECRET_DIR:-./.generated}/"), name
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "deploy/compose/.generated/" in gitignore
    assert "deploy/compose/.generated" in dockerignore


def test_every_secret_a_service_reads_is_mounted(services: dict[str, Any]) -> None:
    for name, spec in services.items():
        mounted = {s if isinstance(s, str) else s["source"] for s in spec.get("secrets", [])}
        for key, value in (spec.get("environment", {}) or {}).items():
            if key.endswith("_FILE"):
                assert str(value).startswith("/run/secrets/"), f"{name}: {key}"
                assert str(value).removeprefix("/run/secrets/") in mounted, f"{name}: {key} is not mounted"


def test_init_script_writes_every_declared_secret(compose: dict[str, Any]) -> None:
    script = (ROOT / "deploy/compose/init-local-secrets.sh").read_text(encoding="utf-8")
    for name in compose["secrets"]:
        assert name in script, f"init-local-secrets.sh does not write {name}"
