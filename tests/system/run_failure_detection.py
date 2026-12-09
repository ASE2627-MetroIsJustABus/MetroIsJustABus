# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-072 / MET-127: detect and diagnose the failure of a single component with Prometheus, on the disposable
MET-83 stack.

Reuses run_distributed_architecture.demonstrate() (its `after(project)` hook) to build, start, verify and tear down
the stack. On the healthy stack it starts, on the stack network:
- metrics-gateway (nginx, observability/prometheus/metrics-gateway.conf);
- nginx-exporter, for the web app's stub_status;
- Prometheus with observability/prometheus/ mounted read-only and 7 days retention.

Then:
(a) stop ticketing-db: OutboxMetricsUnavailable must fire for ticketing-service only; diagnose with metrics,
    /health/ready and ticketing logs by correlation_id; start the database; the alert must resolve;
(b) stop notification-consumer and make a real purchase: QueueBacklog must fire for notification-service.events;
    restart the consumer; the alert must resolve and the purchase must be followed across services by correlation_id.

Alerts come from /api/v1/alerts and series from /api/v1/query_range (the retained telemetry). The three helper
containers are removed at the end. Results go to --out/results.json. No secret is read or written: the throw-away
passenger password lives in memory only, and log lines containing "@" are dropped from the evidence.

    uv run tests/system/run_failure_detection.py --out docs/testing/nfr-072-failure-detection
