"""FR-105: stable network data and fast-changing operational data have separate lifecycles.

Plain pytest, no Django: models and service modules are read with `ast`. The lifecycle class of each entity is
docs/architecture/data-lifecycles.json, keyed by the entity names of docs/architecture/entity-ownership.json
(NFR-032), so a new entity cannot be added without being classified.

Guards:
- every owned entity is classified exactly once, and lines/stops versus trips, disruptions, tickets, validations,
  subscriptions and notifications are classified as FR-105 names them;
- a stable model never holds a relational field to an operational model (stable definitions do not depend on
  operational state);
- every relational field that targets a stable model uses on_delete=PROTECT, so operational history cannot be
  cascaded away and referenced network definitions cannot be hard-deleted under it;
- the write side is separate: services.py of a purely stable app imports nothing from purely operational apps,
  and services.py of a purely operational app reads stable apps only through their models/selectors.

    uv run --with pytest --with pyyaml pytest tests/architecture -q
"""

import ast
import json
from collections.abc import Iterable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OWNERSHIP = json.loads((ROOT / "docs/architecture/entity-ownership.json").read_text(encoding="utf-8"))
LIFECYCLES = json.loads((ROOT / "docs/architecture/data-lifecycles.json").read_text(encoding="utf-8"))
COMPONENTS: dict[str, Path] = {name: ROOT / spec["path"] for name, spec in OWNERSHIP["components"].items()}
SKIP_PARTS = {".venv", "node_modules", "__pycache__"}
RELATIONAL_FIELDS = {"ForeignKey", "OneToOneField", "ManyToManyField"}
STABLE, OPERATIONAL = "stable", "operational"
READ_MODULES = {"models", "selectors"}

pytestmark = pytest.mark.req("FR-105")


# --- map helpers ------------------------------------------------------------------------------------------------


def entity_lifecycles(lifecycles: dict[str, list[str]]) -> dict[str, str]:
    """entity -> lifecycle; raises on an entity listed under more than one lifecycle."""
    result: dict[str, str] = {}
    for lifecycle, entities in lifecycles.items():
        for entity in entities:
            if entity in result:
                raise AssertionError(f"{entity} is classified as both {result[entity]} and {lifecycle}")
            result[entity] = lifecycle
    return result


def model_lifecycles(component: str) -> dict[str, str]:
    """'<app>.<Class>' -> lifecycle for the classified entity models of one component."""
    by_entity = entity_lifecycles(LIFECYCLES["lifecycles"])
    return {
        model: by_entity[entity]
        for entity, spec in OWNERSHIP["entities"].items()
        if spec["owner"] == component
        for model in spec["models"]
    }


def app_lifecycles(models: dict[str, str]) -> dict[str, set[str]]:
    apps: dict[str, set[str]] = {}
    for model, lifecycle in models.items():
        apps.setdefault(model.split(".")[0], set()).add(lifecycle)
    return apps


# --- AST helpers ------------------------------------------------------------------------------------------------


def _call_name(call: ast.Call) -> str:
    return ast.unparse(call.func).split(".")[-1]


def relational_fields(app: str, source: str) -> list[tuple[str, str, str, str | None]]:
    """(owner model, field, target model '<app>.<Class>', on_delete attr) for relational fields in a models.py."""
    found: list[tuple[str, str, str, str | None]] = []
    for node in ast.parse(source).body:
        if not isinstance(node, ast.ClassDef):
            continue
        for stmt in node.body:
            if not (isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call)):
                continue
            call = stmt.value
            if _call_name(call) not in RELATIONAL_FIELDS or not call.args:
                continue
            target_node = call.args[0]
            if isinstance(target_node, ast.Constant) and isinstance(target_node.value, str):
                target = target_node.value if "." in target_node.value else f"{app}.{target_node.value}"
            else:
                target = f"{app}.{ast.unparse(target_node).split('.')[-1]}"
            on_delete = next(
                (ast.unparse(kw.value).split(".")[-1] for kw in call.keywords if kw.arg == "on_delete"),
                None,
            )
            found.append((f"{app}.{node.name}", ast.unparse(stmt.targets[0]), target, on_delete))
    return found


