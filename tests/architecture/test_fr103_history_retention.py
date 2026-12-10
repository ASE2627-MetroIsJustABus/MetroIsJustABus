"""FR-103: history of schedules, trips, disruptions, tickets, validations, subscriptions and notifications is retained.

Plain pytest, no Django: the retained set is the `retention` block of docs/architecture/data-lifecycles.json (A-09
policy), keyed by the entity names of docs/architecture/entity-ownership.json (NFR-032). Retention is enforced by not
deleting, so the guards check that:
- every FR-103 term names classified, owned entities, each backed by a concrete model or declared derived;
- no non-test, non-migration module calls `<Model>.objects...delete()` on a retained model, except the allowlisted
  (model, file) pairs whose history is kept elsewhere;
- no relational field cascades deletes from another row onto a retained model.

    uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/architecture -q
"""

import ast
from collections.abc import Iterable
from pathlib import Path

import pytest
from test_fr105_data_lifecycles import (
    COMPONENTS,
    LIFECYCLES,
    OWNERSHIP,
    ROOT,
    entity_lifecycles,
    model_imports,
    relational_fields,
    resolve_target,
)

RETENTION = LIFECYCLES["retention"]
FR103_TERMS = {"schedules", "trips", "disruptions", "tickets", "validations", "subscriptions", "notifications"}
SKIP_PARTS = {".venv", "node_modules", "__pycache__", "migrations", "tests"}

pytestmark = pytest.mark.req("FR-103")


# --- map helpers ------------------------------------------------------------------------------------------------


def retained_entities(fr103: dict[str, list[str]]) -> set[str]:
    return {entity for entities in fr103.values() for entity in entities}


def retained_models(fr103: dict[str, list[str]], entities: dict[str, dict]) -> set[str]:
    """'<app>.<Class>' of every model backing a retained entity."""
    return {model for entity in retained_entities(fr103) for model in entities.get(entity, {}).get("models", [])}


def allowlist(entries: Iterable[dict[str, str]]) -> set[tuple[str, str]]:
    return {(entry["model"], entry["file"]) for entry in entries}


# --- AST helpers ------------------------------------------------------------------------------------------------


def _manager_root(node: ast.expr) -> str | None:
    """Name of the class in a `<Name>.objects....` chain (any manager attribute), else None."""
    chain: list[str] = []
    while True:
        if isinstance(node, ast.Call):
            node = node.func
        elif isinstance(node, ast.Attribute):
            chain.append(node.attr)
            node = node.value
        elif isinstance(node, ast.Subscript):
            node = node.value
        else:
            break
    if isinstance(node, ast.Name) and chain and chain[-1].endswith("objects"):
        return node.id
    return None


def queryset_deletes(app: str, source: str) -> list[str]:
    """'<app>.<Class>' for each `<Class>.objects....delete()` call, resolved through `from x.models import` lines."""
    imports = model_imports(source)
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "delete":
            root = _manager_root(node.func.value)
            if root is not None:
                found.append(imports.get(root, f"{app}.{root}"))
    return found


def _source_files(component_root: Path) -> list[Path]:
    return [
        p
        for p in component_root.rglob("*.py")
        if not SKIP_PARTS.intersection(p.relative_to(component_root).parts) and not p.name.startswith("test_")
    ]


# --- guards (pure functions, exercised by the negative controls below) -----------------------------------------


def coverage_violations(retention: dict, lifecycles: dict, entities: dict[str, dict]) -> list[str]:
    classified = entity_lifecycles(lifecycles)
    fr103 = retention["fr103"]
    problems = [f"FR-103 term without entities: {term}" for term in sorted(FR103_TERMS) if not fr103.get(term)]
    problems += [f"unknown FR-103 term: {term}" for term in sorted(fr103.keys() - FR103_TERMS)]
    for entity in sorted(retained_entities(fr103)):
        if entity not in entities or entity not in classified:
            problems.append(f"retained entity not in the ownership and lifecycle maps: {entity}")
        elif not entities[entity]["models"] and entity not in retention["derived"]:
            problems.append(f"retained entity has no stored model and is not declared derived: {entity}")
    return problems


def delete_violations(
    deletes: Iterable[tuple[str, str]], retained: set[str], allowed: set[tuple[str, str]]
) -> list[str]:
    """`deletes` holds (model, repository-relative file) pairs."""
    return [
        f"{path} hard-deletes retained {model}"
        for model, path in deletes
        if model in retained and (model, path) not in allowed
    ]


def cascade_violations(fields: Iterable[tuple[str, str, str, str | None]], retained: set[str]) -> list[str]:
    return [
        f"{owner}.{field} -> retained {target} uses on_delete=CASCADE"
        for owner, field, target, on_delete in fields
        if target in retained and on_delete == "CASCADE"
    ]


# --- checks against the repository -----------------------------------------------------------------------------


