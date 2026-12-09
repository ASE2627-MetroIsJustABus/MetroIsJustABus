# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-003 / MET-85: build, deploy and restart ticketing-service alone on the disposable MET-83 stack.

Reuses run_distributed_architecture.demonstrate() to build, start, verify and tear down the stack, then on the
healthy stack:
1. build: rebuild only the ticketing image, with a harmless label so its image id changes;
2. deploy: recreate only `ticketing-api` (`docker compose up -d --no-deps ticketing-api`);
3. restart: `docker compose restart ticketing-api`.

Before and after each step, every container's id, image id, start time and restart count is recorded.
`ticketing-api` must answer /health/ready with 200. Every other container must keep its container id, image id and
start time and still answer its health check:
- core, notification and payment-sim: /health/ready;
- web: /health/ready, plus a ticketing call proxied through it;
- relay and consumer: still running, with no restart.

Results go to --out/results.json. No secrets are read or written.

    uv run tests/system/run_independent_ticketing.py --out docs/testing/nfr-003-independent-components
"""

import argparse
import json
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from run_distributed_architecture import demonstrate, poll, require

TARGET = "ticketing-api"
HTTP_SERVICES = ("core-api", "ticketing-api", "notification-api", "payment-sim")
MARKER = "NFR003_JSON="
# Runs inside a service container: GET /health/ready on localhost:8000 and report the status.
READY_PROBE = """
import json, urllib.request, urllib.error
try:
    with urllib.request.urlopen("http://localhost:8000/health/ready", timeout=10) as r:
        status = r.status
except urllib.error.HTTPError as e:
    status = e.code
except Exception as e:
    status = type(e).__name__
