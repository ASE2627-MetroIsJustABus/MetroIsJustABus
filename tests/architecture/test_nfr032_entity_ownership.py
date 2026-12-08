"""NFR-032: every entity has a single owning component that is the source of truth.

Plain pytest, no Django: the models, settings and imports are read with `ast`, the deployment files with PyYAML.
The map is docs/architecture/entity-ownership.json, checked here against the ownership table of
.ai/sdd/specs/domain-data-ownership/design.md and against the code.

    uv run --with pytest --with pyyaml pytest tests/architecture -q
"""

import ast
import json
import re
from collections import defaultdict
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MAP = json.loads((ROOT / "docs/architecture/entity-ownership.json").read_text(encoding="utf-8"))
COMPONENTS: dict[str, Path] = {name: ROOT / spec["path"] for name, spec in MAP["components"].items()}
SKIP_PARTS = {".venv", "node_modules", "__pycache__"}
MODEL_BASES = {"BaseModel", "models.Model"}

pytestmark = pytest.mark.req("NFR-032")


def _python_files(component_root: Path) -> list[Path]:
    return [p for p in component_root.rglob("*.py") if not SKIP_PARTS.intersection(p.parts)]


def _is_abstract(cls: ast.ClassDef) -> bool:
    for node in cls.body:
        if isinstance(node, ast.ClassDef) and node.name == "Meta":
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and ast.unparse(stmt.targets[0]) == "abstract"
                    and ast.unparse(stmt.value) == "True"
                ):
                    return True
    return False


def concrete_models(component_root: Path) -> set[str]:
    """Concrete Django models of one component as '<app>.<Class>' (app = top-level package of models.py)."""
    found: set[str] = set()
    for path in component_root.rglob("models.py"):
        if SKIP_PARTS.intersection(path.parts):
            continue
        app = path.relative_to(component_root).parts[0]
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.ClassDef) and {ast.unparse(b) for b in node.bases} & MODEL_BASES:
                if not _is_abstract(node):
                    found.add(f"{app}.{node.name}")
    return found


def declared_models() -> dict[str, dict[str, str]]:
    """component -> {model: role} from the JSON map; a model listed twice is reported by the caller."""
    declared: dict[str, dict[str, str]] = defaultdict(dict)
    duplicates: list[str] = []

    def add(component: str, model: str, role: str) -> None:
        if model in declared[component]:
            duplicates.append(f"{component}:{model}")
        declared[component][model] = role

    for entity, spec in MAP["entities"].items():
        for model in spec["models"]:
            add(spec["owner"], model, f"entity {entity}")
    for component, projections in MAP["projections"].items():
        for model in projections:
            add(component, model, "projection")
    for component, models in MAP["per_component_records"].items():
        for model in models:
            add(component, model, "per-component record")
    assert not duplicates, f"models listed more than once in the map: {duplicates}"
    return declared


def test_every_model_maps_to_exactly_one_entry_of_its_own_component() -> None:
    declared = declared_models()
    problems: list[str] = []
    for component, root in COMPONENTS.items():
        in_code = concrete_models(root)
        for model in sorted(in_code - set(declared[component])):
            owners = [c for c, models in declared.items() if model in models and c != component]
            where = f" (the map gives it to {owners})" if owners else ""
            problems.append(f"{component}: model {model} is not in the ownership map for this component{where}")
        for model in sorted(set(declared[component]) - in_code):
            problems.append(f"{component}: map lists {model}, which is not a model in the code")
    assert not problems, "\n".join(problems)


def test_no_business_entity_is_defined_in_two_components() -> None:
    by_class: dict[str, set[str]] = defaultdict(set)
    per_component = {(c, m.split(".")[1]) for c, models in MAP["per_component_records"].items() for m in models}
    for component, root in COMPONENTS.items():
        for model in concrete_models(root):
            cls = model.split(".")[1]
            if (component, cls) not in per_component:
                by_class[cls].add(component)
    competing = {cls: sorted(components) for cls, components in by_class.items() if len(components) > 1}
    assert not competing, f"same model class defined as a source of truth in several components: {competing}"


def test_projections_belong_to_another_owner_and_are_not_written_through_an_api() -> None:
    problems: list[str] = []
    for component, projections in MAP["projections"].items():
        for model, spec in projections.items():
            entity = MAP["entities"].get(spec["projection_of"])
            if entity is None or entity["owner"] != spec["owner"] or spec["owner"] == component:
                problems.append(f"{component}:{model} must project an entity owned by another component: {spec}")
            cls = model.split(".")[1]
            for path in _python_files(COMPONENTS[component]):
                if "api" in path.relative_to(COMPONENTS[component]).parts and cls in path.read_text(encoding="utf-8"):
                    problems.append(
                        f"{component}:{model} is referenced by API code {path.name}; projections are event-fed"
                    )
    assert not problems, "\n".join(problems)