def test_retention_record_names_the_a09_policy_and_every_fr103_term() -> None:
    assert RETENTION["policy"] == ".ai/steering/decisions/A-09-history-retention.md"
    assert (ROOT / RETENTION["policy"]).is_file()
    assert RETENTION["closedHistoryMonths"] == 12
    assert coverage_violations(RETENTION, LIFECYCLES["lifecycles"], OWNERSHIP["entities"]) == []


def test_allowlisted_deletes_exist_and_name_retained_models() -> None:
    """A stale allowlist entry would hide a future violation in the same file."""
    retained = retained_models(RETENTION["fr103"], OWNERSHIP["entities"])
    for entry in RETENTION["hardDeleteAllowlist"]:
        path = ROOT / entry["file"]
        component = next(name for name, root in COMPONENTS.items() if root in path.parents)
        app = path.relative_to(COMPONENTS[component]).parts[0]
        assert entry["model"] in retained, entry
        assert entry["reason"].strip(), entry
        assert entry["model"] in queryset_deletes(app, path.read_text(encoding="utf-8")), entry


@pytest.mark.parametrize("component", sorted(COMPONENTS))
def test_no_code_path_hard_deletes_retained_history(component: str) -> None:
    retained = retained_models(RETENTION["fr103"], OWNERSHIP["entities"])
    root = COMPONENTS[component]
    deletes: list[tuple[str, str]] = []
    for path in _source_files(root):
        app = path.relative_to(root).parts[0]
        rel = path.relative_to(ROOT).as_posix()
        deletes += [(model, rel) for model in queryset_deletes(app, path.read_text(encoding="utf-8"))]
    assert delete_violations(deletes, retained, allowlist(RETENTION["hardDeleteAllowlist"])) == []


@pytest.mark.parametrize("component", sorted(COMPONENTS))
def test_no_relation_cascades_deletes_onto_retained_history(component: str) -> None:
    retained = retained_models(RETENTION["fr103"], OWNERSHIP["entities"])
    root = COMPONENTS[component]
    problems: list[str] = []
    for path in root.rglob("models.py"):
        if SKIP_PARTS.intersection(path.relative_to(root).parts):
            continue
        app = path.relative_to(root).parts[0]
        source = path.read_text(encoding="utf-8")
        imports = model_imports(source)
        fields = [
            (owner, field, resolve_target(target, imports, retained), on_delete)
            for owner, field, target, on_delete in relational_fields(app, source)
        ]
        problems += cascade_violations(fields, retained)
    assert problems == []


# --- negative controls -----------------------------------------------------------------------------------------


def test_negative_control_missing_terms_and_unbacked_entities_are_reported() -> None:
    retention = {
        "fr103": {"tickets": ["Ticket"], "trips": ["TripOperationalState"], "notes": ["Ghost"]},
        "derived": {},
    }
    entities = {"Ticket": {"models": ["tickets.Ticket"]}, "TripOperationalState": {"models": []}}
    lifecycles = {"operational": ["Ticket", "TripOperationalState"]}
    problems = coverage_violations(retention, lifecycles, entities)
    assert "FR-103 term without entities: schedules" in problems
    assert "unknown FR-103 term: notes" in problems
    assert "retained entity not in the ownership and lifecycle maps: Ghost" in problems
    assert "retained entity has no stored model and is not declared derived: TripOperationalState" in problems


def test_negative_control_queryset_delete_of_retained_model_is_reported() -> None:
    source = (
        "from tickets.models import Ticket\n"
        "from purchases.models import Purchase as P\n"
        "def purge(ids):\n"
        "    Ticket.objects.filter(id__in=ids).delete()\n"
        "    P.all_objects.select_for_update()[:10].delete()\n"
        "    Scratch.objects.all().delete()\n"
        "    some_instance.delete()\n"
    )
    deletes = [(model, "apps/ticketing-service/tickets/services.py") for model in queryset_deletes("tickets", source)]
    assert [model for model, _ in deletes] == ["tickets.Ticket", "purchases.Purchase", "tickets.Scratch"]
    retained = {"tickets.Ticket", "purchases.Purchase"}
    assert delete_violations(deletes, retained, set()) == [
        "apps/ticketing-service/tickets/services.py hard-deletes retained tickets.Ticket",
        "apps/ticketing-service/tickets/services.py hard-deletes retained purchases.Purchase",
    ]
    # The allowlist is per (model, file): the same delete elsewhere is still reported.
    allowed = {("tickets.Ticket", "apps/ticketing-service/tickets/other.py")}
    assert len(delete_violations(deletes, retained, allowed)) == 2


def test_negative_control_cascade_onto_retained_model_is_reported() -> None:
    source = (
        "from tickets.models import Ticket\n"
        "class Note(BaseModel):\n"
        "    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE)\n"
        "    other = models.ForeignKey('tickets.Ticket', on_delete=models.PROTECT)\n"
    )
    retained = {"tickets.Ticket"}
    imports = model_imports(source)
    fields = [(o, f, resolve_target(t, imports, retained), d) for o, f, t, d in relational_fields("notes", source)]
    assert cascade_violations(fields, retained) == [
        "notes.Note.ticket -> retained tickets.Ticket uses on_delete=CASCADE"
    ]
