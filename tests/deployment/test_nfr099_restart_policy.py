"""NFR-099 / NFR-027: every long-running service of the Swarm stack comes back on its own after a host restart.

With `restart_policy: condition: on-failure`, a task stopped cleanly (exit 0, for example by a VM reboot or a
Docker daemon restart) ends as "Complete" and Swarm never replaces it: on 2026-12-10 a reboot of the dev VM left all
16 services at 0/1 and the next deploy failed (the migrate job could not resolve ticketing-db). `condition: any`
restarts such tasks; tasks Swarm stops itself (update, rollback, scale down) are not restarted by either policy.
One-off jobs (the ticketing migrate job) keep `--restart-condition none`.

    uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/deployment -q
"""

from pathlib import Path
from typing import Any  # Any: parsed YAML documents

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DEV_STACK = ROOT / "deploy/stack/dev.yml"
PROD_OVERRIDE = ROOT / "deploy/stack/prod.override.yml"
MIGRATE_JOB = ROOT / "scripts/deploy/run-ticketing-migrations.sh"

pytestmark = [pytest.mark.req("NFR-099"), pytest.mark.req("NFR-027")]


def _services(path: Path) -> dict[str, Any]:
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("services") or {}


DEV_SERVICES = _services(DEV_STACK)


def test_the_dev_stack_has_services() -> None:
    assert DEV_SERVICES, "deploy/stack/dev.yml defines no services"


@pytest.mark.parametrize("name", sorted(DEV_SERVICES))
def test_every_stack_service_restarts_after_a_clean_stop(name: str) -> None:
    policy = (DEV_SERVICES[name].get("deploy") or {}).get("restart_policy") or {}
    assert policy.get("condition") == "any", (
        f"{name}: restart_policy.condition is {policy.get('condition')!r}; a host restart would leave it stopped"
    )


def test_the_prod_override_does_not_narrow_the_restart_policy() -> None:
    for name, spec in _services(PROD_OVERRIDE).items():
        policy = ((spec or {}).get("deploy") or {}).get("restart_policy") or {}
        assert policy.get("condition", "any") == "any", f"prod override narrows {name}'s restart policy"


def test_the_migrate_job_still_runs_once() -> None:
    assert "--restart-condition none" in MIGRATE_JOB.read_text(encoding="utf-8")
