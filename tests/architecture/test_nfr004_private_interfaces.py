"""NFR-004 guards extend the existing ownership map and parsed architecture checks."""

import ast
import copy
from typing import Any  # Any: parsed Compose/Swarm configuration mappings

import pytest
import yaml
from test_nfr032_entity_ownership import COMPONENTS, MAP, ROOT, _component_of, _python_files

pytestmark = pytest.mark.req("NFR-004")
STACKS = ("deploy/stack/dev.yml", "tests/system/distributed-architecture.compose.yml")


def test_repository_python_boundaries() -> None:
    problems = []
    for owner, root in {
        **COMPONENTS,
        "validator-sim": ROOT / "simulators/validator-sim",
        "disruption-sim": ROOT / "simulators/disruption-sim",
        "metro_common": ROOT / "packages/metro_common/metro_common",
    }.items():
        for path in _python_files(root):
            if {"tests", "migrations", "secrets"}.intersection(path.relative_to(root).parts):
                continue  # Tests/operator inspection are not runtime cross-service calls.
            problems.extend(python_violations(owner, path.read_text(encoding="utf-8"), str(path.relative_to(ROOT))))
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("stack", STACKS)
def test_deployment_credentials_and_mounts(stack: str) -> None:
    assert not deployment_violations(yaml.safe_load((ROOT / stack).read_text())), stack


@pytest.mark.parametrize(
    "source",
    [
        "from notifications.models import NotificationRecord",
        "from apps.notification_service.notifications.models import NotificationRecord",
        "import importlib\nimportlib.import_module('notifications.services')",
    ],
)
def test_cross_owner_import_control(source: str) -> None:
    assert any("foreign import" in p for p in python_violations("ticketing-service", source, "control.py"))


@pytest.mark.parametrize(
    "source",
    [
        "DATABASES = {'default': {}, 'foreign': {}}",
        "from django.db import connections\nc = connections['foreign']",
        "import psycopg as pg\nc = pg.connect(host='notification-db')",
    ],
)
def test_foreign_connection_control(source: str) -> None:
    assert any("connection" in p for p in python_violations("ticketing-service", source, "control.py"))


@pytest.mark.parametrize("mutation", ["host", "credential", "unused_secret", "volume"])
def test_deployment_negative_controls(mutation: str) -> None:
    data = copy.deepcopy(yaml.safe_load((ROOT / "deploy/stack/dev.yml").read_text()))
    role = data["services"]["ticketing-service"]
    if mutation == "host":
        role["environment"]["POSTGRES_HOST"] = "notification-db"
    elif mutation == "credential":
        role["environment"]["POSTGRES_PASSWORD_FILE"] = "/run/secrets/notification_db_password"
        role["secrets"].append("notification_db_password")
    elif mutation == "unused_secret":
        role["secrets"].append("core_db_password")
    else:
        role["volumes"] = ["notification-db-data:/foreign"]
    assert deployment_violations(data), mutation


def test_same_owner_import_and_connection_control() -> None:
    assert not python_violations(
        "ticketing-service", "from tickets.models import Ticket\nDATABASES = {'default': {}}", "control.py"
    )


