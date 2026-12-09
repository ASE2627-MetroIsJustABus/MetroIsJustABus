"""NFR-011: every committed interface contract is tied to an interaction in the protocol decision record.

Plain pytest, no Django. The interaction table is section "## 2. Interaction table" of
docs/decisions/nfr-011-communication-protocols.md; its Markdown links are resolved relative to that file.

    uv run --with pytest --with pyyaml pytest tests/architecture -q
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / "docs/decisions/nfr-011-communication-protocols.md"
CONTRACT_DIRS = ("contracts/openapi", "contracts/events")
LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")

pytestmark = pytest.mark.req("NFR-011")


def _table() -> str:
    text = RECORD.read_text(encoding="utf-8")
    match = re.search(r"^## 2\. Interaction table\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, f"{RECORD.relative_to(ROOT)} has no '## 2. Interaction table' section"
    return match.group(1)


def _table_contract_paths() -> set[str]:
    """Repository-relative paths of the contract files linked in the interaction table."""
    paths = set()
    for target in LINK.findall(_table()):
        resolved = (RECORD.parent / target).resolve()
        try:
            relative = resolved.relative_to(ROOT).as_posix()
        except ValueError:
            continue
        if relative.startswith("contracts/"):
            paths.add(relative)
    return paths


def _committed_contracts() -> set[str]:
    return {
        path.relative_to(ROOT).as_posix()
        for directory in CONTRACT_DIRS
        for path in (ROOT / directory).iterdir()
        if path.is_file()
    }


def test_the_interaction_table_has_rows_and_contract_links() -> None:
    rows = [line for line in _table().splitlines() if line.startswith("| ") and not line.startswith("| Interaction")]
    assert len(rows) >= 10
    assert _table_contract_paths()


def test_every_committed_contract_is_referenced_by_an_interaction() -> None:
    unreferenced = sorted(_committed_contracts() - _table_contract_paths())
    assert not unreferenced, (
        f"Contract files not tied to any interaction in {RECORD.relative_to(ROOT)} (section 2): {unreferenced}"
    )


def test_every_contract_named_in_the_table_exists() -> None:
    missing = sorted(path for path in _table_contract_paths() if not (ROOT / path).is_file())
    assert not missing, f"Interaction table links contract files that do not exist: {missing}"
