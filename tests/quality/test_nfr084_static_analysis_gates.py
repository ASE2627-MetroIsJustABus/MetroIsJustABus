"""NFR-084: static analysis and code-quality checks run on every change, and a violation fails the gate.

The gate commands are read from .github/workflows/ci.yml and run unchanged on a temporary tree that holds the
repository's ruff.toml and one seeded file. Each seeded violation must fail its gate, and the same tree without the
violation must pass, so the failure comes from the violation and not from the environment. Weakening a gate in
ci.yml (``--exit-zero``, a dropped rule, a removed step, a gate that `build-images` no longer needs) fails a test.

    uv run --no-project --python 3.13 --with pytest --with pyyaml \
        python -m pytest tests/quality -o 'markers=req: Requirement traceability' -q

Needs `uvx` on PATH (CI: astral-sh/setup-uv). See docs/testing/nfr-084-static-analysis.md.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
CI_CHECK = (ROOT / "scripts/ci-check.sh").read_text(encoding="utf-8")
RUFF_VERSION = "0.16.9"

pytestmark = pytest.mark.req("NFR-084")

CLEAN = 'import os\n\n\ndef home() -> str:\n    return os.environ.get("HOME", "")\n'


def _step(job: str, name_prefix: str) -> str:
    """Return the `run` command of the step in `job` whose name starts with `name_prefix`."""
    steps = [s for s in CI["jobs"][job]["steps"] if str(s.get("name", "")).startswith(name_prefix)]
    assert len(steps) == 1, f"expected one step '{name_prefix}...' in job {job}, found {len(steps)}"
    return str(steps[0]["run"]).strip()


RUFF_LINT = _step("lint", "Ruff lint")
RUFF_FORMAT = _step("lint", "Ruff format check")
BANDIT = _step("security", "bandit")


def _run_gate(command: str, tree: Path) -> subprocess.CompletedProcess[str]:
    # The command comes from the versioned ci.yml, not from user input; CI runs it with bash too.
    return subprocess.run(["bash", "-c", command], cwd=tree, capture_output=True, text=True, timeout=600, check=False)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A minimal checkout: the repository's ruff.toml and the folders the gates scan."""
    shutil.copy(ROOT / "ruff.toml", tmp_path / "ruff.toml")
    for folder in ("apps/demo", "simulators", "packages"):
        (tmp_path / folder).mkdir(parents=True)
    return tmp_path


def _seed(tree: Path, relpath: str, source: str) -> None:
    target = tree / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")


def test_gates_are_pinned_and_cannot_be_turned_into_warnings() -> None:
    for command in (RUFF_LINT, RUFF_FORMAT, BANDIT):
        assert "--exit-zero" not in command and "|| true" not in command, command
    assert RUFF_LINT.startswith(f"uvx ruff@{RUFF_VERSION} check ."), RUFF_LINT
    assert RUFF_FORMAT == f"uvx ruff@{RUFF_VERSION} format --check .", RUFF_FORMAT
    assert BANDIT.startswith("uvx bandit==1.9.4 -r apps simulators packages -lll -ii"), BANDIT
    # The local runner (AGENTS.md) uses the same pinned versions.
    assert f"uvx ruff@{RUFF_VERSION} check ." in CI_CHECK
    assert f"uvx ruff@{RUFF_VERSION} format --check ." in CI_CHECK
    assert "uvx bandit==1.9.4 " in CI_CHECK
    # No CI step runs an unpinned ruff.
    assert not re.search(r"uvx ruff(?!@)", (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))