def _design_table() -> dict[str, set[str]]:
    """owner -> entity names from the 'Authoritative owner' table of the design."""
    text = (ROOT / MAP["source"]).read_text(encoding="utf-8")
    table: dict[str, set[str]] = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0] in COMPONENTS:
            table[cells[0]] = {name.strip() for name in cells[1].split(",")}
    return table


def test_json_map_agrees_with_the_design_ownership_table() -> None:
    table = _design_table()
    assert set(table) == set(COMPONENTS), f"design table owners {sorted(table)} differ from the map's components"
    problems: list[str] = []
    for owner, names in table.items():
        for name in sorted(names):
            entity = MAP["entities"].get(name)
            if entity is None or entity["owner"] != owner or not entity["in_design"]:
                problems.append(f"design gives {name} to {owner}; the JSON map does not")
    for name, entity in MAP["entities"].items():
        if entity["in_design"] and name not in table.get(entity["owner"], set()):
            problems.append(f"JSON marks {name} as in the design for {entity['owner']}, but the design table does not")
    assert not problems, "\n".join(problems)


def _env_default(component_root: Path, field: str) -> str | None:
    tree = ast.parse((component_root / "config/env.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == field and node.value is not None:
            return ast.literal_eval(node.value)
    return None


def test_each_service_has_its_own_database() -> None:
    problems: list[str] = []
    defaults: dict[str, str] = {}
    for component, root in COMPONENTS.items():
        settings = (root / "config/settings.py").read_text(encoding="utf-8")
        if component == "payment-sim":
            if '"NAME": str(env.sim_db_path)' not in settings:
                problems.append("payment-sim: database name must come from its own SIM_DB_PATH")
            continue
        if '"NAME": env.postgres_db' not in settings:
            problems.append(f"{component}: DATABASES NAME must come from its own env.postgres_db")
        default = _env_default(root, "postgres_db")
        if default is None:
            problems.append(f"{component}: no postgres_db default in config/env.py")
        else:
            defaults[component] = default
    shared = {name: c for name, c in _group(defaults).items() if len(c) > 1}
    if shared:
        problems.append(f"services share a default database name: {shared}")

    # Deployment definitions: one database host and name per component.
    for stack_file in ("deploy/stack/dev.yml", "tests/system/distributed-architecture.compose.yml"):
        services = yaml.safe_load((ROOT / stack_file).read_text(encoding="utf-8"))["services"]
        host_owner: dict[tuple[str, str], set[str]] = defaultdict(set)
        for service in services.values():
            env = service.get("environment") or {}
            if isinstance(env, dict) and "POSTGRES_HOST" in env:
                host_owner[(str(env["POSTGRES_HOST"]), str(env.get("POSTGRES_DB")))].add(_component_of(service))
        for database, owners in host_owner.items():
            if len(owners) != 1:
                problems.append(f"{stack_file}: database {database} used by several components {sorted(owners)}")
        databases = [db for db, _ in host_owner]
        if len(databases) != len(set(databases)):
            problems.append(f"{stack_file}: a database host serves several database names: {sorted(host_owner)}")
    assert not problems, "\n".join(problems)


def _group(values: dict[str, str]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for key, value in values.items():
        grouped[value].append(key)
    return grouped


def _component_of(service: dict[str, object]) -> str:
    image = str(service.get("image", ""))
    for component in COMPONENTS:
        short = component.removesuffix("-service").removesuffix("-backend")
        if re.search(rf"[/:]{re.escape(short)}(-service|-backend)?[:@]", image):
            return component
    return f"unknown image {image}"


def test_no_service_imports_another_services_packages() -> None:
    packages = {
        component: {p.name for p in root.iterdir() if p.is_dir() and (p / "__init__.py").exists()}
        for component, root in COMPONENTS.items()
    }
    problems: list[str] = []
    for component, root in COMPONENTS.items():
        foreign = set().union(*(pkgs for c, pkgs in packages.items() if c != component)) - packages[component]
        for path in _python_files(root):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    names = [node.module]
                for name in names:
                    if name.split(".")[0] in foreign:
                        problems.append(f"{path.relative_to(ROOT)} imports {name} from another service")
    assert not problems, "\n".join(problems)
