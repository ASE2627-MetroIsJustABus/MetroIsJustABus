# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-071 / MET-126: health and metrics endpoints on the disposable MET-83 stack, healthy and with the
ticketing database stopped.

Reuses run_distributed_architecture.demonstrate() to build, start, verify and tear down the stack. Endpoints are
called from inside the service containers (localhost:8000), the way a scraper on the internal network would, and
the web app through its published port. Results go to --out/results.json; no secrets are read or written.

    uv run tests/system/run_health_metrics.py --out docs/testing/nfr-071-health-metrics
"""

import argparse
import json
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence
from urllib.error import HTTPError
from urllib.request import urlopen

from run_distributed_architecture import demonstrate, require

MARKER = "NFR071_JSON="
SERVICES = ("core-api", "ticketing-api", "notification-api", "payment-sim")
# Runs inside a service container: GET each path on localhost:8000, report status, timing and a body excerpt.
PROBE = """
import json, sys, time, urllib.request, urllib.error
out = {}
for path in sys.argv[1:]:
    started = time.monotonic()
    try:
        with urllib.request.urlopen("http://localhost:8000" + path, timeout=15) as r:
            status, body = r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        status, body = e.code, e.read().decode()
    except Exception as e:
        status, body = None, type(e).__name__
    out[path] = {"status": status, "elapsed_s": round(time.monotonic() - started, 3), "body": body}