"""

import argparse
import json
import secrets
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from run_distributed_architecture import demonstrate, require

ROOT = Path(__file__).resolve().parents[2]
PROM_DIR = ROOT / "observability/prometheus"
PROMETHEUS_IMAGE = "prom/prometheus:v3.5.0"
GATEWAY_IMAGE = "nginx:1.27-alpine"
EXPORTER_IMAGE = "nginx/nginx-prometheus-exporter:1.4.2"
LOG_SERVICES = ("ticketing-api", "payment-sim", "relay", "notification-consumer", "notification-api")
READY_PROBE = (
    "import urllib.request,urllib.error\n"
    "try:\n r=urllib.request.urlopen('http://localhost:8000/health/ready',timeout=10);print(r.status,r.read().decode())\n"
    "except urllib.error.HTTPError as e:\n print(e.code,e.read().decode())"
)


def now() -> str:
    return datetime.now(UTC).isoformat()


def docker(*args: str, timeout: int = 120, check: bool = True) -> str:
    result = subprocess.run(("docker", *args), capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"docker {args[0]} failed ({result.returncode}): {result.stderr[-1500:]}")
    return (result.stdout + (result.stderr if not check else "")).strip()


class Stack:
    def __init__(self, project: str) -> None:
        self.project = project
        self.network = f"{project}_default"

    def container(self, service: str) -> str:
        out = docker(
            "ps", "-aq",
            "--filter", f"label=com.docker.compose.project={self.project}",
            "--filter", f"label=com.docker.compose.service={service}",
        )  # fmt: skip
        require(bool(out), f"No container for {service}")
        return out.splitlines()[0]

    def port(self, container: str, private: str) -> str:
        return docker("port", container, private).splitlines()[0].rsplit(":", 1)[1]

    def ready(self, service: str) -> dict[str, Any]:
        out = docker("exec", self.container(service), "python", "-c", READY_PROBE, check=False)
        status, _, body = out.partition(" ")
        return {"status": int(status) if status.isdigit() else status, "body": body}

    def logs(self, service: str, since: str, needle: str | None = None, limit: int = 12) -> list[str]:
        raw = docker("logs", "--since", since, self.container(service), check=False)
        lines = [line for line in raw.splitlines() if "@" not in line]  # never keep an address
        if needle:
            lines = [line for line in lines if needle in line]
        return [line[:400] for line in lines[-limit:]]


class Prometheus:
    def __init__(self, port: str) -> None:
        self.base = f"http://127.0.0.1:{port}"

    def get(self, path: str, **params: str) -> Any:
        url = self.base + path + ("?" + urlencode(params) if params else "")
        with urlopen(url, timeout=10) as response:  # noqa: S310  # local Prometheus
            return json.loads(response.read().decode())["data"]

    def alerts(self, name: str | None = None) -> list[dict[str, Any]]:
        found = self.get("/api/v1/alerts")["alerts"]
        return [a for a in found if name is None or a["labels"]["alertname"] == name]

    def value(self, query: str) -> list[dict[str, Any]]:
        return [
            {"labels": r["metric"], "value": r["value"][1]} for r in self.get("/api/v1/query", query=query)["result"]
        ]

    def series(self, query: str, start: float, end: float) -> list[dict[str, Any]]:
        data = self.get("/api/v1/query_range", query=query, start=str(start), end=str(end), step="5")
        return [{"labels": r["metric"], "values": r["values"]} for r in data["result"]]


def wait(check: Callable[[], Any], what: str, timeout: float = 240, interval: float = 2) -> tuple[Any, float]:
    started = time.monotonic()
    while True:
        result = check()
        if result:
            return result, round(time.monotonic() - started, 1)
        require(time.monotonic() - started < timeout, f"Timed out waiting for {what}")
        time.sleep(interval)


def http(base: str, method: str, path: str, body: dict | None = None, **headers: str) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    request = Request(base + path, data=data, method=method, headers={"Content-Type": "application/json", **headers})
    try:
        with urlopen(request, timeout=20) as response:  # noqa: S310  # local stack
            return response.status, json.loads(response.read().decode() or "null")
    except HTTPError as error:
        text = error.read().decode()
        try:
            return error.code, json.loads(text)
        except ValueError:
            return error.code, text[:300]
    except (URLError, TimeoutError, OSError) as error:
        return 0, type(error).__name__


def alert_state(prom: Prometheus, name: str, **labels: str) -> str | None:
    for alert in prom.alerts(name):
        if all(alert["labels"].get(k) == v for k, v in labels.items()):
            return alert["state"]
    return None


def scenarios(out_dir: Path, project: str) -> None:
    stack = Stack(project)
    run = uuid.uuid4().hex[:8]
    helpers: list[str] = []
    results: dict[str, Any] = {
        "requirement": "NFR-072",
        "environment": "disposable local Docker Compose (MET-83 stack); NOT shared dev",
        "project": project,
        "images": {"prometheus": PROMETHEUS_IMAGE, "gateway": GATEWAY_IMAGE, "nginx_exporter": EXPORTER_IMAGE},
        "prometheus_flags": ["--storage.tsdb.retention.time=7d"],
        "started_at": now(),
    }
    try:
        helpers.append(
            docker(
                "run",
                "-d",
                "--name",
                f"{project}-metrics-gateway",
                "--network",
                stack.network,
                "--network-alias",
                "metrics-gateway",
                "-v",
                f"{(PROM_DIR / 'metrics-gateway.conf').as_posix()}:/etc/nginx/conf.d/default.conf:ro",
                GATEWAY_IMAGE,
            )  # fmt: skip
        )
        helpers.append(
            docker(
                "run",
                "-d",
                "--name",
                f"{project}-nginx-exporter",
                "--network",
                stack.network,
                "--network-alias",
                "nginx-exporter",
                EXPORTER_IMAGE,
                "--nginx.scrape-uri=http://web:8080/metrics/nginx",
            )  # fmt: skip
        )
        prom_id = docker(
            "run", "-d", "--name", f"{project}-prometheus", "--network", stack.network, "-p", "127.0.0.1::9090",
            "-v", f"{PROM_DIR.as_posix()}:/etc/prometheus:ro", PROMETHEUS_IMAGE,
            "--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.path=/prometheus",
            "--storage.tsdb.retention.time=7d",
        )  # fmt: skip
        helpers.append(prom_id)
        prom = Prometheus(stack.port(prom_id, "9090"))
        web = "http://127.0.0.1:" + stack.port(stack.container("web"), "8080")

        def all_up() -> list[dict[str, Any]] | None:
            try:
                targets = prom.get("/api/v1/targets")["activeTargets"]
            except (URLError, OSError, ValueError):
                return None
            return targets if targets and all(t["health"] == "up" for t in targets) else None

        targets, waited = wait(all_up, "all Prometheus targets up", timeout=120)
        results["targets_up"] = {
            "waited_s": waited,
            "targets": sorted(f"{t['labels']['job']} {t['scrapeUrl']}" for t in targets),
        }
        results["baseline_alerts"] = prom.alerts()
        require(not [a for a in results["baseline_alerts"] if a["state"] == "firing"], "Alerts firing at baseline")

        # (a) Ticketing database fails.
        a: dict[str, Any] = {"component": "ticketing-db", "events": {}}
        t0 = time.time()
        a["events"]["inject"] = now()
        docker("stop", stack.container("ticketing-db"))
        corr = f"nfr072-db-{run}"
        status, body = http(web, "GET", "/api/ticketing/v1/ticket-types?limit=1", **{"X-Correlation-Id": corr})
        a["request_during_failure"] = {"correlation_id": corr, "status": status, "body": body}
        _, a["pending_after_s"] = wait(
            lambda: alert_state(prom, "OutboxMetricsUnavailable", job="ticketing-service"), "alert pending"
        )
        a["events"]["alert_pending"] = now()
        _, firing_wait = wait(
            lambda: alert_state(prom, "OutboxMetricsUnavailable", job="ticketing-service") == "firing", "alert firing"
        )
        a["events"]["alert_firing"] = now()
        a["firing_after_inject_s"] = round(time.time() - t0, 1)
        a["alerts_at_firing"] = [
            {"labels": x["labels"], "state": x["state"], "summary": x["annotations"]["summary"]} for x in prom.alerts()
        ]
        # Diagnosis, as in docs/operations/runbook.md#outboxmetricsunavailable.
        a["diagnosis"] = {
            "metric_outbox_metrics_available": prom.value("outbox_metrics_available"),
            "metric_up": prom.value('up{job=~"ticketing-service|core-backend|notification-service|payment-sim"}'),
            "ticketing_health_ready": stack.ready("ticketing-api"),
            "ticketing_logs_for_correlation_id": stack.logs("ticketing-api", a["events"]["inject"], corr),
            "ticketing_db_container_state": docker(
                "inspect", "--format", "{{.State.Status}} exit={{.State.ExitCode}}", stack.container("ticketing-db")
            ),
        }
        # Recovery.
        a["events"]["recover"] = now()
        docker("start", stack.container("ticketing-db"))
        _, a["ready_after_recover_s"] = wait(lambda: stack.ready("ticketing-api")["status"] == 200, "ticketing ready")
        _, a["resolved_after_recover_s"] = wait(
            lambda: alert_state(prom, "OutboxMetricsUnavailable", job="ticketing-service") is None, "alert resolved"
        )
        a["events"]["alert_resolved"] = now()
        t1 = time.time()
        a["telemetry"] = {
            "outbox_metrics_available": prom.series("outbox_metrics_available", t0 - 30, t1),
            "up": prom.series("up", t0 - 30, t1),
            "ALERTS": prom.series("ALERTS", t0 - 30, t1),
        }
        results["a_ticketing_db_failure"] = a

        # (b) Notification consumer stops; a real purchase queues a TicketPurchased message.
        b: dict[str, Any] = {"component": "notification-consumer", "events": {}}
        consumer = stack.container("notification-consumer")
        t2 = time.time()
        b["events"]["inject"] = now()
        docker("stop", consumer)
        password = "nfr072-" + secrets.token_hex(12)  # in memory only
        email = f"nfr072-{run}@example.invalid"
        reg_status, _ = http(
            web, "POST", "/api/core/v1/auth/register", {"email": email, "password": password, "fullName": "NFR072 Test"}
        )
        login_status, login = http(web, "POST", "/api/core/v1/auth/login", {"email": email, "password": password})
        require(login_status == 200, f"login failed: {login_status}")
        token = login["accessToken"]
        _, catalogue = http(web, "GET", "/api/ticketing/v1/ticket-types")
        ticket_type = catalogue["results"][0]
        corr_b = f"nfr072-queue-{run}"
        status, purchase = http(
            web, "POST", "/api/ticketing/v1/purchases",
            {"ticketTypeId": ticket_type["id"], "expectedPriceCents": ticket_type["priceCents"],
             "paymentMethodToken": "sim_approve"},
            **{"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4()), "X-Correlation-Id": corr_b},
        )  # fmt: skip
        b["purchase"] = {
            "register_status": reg_status,
            "login_status": login_status,
            "purchase_status": status,
            "purchase_id": purchase.get("id") if isinstance(purchase, dict) else None,
            "correlation_id": corr_b,
        }
        require(status in (201, 202), f"purchase failed: {status} {purchase}")
        q = {"queue": "notification-service.events"}
        _, b["pending_after_s"] = wait(lambda: alert_state(prom, "QueueBacklog", **q), "QueueBacklog pending")
        b["events"]["alert_pending"] = now()
        wait(lambda: alert_state(prom, "QueueBacklog", **q) == "firing", "QueueBacklog firing")
        b["events"]["alert_firing"] = now()
        b["firing_after_inject_s"] = round(time.time() - t2, 1)
        b["diagnosis"] = {
            "metric_queue_messages": prom.value("rabbitmq_detailed_queue_messages"),
            "consumer_container_state": docker(
                "inspect", "--format", "{{.State.Status}} exit={{.State.ExitCode}}", consumer
            ),
            "relay_logs_for_correlation_id": stack.logs("relay", b["events"]["inject"], corr_b),
            "alerts_at_firing": [
                {"labels": x["labels"], "state": x["state"], "summary": x["annotations"]["summary"]}
                for x in prom.alerts()
            ],
        }
        b["events"]["recover"] = now()
        docker("start", consumer)
        _, b["resolved_after_recover_s"] = wait(
            lambda: alert_state(prom, "QueueBacklog", **q) is None, "QueueBacklog resolved"
        )
        b["events"]["alert_resolved"] = now()
        b["queue_after_recovery"] = prom.value('rabbitmq_detailed_queue_messages{queue="notification-service.events"}')
        b["correlation_across_services"] = {
            service: stack.logs(service, b["events"]["inject"], corr_b, limit=4) for service in LOG_SERVICES
        }
        t3 = time.time()
        b["telemetry"] = {
            "rabbitmq_detailed_queue_messages": prom.series("rabbitmq_detailed_queue_messages", t2 - 30, t3),
            "ALERTS": prom.series("ALERTS", t2 - 30, t3),
        }
        results["b_notification_consumer_failure"] = b
        results["final_alerts"] = prom.alerts()
        results["result"] = "passed"
    except Exception as exc:  # noqa: BLE001  # keep partial evidence, then fail the run
        results["result"] = "failed"
        results["error"] = str(exc)[-2000:]
        raise
    finally:
        for helper in helpers:
            docker("rm", "-f", "-v", helper, check=False)
        results["helpers_removed"] = len(helpers)
        results["finished_at"] = now()
        text = json.dumps(results, indent=2)
        (out_dir / "results.json").write_text(text + "\n", encoding="utf-8")
        print(f"Evidence: {out_dir / 'results.json'} ({results.get('result')})", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "results.json").exists(), "Choose a new --out directory; evidence is never overwritten")
    # The runner's own evidence holds a SHA-256 source manifest that gitleaks reports as generic API keys,
    # so it is written outside the committed evidence folder.
    stack_evidence = Path(tempfile.mkdtemp(prefix="nfr072-")) / "stack-evidence.json"
    print(f"MET-83 stack evidence: {stack_evidence}", flush=True)
    demonstrate(stack_evidence, after=lambda project: scenarios(out, project))