def resolve_target(target: str, imported: dict[str, str], known: Iterable[str]) -> str:
    """Resolve a same-app guess '<app>.<Name>' through `from x.models import Name` imports."""
    known = set(known)
    if target in known:
        return target
    name = target.split(".")[-1]
    return imported.get(name, target)


def model_imports(source: str) -> dict[str, str]:
    """Name -> '<app>.<Name>' for `from <app>.models import Name` statements."""
    result: dict[str, str] = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith(".models"):
            app = node.module.split(".")[0]
            for alias in node.names:
                result[alias.asname or alias.name] = f"{app}.{alias.name}"
    return result


def imported_modules(source: str) -> list[str]:
    modules: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.append(node.module)
        elif isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
    return modules


def _models_files(component_root: Path) -> list[Path]:
    return [p for p in component_root.rglob("models.py") if not SKIP_PARTS.intersection(p.parts)]


def _services_files(component_root: Path) -> list[Path]:
    return [p for p in component_root.rglob("services.py") if not SKIP_PARTS.intersection(p.parts)]


# --- guards (pure functions, exercised by the negative controls below) -----------------------------------------


def coverage_violations(ownership_entities: Iterable[str], lifecycles: dict, required: dict) -> list[str]:
    classified = entity_lifecycles(lifecycles)
    owned = set(ownership_entities)
    problems = [f"unclassified entity: {e}" for e in sorted(owned - classified.keys())]
    problems += [f"classified entity not in the ownership map: {e}" for e in sorted(classified.keys() - owned)]
    for lifecycle, entities in required.items():
        problems += [
            f"{e} must be {lifecycle}, found {classified.get(e)}" for e in entities if classified.get(e) != lifecycle
        ]
    return problems


def relation_violations(
    fields: Iterable[tuple[str, str, str, str | None]],
    models: dict[str, str],
) -> list[str]:
    problems: list[str] = []
    for owner, field, target, on_delete in fields:
        owner_lc, target_lc = models.get(owner), models.get(target)
        if owner_lc == STABLE and target_lc == OPERATIONAL:
            problems.append(f"stable {owner}.{field} references operational {target}")
        if target_lc == STABLE and on_delete != "PROTECT":
            problems.append(f"{owner}.{field} -> stable {target} uses on_delete={on_delete}, expected PROTECT")
    return problems


def write_side_violations(app: str, imports: Iterable[str], apps: dict[str, set[str]]) -> list[str]:
    own = apps.get(app)
    if own not in ({STABLE}, {OPERATIONAL}):
        return []
    problems: list[str] = []
    for module in imports:
        parts = module.split(".")
        other = apps.get(parts[0])
        if parts[0] == app or other is None:
            continue
        submodule = parts[1] if len(parts) > 1 else ""
        if own == {STABLE} and OPERATIONAL in other:
            # Pure helpers of a mixed app (e.g. tickets.terms) are allowed; its write services and the models of a
            # purely operational app are not.
            if submodule == "services" or (other == {OPERATIONAL} and submodule in ("", "models")):
                problems.append(f"stable {app}.services imports operational {module}")
        if own == {OPERATIONAL} and STABLE in other:
            if submodule == "services" or (other == {STABLE} and submodule not in READ_MODULES):
                problems.append(f"operational {app}.services imports stable write module {module}")
    return problems


# --- checks against the repository -----------------------------------------------------------------------------


def test_every_entity_has_one_lifecycle_and_fr105_entities_are_classified_as_named() -> None:
    assert coverage_violations(OWNERSHIP["entities"], LIFECYCLES["lifecycles"], LIFECYCLES["required"]) == []


