"""NFR-087 (MET-136): rules of the traceability matrix generator, scripts/traceability/build_matrix.py.

Nothing is invented: a link exists only where the repository shows it, otherwise the cell says Pending, or N/A with
a stated reason for requirements that are never deployed.

    uv run --no-project --python 3.13 --with pytest python -m pytest tests/traceability -q
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("build_matrix", ROOT / "scripts/traceability/build_matrix.py")
assert _spec is not None and _spec.loader is not None
bm = importlib.util.module_from_spec(_spec)
sys.modules["build_matrix"] = bm  # dataclasses resolve their module while the file executes
_spec.loader.exec_module(bm)

pytestmark = pytest.mark.req("NFR-087")

STACK = """
services:
  core-db:
    image: postgres:17
  core-backend:
    image: ghcr.io/${REPO}/core-backend:${TAG}
  core-relay:
    image: ghcr.io/${REPO}/core-backend:${TAG}
  notification-service:
    image: ghcr.io/${REPO}/notification-service:${TAG}
  payment-sim:
    image: ghcr.io/${REPO}/payment-sim:${TAG}
  web:
    image: ghcr.io/${REPO}/web:${TAG}
networks:
  default:
    driver: overlay
"""
PROD = """
services:
  core-backend:
    environment:
      JWT_ISSUER: metro-prod
"""
LATEST = "a" * 40
RECORD = {"environment": "dev", "path": "docs/x/deployment-record.json", "revisions": {"core-backend": "b" * 40}}


def test_evidence_docs_are_found_by_file_name_as_well_as_by_mention() -> None:
    paths = [
        "docs/testing/nfr-052-tls.md",
        "docs/testing/nfr-052-tls/live-check.txt",  # not a Markdown evidence doc
        "docs/testing/fr-009-trip-detail.md",
        "docs/testing/fr-0091-other.md",  # FR-0091 is not FR-009
        "docs/testing/nfr-056-personal-data.md",
    ]
    assert bm.named_docs("NFR-052", paths) == {"docs/testing/nfr-052-tls.md"}
    assert bm.named_docs("FR-009", paths) == {"docs/testing/fr-009-trip-detail.md"}
    assert bm.named_docs("NFR-099", paths) == set()


def test_the_stack_services_are_mapped_to_their_built_images() -> None:
    assert bm.stack_services(STACK) == {
        "core-backend": "core-backend",
        "core-relay": "core-backend",
        "notification-service": "notification-service",
        "payment-sim": "payment-sim",
        "web": "web",
    }
    assert bm.override_services(PROD) == {"core-backend"}


def test_deployment_config_lists_where_the_components_run() -> None:
    dev, prod = bm.stack_services(STACK), bm.override_services(PROD)
    config = bm.deployment_config("FR-023", ["core-backend", "notification-service"], dev, prod)
    assert "deploy/stack/dev.yml: core-backend, core-relay, notification-service" in config
    assert "deploy/stack/prod.override.yml: core-backend" in config
    assert ".github/workflows/ci.yml (deploy-dev)" in config
    assert ".github/workflows/promote-prod.yml (deploy-prod)" in config
    assert "apps/web/nginx.conf" not in config
    web = bm.deployment_config("FR-024", ["web"], dev, prod)
    assert "deploy/stack/dev.yml: web" in web and "apps/web/nginx.conf" in web
    assert "payment-sim" in bm.deployment_config("FR-037", ["simulators"], dev, prod)


@pytest.mark.parametrize(
    "rid,reason",
    [("A-09", "decision record"), ("NFR-110", "AI-evidence"), ("NFR-114", "AI-evidence")],
)
def test_process_and_decision_requirements_get_an_explicit_not_applicable_reason(rid: str, reason: str) -> None:
    config = bm.deployment_config(rid, ["core-backend"], bm.stack_services(STACK), set())
    assert config.startswith("N/A: ") and reason in config


def test_a_requirement_with_no_deployable_component_stays_pending_not_invented() -> None:
    assert bm.deployment_config("NFR-087", [], bm.stack_services(STACK), set()) == "Pending"


def test_deployed_version_stays_pending_without_a_dev_or_prod_record() -> None:
    def contains(commit: str, revision: str) -> bool:
        return True

    assert bm.deployed_version(LATEST, ["core-backend"], [], contains) == "Pending"
    local = {**RECORD, "environment": "local-met83"}
    assert bm.deployed_version(LATEST, ["core-backend"], [local], contains) == "Pending"
    assert bm.deployed_version(None, ["core-backend"], [RECORD], contains) == "Pending"  # no Req: commit
    assert bm.deployed_version(LATEST, ["web"], [RECORD], contains) == "Pending"  # component not in the record


def test_deployed_version_is_filled_from_a_dev_record_that_contains_the_commit() -> None:
    assert bm.deployed_version(LATEST, ["core-backend"], [RECORD], lambda c, r: True) == (
        f"dev {'b' * 12} (docs/x/deployment-record.json)"
    )
    assert bm.deployed_version(LATEST, ["core-backend"], [RECORD], lambda c, r: False) == "Pending"


def test_only_dev_and_prod_records_are_read_from_the_repository() -> None:
    sha = subprocess.run(
        ("git", "-C", str(ROOT), "rev-parse", "HEAD"), capture_output=True, text=True, check=True
    ).stdout.strip()
    records = bm.deployment_records(sha)
    assert all(record["environment"] in ("dev", "prod") for record in records)


def test_a_build_at_the_source_commit_links_the_new_evidence_docs() -> None:
    sha = subprocess.run(
        ("git", "-C", str(ROOT), "rev-parse", "HEAD"), capture_output=True, text=True, check=True
    ).stdout.strip()
    _, rows = bm.build(sha)
    by_id = {row.rid: row for row in rows}
    assert "docs/testing/nfr-056-personal-data.md" in by_id["NFR-056"].evidence
    assert "docs/testing/fr-009-trip-detail.md" in by_id["FR-009"].evidence
    assert by_id["A-09"].deployment.startswith("N/A: ")
    assert by_id["FR-023"].deployment.startswith("deploy/stack/dev.yml: ")
    assert all(row.deployed == "Pending" for row in rows), "no dev/prod deployment record is committed yet"