print("NFR071_JSON=" + json.dumps(out))
"""


class Stack:
    def __init__(self, project: str) -> None:
        self.project = project

    def container(self, service: str) -> str:
        out = self.docker(
            "ps", "-aq",
            "--filter", f"label=com.docker.compose.project={self.project}",
            "--filter", f"label=com.docker.compose.service={service}",
        )  # fmt: skip
        require(bool(out), f"No container for {service}")
        return out.splitlines()[0]

    @staticmethod
    def docker(*args: str, timeout: int = 180) -> str:
        result = subprocess.run(("docker", *args), capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError(f"docker {args[0]} failed ({result.returncode}): {result.stderr[-2000:]}")
        return result.stdout.strip()

    def probe(self, service: str, *paths: str) -> dict[str, Any]:
        out = self.docker("exec", self.container(service), "python", "-c", PROBE, *paths)
        return json.loads(next(line.removeprefix(MARKER) for line in out.splitlines() if line.startswith(MARKER)))


def samples(text: str, *prefixes: str) -> dict[str, float]:
    """Metric samples whose name starts with one of the prefixes (comment lines skipped)."""
    found: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith(prefixes):
            name, _, value = line.rpartition(" ")
            found[name] = float(value)
    return found


def live_requests(text: str) -> float:
    """Total GET requests counted for the live view (all workers, multiprocess mode)."""
    return sum(
        value
        for name, value in samples(text, "django_http_requests_total_by_view_transport_method_total").items()
        if "live" in name and 'method="GET"' in name
    )


def scenarios(out_dir: Path, project: str) -> None:
    stack = Stack(project)
    results: dict[str, Any] = {"started_at": datetime.now(UTC).isoformat(), "project": project, "healthy": {}}

    for service in SERVICES:
        probe = stack.probe(service, "/health/live", "/health/ready", "/metrics")
        metrics = probe.pop("/metrics")
        text = metrics["body"]
        results["healthy"][service] = {
            "live": {k: probe["/health/live"][k] for k in ("status", "body")},
            "ready": {k: probe["/health/ready"][k] for k in ("status", "body")},
            "metrics_status": metrics["status"],
            "http_families_present": {
                family: family in text
                for family in (
                    "django_http_requests_total_by_view_transport_method_total",
                    "django_http_responses_total_by_status_view_method_total",
                    "django_http_requests_latency_seconds_by_view_method_bucket",
                )
            },
            "service_gauges": samples(text, "outbox_", "notification_"),
            "multiproc_files": stack.docker(
                "exec", stack.container(service), "sh", "-c", "ls /tmp/prometheus-multiproc | wc -l"
            ),
        }

    # Multiprocess aggregation: 20 requests spread over the 2 gunicorn workers, then several scrapes.
    before = live_requests(stack.probe("ticketing-api", "/metrics")["/metrics"]["body"])
    stack.probe("ticketing-api", *["/health/live"] * 20)
    scrapes = [live_requests(stack.probe("ticketing-api", "/metrics")["/metrics"]["body"]) for _ in range(5)]
    results["multiprocess_ticketing"] = {"live_requests_before": before, "after_20_requests_5_scrapes": scrapes}

    # Web app (nginx): /metrics is not proxied to a backend; stub_status is served to private networks.
    port = stack.docker("port", stack.container("web"), "8080").splitlines()[0].rsplit(":", 1)[1]
    web: dict[str, Any] = {}
    for path in ("/health/live", "/health/ready", "/metrics", "/metrics/nginx"):
        try:
            with urlopen(f"http://127.0.0.1:{port}{path}", timeout=15) as response:  # noqa: S310  # local stack
                status, body = response.status, response.read().decode(errors="replace")
        except HTTPError as error:
            status, body = error.code, error.read().decode(errors="replace")
        web[path] = {
            "status": status,
            "is_prometheus_text": "# TYPE" in body,
            "is_html": body.lstrip().lower().startswith("<!doctype html"),
            "excerpt": body[:120] if path != "/metrics" else body[:40],
        }
    results["web_nginx_from_host"] = web

    # RabbitMQ built-in Prometheus plugin, scraped from the stack network (port 15692 is not published).
    rabbit = stack.docker(
        "exec", stack.container("ticketing-api"), "python", "-c",
        "import urllib.request as u;"
        "a=u.urlopen('http://rabbitmq:15692/metrics',timeout=10).read().decode();"
        "d=u.urlopen('http://rabbitmq:15692/metrics/detailed?family=queue_coarse_metrics',timeout=10).read().decode();"
        f"print('{MARKER}'+__import__('json').dumps({{'aggregated_ok':'rabbitmq_' in a,"
        "'queue_depth_lines':[l for l in d.splitlines() if l.startswith('rabbitmq_detailed_queue_messages{')]}))",
    )  # fmt: skip
    results["rabbitmq_prometheus"] = json.loads(
        next(line.removeprefix(MARKER) for line in rabbit.splitlines() if line.startswith(MARKER))
    )

    # Failure: stop the ticketing database. Live stays 200, ready says which dependency, metrics still answer.
    stack.docker("stop", stack.container("ticketing-db"))
    stopped = stack.probe("ticketing-api", "/health/live", "/health/ready", "/health/ready", "/metrics")
    text = stopped["/metrics"]["body"]
    results["ticketing_db_stopped"] = {
        "live": {k: stopped["/health/live"][k] for k in ("status", "elapsed_s", "body")},
        "ready": {k: stopped["/health/ready"][k] for k in ("status", "elapsed_s", "body")},
        "metrics_status": stopped["/metrics"]["status"],
        "service_gauges": samples(text, "outbox_"),
        "ready_503_responses": {
            name: value
            for name, value in samples(text, "django_http_responses_total_by_status_view_method_total").items()
            if 'status="503"' in name
        },
        "other_services_ready": {
            s: stack.probe(s, "/health/ready")["/health/ready"]["status"] for s in SERVICES if s != "ticketing-api"
        },
    }
    stack.docker("start", stack.container("ticketing-db"))
    started = time.monotonic()
    while time.monotonic() - started < 120:
        if stack.probe("ticketing-api", "/health/ready")["/health/ready"]["status"] == 200:
            break
        time.sleep(0.5)
    recovered = stack.probe("ticketing-api", "/health/ready", "/metrics")
    results["ticketing_db_restarted"] = {
        "ready_after_start_s": round(time.monotonic() - started, 1),
        "ready": {k: recovered["/health/ready"][k] for k in ("status", "body")},
        "service_gauges": samples(recovered["/metrics"]["body"], "outbox_"),
    }
    results["finished_at"] = datetime.now(UTC).isoformat()
    text_out = json.dumps(results, indent=2)
    (out_dir / "results.json").write_text(text_out + "\n", encoding="utf-8")
    print(text_out, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "results.json").exists(), "Choose a new --out directory; evidence is never overwritten")
    # The runner's own evidence holds a SHA-256 source manifest that gitleaks reports as generic API keys,
    # so it is written outside the committed evidence folder.
    stack_evidence = Path(tempfile.mkdtemp(prefix="nfr071-")) / "stack-evidence.json"
    print(f"MET-83 stack evidence: {stack_evidence}", flush=True)
    demonstrate(stack_evidence, after=lambda project: scenarios(out, project))