def python_violations(owner: str, source: str, label: str) -> list[str]:
    """Detect static imports, named connection aliases, driver calls and FK targets.

    Does not resolve arbitrary computed imports/DSNs or Python's dynamic execution.
    """
    local = (
        {p.name for p in COMPONENTS[owner].iterdir() if (p / "__init__.py").is_file()} if owner in COMPONENTS else set()
    )
    packages = {
        p.name
        for other, root in COMPONENTS.items()
        if other != owner
        for p in root.iterdir()
        if (p / "__init__.py").is_file()
    }
    foreign = packages - local
    aliases: dict[str, str] = {}
    problems = []
    tree = ast.parse(source)

    def reject(message: str, node: ast.AST) -> None:
        problems.append(f"{label}:{getattr(node, 'lineno', 0)}: {message}")

    def imported(name: str, node: ast.AST) -> None:
        parts = name.split(".")
        if parts[0] in foreign or any(c.replace("-", "_") in parts for c in COMPONENTS if c != owner):
            reject("foreign import " + name, node)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name
                imported(alias.name, node)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported(node.module, node)
            for alias in node.names:
                aliases[alias.asname or alias.name] = node.module + "." + alias.name
                imported(node.module + "." + alias.name, node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == "DATABASES" for t in targets):
                value = node.value
                if (
                    not isinstance(value, ast.Dict)
                    or [ast.literal_eval(k) for k in value.keys if isinstance(k, ast.Constant)] != ["default"]
                    or (isinstance(value, ast.Dict) and len(value.keys) != 1)
                ):
                    reject("connection configuration must declare only the owning default alias", node)
        elif isinstance(node, ast.Subscript):
            name = ast.unparse(node.value)
            if (
                (name == "DATABASES" or aliases.get(name, name) == "django.db.connections")
                and isinstance(node.slice, ast.Constant)
                and node.slice.value != "default"
            ):
                reject("foreign connection alias " + str(node.slice.value), node)
        elif isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            head, _, tail = name.partition(".")
            canonical = aliases.get(head, head) + ("." + tail if tail else "")
            if (
                canonical in {"importlib.import_module", "__import__"}
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                imported(node.args[0].value, node)
            if canonical in {"psycopg.connect", "psycopg2.connect", "sqlite3.connect", "sqlalchemy.create_engine"}:
                reject("direct database connection bypasses the owning Django configuration", node)
            if (
                name.endswith(".using")
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value != "default"
            ):
                reject("foreign connection alias in using()", node)
            if (
                canonical.rsplit(".", 1)[-1] in {"ForeignKey", "OneToOneField", "ManyToManyField"}
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                app = node.args[0].value.split(".")[0]
                if app in foreign:
                    reject("foreign import/foreign-key target " + node.args[0].value, node)
    return problems


def resources(role: dict[str, Any], kind: str) -> dict[str, str]:
    """Mount target/name -> source; handles both Compose syntaxes without reading files."""
    result = {}
    for item in role.get(kind, []):
        if isinstance(item, dict):
            result[str(item.get("target", item["source"]))] = str(item["source"])
        elif kind == "secrets":
            result[str(item)] = str(item)
        else:
            fields = str(item).split(":")
            if len(fields) >= 2:
                result[fields[1]] = fields[0]
    return result


def credential_source(role: dict[str, Any]) -> str | None:
    env = role.get("environment") or {}
    filename = str(env.get("POSTGRES_PASSWORD_FILE", ""))
    mounts = resources(role, "secrets")
    return mounts.get(filename) or mounts.get(filename.removeprefix("/run/secrets/"))


def deployment_violations(data: dict[str, Any]) -> list[str]:
    services = data["services"]
    problems = []
    databases = {name: role for name, role in services.items() if str(role.get("image", "")).startswith("postgres:")}
    db_owners = {
        name: next(
            (
                owner
                for owner, spec in MAP["components"].items()
                if spec["database"].split()[0] == role.get("environment", {}).get("POSTGRES_DB")
            ),
            "unknown",
        )
        for name, role in databases.items()
    }
    secret_owners = {
        credential_source(role): db_owners[name] for name, role in databases.items() if credential_source(role)
    }
    volume_owners = {
        source: db_owners[name] for name, role in databases.items() for source in resources(role, "volumes").values()
    }
    # SQLite's data volume is also private, even though no separate DB server exists.
    for name, role in services.items():
        if _component_of(role) == "payment-sim":
            volume_owners.update({source: "payment-sim" for source in resources(role, "volumes").values()})
    for name, role in services.items():
        owner = db_owners.get(name, _component_of(role))
        env = role.get("environment") or {}
        host = env.get("POSTGRES_HOST")
        if host:
            database = databases.get(str(host))
            if database is None or db_owners.get(str(host)) != owner:
                problems.append(f"{name}: foreign/unresolved database host {host}")
            elif any(env.get(k) != database["environment"].get(k) for k in ["POSTGRES_DB", "POSTGRES_USER"]):
                problems.append(f"{name}: database name/user differs from its owning server")
            if database is not None and (
                not credential_source(role) or credential_source(role) != credential_source(database)
            ):
                problems.append(f"{name}: foreign or unmounted database credential")
        for key in env:
            if str(key).endswith("DATABASE_URL") or key in {"PGHOST", "PGPASSWORD", "PGSERVICE"}:
                problems.append(f"{name}: alternative database connection {key} requires explicit ownership review")
        for source in resources(role, "secrets").values():
            if source in secret_owners and secret_owners[source] != owner:
                problems.append(f"{name}: foreign database credential mounted: {source}")
        for source in resources(role, "volumes").values():
            if source in volume_owners and volume_owners[source] != owner:
                problems.append(f"{name}: foreign database volume mounted: {source}")
    return problems


@pytest.mark.parametrize(
    "source",
    [
        "from django.db import connections as stores\nforeign = stores['other']",
        "from django.db.models import ForeignKey as FK\nf = FK('notifications.NotificationRecord')",
        "DATABASES = {'default': {}, **extra}",
    ],
)
def test_aliased_or_expanded_connection_controls(source: str) -> None:
    assert python_violations("ticketing-service", source, "control.py")


def test_long_secret_syntax_does_not_change_ownership() -> None:
    data = copy.deepcopy(yaml.safe_load((ROOT / "deploy/stack/dev.yml").read_text()))
    role = data["services"]["ticketing-service"]
    role["secrets"] = [{"source": value, "target": "/run/secrets/" + value} for value in role["secrets"]]
    assert not deployment_violations(data)