print("NFR003_JSON=" + json.dumps(status))
"""


def docker(*args: str, timeout: int = 900) -> str:
    result = subprocess.run(("docker", *args), capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"docker {args[0]} failed ({result.returncode}): {result.stderr[-2000:]}")
    return result.stdout.strip()


def snapshot(project: str) -> dict[str, dict[str, Any]]:
    """Identity of every running container of the stack, keyed by compose service."""
    ids = docker("ps", "-q", "--filter", f"label=com.docker.compose.project={project}").split()
    fmt = (
        '{{index .Config.Labels "com.docker.compose.service"}}|{{.Id}}|{{.Image}}|{{.Config.Image}}|'
        "{{.State.StartedAt}}|{{.RestartCount}}|{{.State.Running}}"
    )
    found: dict[str, dict[str, Any]] = {}
    for line in docker("inspect", "--format", fmt, *ids).splitlines():
        service, cid, image_id, image, started, restarts, running = line.split("|")
        found[service] = {
            "container_id": cid[:12],
            "image_id": image_id,
            "image": image,
            "started_at": started,
            "restart_count": int(restarts),
            "running": running == "true",
        }
    return dict(sorted(found.items()))


def container(project: str, service: str) -> str:
    out = docker(
        "ps", "-q",
        "--filter", f"label=com.docker.compose.project={project}",
        "--filter", f"label=com.docker.compose.service={service}",
    )  # fmt: skip
    require(bool(out), f"No running container for {service}")
    return out.splitlines()[0]


def ready(project: str, service: str) -> int | str:
    out = docker("exec", container(project, service), "python", "-c", READY_PROBE, timeout=60)
    return json.loads(next(line.removeprefix(MARKER) for line in out.splitlines() if line.startswith(MARKER)))


def web_get(port: str, path: str) -> int | str:
    try:
        with urlopen(f"http://127.0.0.1:{port}{path}", timeout=15) as response:  # noqa: S310  # local stack
            return response.status
    except HTTPError as error:
        return error.code
    except (URLError, TimeoutError, OSError) as error:
        return type(error).__name__


def health(project: str, dc: Callable[..., str]) -> dict[str, Any]:
    port = dc("port", "web", "8080").rsplit(":", 1)[1]
    return {
        **{service: ready(project, service) for service in HTTP_SERVICES},
        "web /health/ready": web_get(port, "/health/ready"),
        "web -> ticketing /api/ticketing/v1/ticket-types": web_get(port, "/api/ticketing/v1/ticket-types?limit=1"),
    }


def check_step(
    name: str, before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]], checks: dict[str, Any]
) -> dict[str, Any]:
    """Every container except the target keeps id, image and start time; every check answers 200."""
    require(set(before) == set(after), f"{name}: the set of containers changed: {set(before) ^ set(after)}")
    unchanged = {
        service: before[service] == after[service] and after[service]["running"]
        for service in before
        if service != TARGET
    }
    require(all(unchanged.values()), f"{name}: other containers changed: {unchanged}")
    require(all(status == 200 for status in checks.values()), f"{name}: a health check failed: {checks}")
    return {"others_unchanged": unchanged, "health": checks, "containers": after}


def scenarios(out_dir: Path, project: str, dc: Callable[..., str]) -> None:
    results: dict[str, Any] = {
        "requirement": "NFR-003",
        "environment": "disposable local Docker Compose (MET-83 stack); NOT shared dev",
        "project": project,
        "target": TARGET,
        "started_at": datetime.now(UTC).isoformat(),
    }
    baseline = snapshot(project)
    results["baseline"] = {"containers": baseline, "health": health(project, dc)}
    require(all(s == 200 for s in results["baseline"]["health"].values()), "Baseline health failed")

    # 1. Build only the ticketing image. The compose file gives its tag, context and Dockerfile.
    config = json.loads(dc("config", "--format", "json"))["services"][TARGET]
    image, build = config["image"], config["build"]
    label = f"org.metroisjustabus.nfr003-build={uuid.uuid4()}"
    old_image_id = docker("image", "inspect", "--format", "{{.Id}}", image)
    started = time.monotonic()
    docker(
        "build", "--label", label,
        "--file", str(Path(build["context"]) / build["dockerfile"]),
        "--tag", image, build["context"],
    )  # fmt: skip
    new_image_id = docker("image", "inspect", "--format", "{{.Id}}", image)
    require(new_image_id != old_image_id, "Rebuilding the ticketing image did not change its image id")
    after_build = snapshot(project)
    results["1_build"] = {
        "command": f"docker build --label {label.split('=')[0]}=<uuid> --file apps/ticketing-service/Dockerfile "
        f"--tag {image} <snapshot context>",
        "duration_s": round(time.monotonic() - started, 1),
        "image": image,
        "image_id_before": old_image_id,
        "image_id_after": new_image_id,
        "target_container_unchanged": after_build[TARGET] == baseline[TARGET],
        **check_step("build", baseline, after_build, health(project, dc)),
    }
    require(after_build[TARGET] == baseline[TARGET], "Building the image alone must not touch the running container")

    # 2. Deploy only ticketing-api.
    started = time.monotonic()
    dc("up", "-d", "--no-deps", TARGET)
    poll(lambda: ready(project, TARGET) == 200, "Redeployed ticketing-api is not ready", timeout=120)
    after_deploy = snapshot(project)
    require(after_deploy[TARGET]["container_id"] != after_build[TARGET]["container_id"], "ticketing-api not recreated")
    require(after_deploy[TARGET]["image_id"] == new_image_id, "ticketing-api does not run the new image")
    results["2_deploy"] = {
        "command": f"docker compose up -d --no-deps {TARGET}",
        "ready_after_s": round(time.monotonic() - started, 1),
        **check_step("deploy", after_build, after_deploy, health(project, dc)),
    }

    # 3. Restart only ticketing-api.
    started = time.monotonic()
    dc("restart", TARGET)
    poll(lambda: ready(project, TARGET) == 200, "Restarted ticketing-api is not ready", timeout=120)
    after_restart = snapshot(project)
    require(after_restart[TARGET]["container_id"] == after_deploy[TARGET]["container_id"], "Restart replaced it")
    require(after_restart[TARGET]["image_id"] == new_image_id, "Restart changed the ticketing image")
    require(after_restart[TARGET]["started_at"] != after_deploy[TARGET]["started_at"], "ticketing-api not restarted")
    results["3_restart"] = {
        "command": f"docker compose restart {TARGET}",
        "ready_after_s": round(time.monotonic() - started, 1),
        **check_step("restart", after_deploy, after_restart, health(project, dc)),
    }

    results["summary"] = {
        service: {
            "image_id": [baseline[service]["image_id"], after_restart[service]["image_id"]],
            "started_at": [baseline[service]["started_at"], after_restart[service]["started_at"]],
        }
        for service in baseline
    }
    results["result"] = "passed"
    results["finished_at"] = datetime.now(UTC).isoformat()
    text = json.dumps(results, indent=2)
    (out_dir / "results.json").write_text(text + "\n", encoding="utf-8")
    print(text, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not (out / "results.json").exists(), "Choose a new --out directory; evidence is never overwritten")
    # The runner's own evidence holds a SHA-256 source manifest that gitleaks reports as generic API keys,
    # so it is written outside the committed evidence folder.
    stack_evidence = Path(tempfile.mkdtemp(prefix="nfr003-")) / "stack-evidence.json"
    print(f"MET-83 stack evidence: {stack_evidence}", flush=True)
    demonstrate(stack_evidence, on_stack=lambda project, dc: scenarios(out, project, dc))