@pytest.mark.parametrize("component", sorted(COMPONENTS))
def test_stable_models_do_not_reference_operational_models_and_references_to_stable_are_protected(
    component: str,
) -> None:
    models = model_lifecycles(component)
    problems: list[str] = []
    for path in _models_files(COMPONENTS[component]):
        app = path.relative_to(COMPONENTS[component]).parts[0]
        source = path.read_text(encoding="utf-8")
        imports = model_imports(source)
        fields = [
            (owner, field, resolve_target(target, imports, models), on_delete)
            for owner, field, target, on_delete in relational_fields(app, source)
        ]
        problems += relation_violations(fields, models)
    assert problems == []


@pytest.mark.parametrize("component", sorted(COMPONENTS))
def test_stable_and_operational_write_paths_are_separate(component: str) -> None:
    apps = app_lifecycles(model_lifecycles(component))
    problems: list[str] = []
    for path in _services_files(COMPONENTS[component]):
        app = path.relative_to(COMPONENTS[component]).parts[0]
        problems += write_side_violations(app, imported_modules(path.read_text(encoding="utf-8")), apps)
    assert problems == []


def test_core_network_and_disruption_apps_are_pure_lifecycles() -> None:
    """Guards above only bite on pure apps; fail loudly if core's split stops being pure."""
    apps = app_lifecycles(model_lifecycles("core-backend"))
    assert apps["network"] == {STABLE}
    assert apps["schedules"] == {STABLE}
    assert apps["disruptions"] == {OPERATIONAL}


# --- negative controls -----------------------------------------------------------------------------------------


def test_negative_control_unclassified_and_misclassified_entities_are_reported() -> None:
    problems = coverage_violations(
        ["Line", "Stop", "Disruption"],
        {"stable": ["Line", "Disruption"]},
        {"stable": ["Stop"], "operational": ["Disruption"]},
    )
    assert "unclassified entity: Stop" in problems
    assert "Disruption must be operational, found stable" in problems
    with pytest.raises(AssertionError):
        entity_lifecycles({"stable": ["Line"], "operational": ["Line"]})


def test_negative_control_stable_to_operational_reference_and_cascade_are_reported() -> None:
    network_source = (
        "class Line(BaseModel):\n"
        "    current_disruption = models.ForeignKey('disruptions.Disruption', on_delete=models.PROTECT)\n"
    )
    disruptions_source = (
        "from network.models import Line\n"
        "class Scope(BaseModel):\n"
        "    line = models.ForeignKey(Line, on_delete=models.CASCADE)\n"
    )
    models = {"network.Line": STABLE, "disruptions.Disruption": OPERATIONAL, "disruptions.Scope": OPERATIONAL}
    fields = []
    for app, source in (("network", network_source), ("disruptions", disruptions_source)):
        imports = model_imports(source)
        fields += [(o, f, resolve_target(t, imports, models), d) for o, f, t, d in relational_fields(app, source)]
    problems = relation_violations(fields, models)
    assert "stable network.Line.current_disruption references operational disruptions.Disruption" in problems
    assert "disruptions.Scope.line -> stable network.Line uses on_delete=CASCADE, expected PROTECT" in problems


def test_negative_control_cross_lifecycle_write_imports_are_reported() -> None:
    apps = {
        "network": {STABLE},
        "disruptions": {OPERATIONAL},
        "tickets": {STABLE, OPERATIONAL},
        "accounts": {STABLE, OPERATIONAL},
    }
    assert write_side_violations("network", ["disruptions.models", "disruptions.selectors"], apps) == [
        "stable network.services imports operational disruptions.models"
    ]
    assert write_side_violations("network", ["tickets.services", "tickets.terms"], apps) == [
        "stable network.services imports operational tickets.services"
    ]
    assert write_side_violations("disruptions", ["network.services", "network.models"], apps) == [
        "operational disruptions.services imports stable write module network.services"
    ]
    assert write_side_violations("disruptions", ["tickets.services", "tickets.validity"], apps) == [
        "operational disruptions.services imports stable write module tickets.services"
    ]
    # Mixed apps are not checked as importers: their own split is guarded at model level.
    assert write_side_violations("accounts", ["disruptions.services"], apps) == []
