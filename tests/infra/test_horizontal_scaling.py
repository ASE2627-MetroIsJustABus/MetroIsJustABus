"""NFR-044 / MET-112: guards for horizontal scaling of the stateless roles (.ai/sdd/specs/horizontal-scaling/)."""

import json
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "deploy/stack/dev.yml"
CHECK = ROOT / "scripts/deploy/check-dev-environment.sh"
EVIDENCE = ROOT / "docs/testing/nfr-044-horizontal-scaling/results.json"
STATELESS = {"core-backend", "ticketing-service", "notification-service", "occupancy-service", "web"}

pytestmark = pytest.mark.req("NFR-044")


def stack_services() -> dict[str, dict]:
    return yaml.safe_load(STACK.read_text(encoding="utf-8"))["services"]


def test_stateless_http_roles_take_their_replica_count_from_api_replicas() -> None:
    scaled = {name for name, svc in stack_services().items() if svc["deploy"]["replicas"] == "${API_REPLICAS:-1}"}
    assert scaled == STATELESS


def test_workers_databases_broker_and_payment_sim_stay_at_one_replica() -> None:
    others = {name: svc["deploy"]["replicas"] for name, svc in stack_services().items() if name not in STATELESS}
    assert set(others) >= {"core-relay", "ticketing-relay", "ticketing-reconciler", "payment-sim", "rabbitmq"}
    assert all(replicas == 1 for replicas in others.values()), others


# Runs the script's own readiness functions with `docker` replaced by a stub: two containers for `metro_two`,
# one for `metro_one`, none otherwise; container c2 fails its probe when MODE=bad.
STUB = """
set -euo pipefail
STACK_NAME=metro; WEB_SERVICE=web
eval "$(sed -n '/^container_ready_status()/,/^# One line per service/p' "$1" | sed '$d')"
docker() {
  case "$1" in
    ps) case "$*" in *metro_two*) printf 'c1\\nc2\\n' ;; *metro_one*) echo c1 ;; esac ;;
    exec) if [[ "$2" == c2 && "${MODE:-}" == bad ]]; then return 1; fi; echo 200 ;;
  esac
}
for service in zero one two; do echo "$service=$(ready_status "$service")"; done
MODE=bad; echo "two-bad=$(ready_status two)"
"""


def test_post_deploy_readiness_probes_every_replica() -> None:
    result = subprocess.run(["bash", "-c", STUB, "stub", str(CHECK)], capture_output=True, text=True, check=True)
    assert result.stdout.splitlines() == [
        "zero=none",
        "one=200",
        "two=200",
        "two-bad=failed (1 of 2 instances)",
    ]


def test_committed_demonstration_evidence() -> None:
    evidence = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    assert evidence["requirement"] == "NFR-044"
    assert evidence["result"] == "passed"
    assert evidence["replica_count_is_a_target"] is False
    for service in ("core-api", "ticketing-api", "notification-api"):
        instances = evidence["1_scale_out"]["after"][service]
        assert len({i["container_id"] for i in instances}) == evidence["replicas_per_api"] == 2
        served = evidence["2_routing"][service]["served_per_instance"]
        assert len(served) == 2 and all(n > 0 for n in served.values())
        assert sum(served.values()) == evidence["2_routing"]["requests_per_api"]
    logout = evidence["3_sessions"]["logout_on_instance_1_seen_by_instance_2"]
    assert (logout["logout_on_instance_1"], logout["session_after_logout_on_instance_2"]) == (204, 401)
    purchase = evidence["4_purchase_idempotency"]
    assert purchase["database"] == {"purchases": 1, "tickets": 1}
    assert purchase["payment"]["charge_count"] == 1
    assert len({a["purchase_id"] for a in purchase["concurrent_answers_per_instance"]}) == 1
    validation = evidence["5_validation"]
    assert validation["accepted_total"] == 1
    assert validation["after"]["remaining_after"] == 0
    assert evidence["6_instance_loss"]["purchase_read_back_from_survivor"]["state"] == "COMPLETED"
    assert evidence["7_concurrent_migrations"]["pending_after_rerun"] == 0