def test_static_analysis_gates_block_the_image_build() -> None:
    needs = set(CI["jobs"]["build-images"]["needs"])
    # `security` (bandit, Trivy) is not in `needs`: whether the build waits for it is an open team decision
    # (docs/testing/nfr-055-security.md). It still fails its own check on the PR.
    assert {"lint", "secret-scan", "contracts", "quality-gate-selftest"} <= needs
    # PyYAML reads the bare key `on` as the boolean True (YAML 1.1).
    assert set(CI[True]) == {"pull_request", "push"}, "the gates must run on every PR and every push to main"
    for job in ("lint", "security", "secret-scan", "contracts", "quality-gate-selftest"):
        assert "if" not in CI["jobs"][job], f"{job} must not be conditional"


def test_ruff_rule_set_still_covers_the_seeded_violations() -> None:
    selected = (ROOT / "ruff.toml").read_text(encoding="utf-8")
    for rule in ('"F"', '"I"', '"E9"'):
        assert rule in selected, f"ruff.toml no longer selects {rule}"


def test_clean_tree_passes_every_gate(tree: Path) -> None:
    _seed(tree, "apps/demo/clean.py", CLEAN)
    for command in (RUFF_LINT, RUFF_FORMAT, BANDIT):
        result = _run_gate(command, tree)
        assert result.returncode == 0, f"{command}\n{result.stdout}\n{result.stderr}"


@pytest.mark.parametrize(
    ("rule", "source"),
    [
        ("F401", 'import os\nimport sys\n\n\ndef home() -> str:\n    return os.environ.get("HOME", "")\n'),
        ("F821", "def total() -> int:\n    return undefined_name + 1\n"),
        ("I001", 'import sys\nimport os\n\n\ndef home() -> str:\n    return os.environ.get("HOME", sys.prefix)\n'),
    ],
    ids=["F401-unused-import", "F821-undefined-name", "I001-unsorted-imports"],
)
def test_ruff_lint_gate_fails_on_a_seeded_violation(tree: Path, rule: str, source: str) -> None:
    _seed(tree, "apps/demo/violation.py", source)
    result = _run_gate(RUFF_LINT, tree)
    assert result.returncode == 1, f"{result.stdout}\n{result.stderr}"
    # GitHub annotation format: the finding is reported on the file and line of the change.
    assert re.search(r"::error title=ruff \(%s\),file=.*violation\.py,line=\d+" % rule, result.stdout), result.stdout
    assert rule in result.stdout


def test_ruff_format_gate_fails_on_unformatted_code(tree: Path) -> None:
    _seed(tree, "apps/demo/unformatted.py", "def f( a,b ):\n  return {'a':a,'b':b}\n")
    result = _run_gate(RUFF_FORMAT, tree)
    assert result.returncode == 1, f"{result.stdout}\n{result.stderr}"
    assert "unformatted.py" in result.stdout + result.stderr


def test_bandit_gate_fails_on_a_high_severity_finding(tree: Path) -> None:
    # B324: MD5 for a security purpose, HIGH severity and HIGH confidence.
    _seed(
        tree,
        "apps/demo/weak_hash.py",
        "import hashlib\n\n\ndef digest(data: bytes) -> str:\n    return hashlib.md5(data).hexdigest()\n",
    )
    result = _run_gate(BANDIT, tree)
    assert result.returncode == 1, f"{result.stdout}\n{result.stderr}"
    assert "B324" in result.stdout


@pytest.mark.parametrize(
    ("relpath", "source"),
    [
        # B307 eval is MEDIUM severity: reported in the uploaded bandit report, below the gate's HIGH threshold.
        ("apps/demo/medium.py", "def calc(expr: str) -> object:\n    return eval(expr)\n"),
        # Test code is excluded from bandit (asserts and fixture passwords would flood it).
        ("apps/demo/tests/weak_hash.py", "import hashlib\n\nDIGEST = hashlib.md5(b'x').hexdigest()\n"),
    ],
    ids=["medium-severity-below-threshold", "tests-folder-excluded"],
)
def test_bandit_threshold_and_exclusions_are_as_documented(tree: Path, relpath: str, source: str) -> None:
    _seed(tree, relpath, source)
    result = _run_gate(BANDIT, tree)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
