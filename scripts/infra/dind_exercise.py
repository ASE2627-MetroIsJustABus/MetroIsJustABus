# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml>=6"]
# ///
"""NFR-097 / MET-145: clean-environment exercise for the dev host setup, in a throw-away docker:dind container.

No VM and no Swarm on the machine that runs it. Inside one privileged docker:dind container (removed afterwards):
1. mount this checkout read-only at /repo; install bash and openssl (the documented host packages);
2. build the application images from the checkout and tag them as deploy/stack/dev.yml expects;
3. run scripts/infra/setup-dev-host.sh (Swarm init, generated dummy secrets, JWT key pair);
4. run the deploy-dev steps "Deploy stack" and "Run ticketing-service migrations" exactly as written in
   .github/workflows/ci.yml (first deploy: stack first, then migrations, as the job's own check requires);
5. wait for every service to reach its replicas and for /health/ready of each HTTP service;
6. run setup-dev-host.sh again and compare the Swarm and every secret (by id, never by value).

Writes --out (JSON): commands, timings and results. No secret value is read, printed or stored.

    uv run scripts/infra/dind_exercise.py --out docs/deploy/dev-host-setup/exercise.json
"""

import argparse
import json
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence

import yaml

ROOT = Path(__file__).resolve().parents[2]
DIND_IMAGE = "docker:dind"
REPO = "example/metroisjustabus"
STACK = "metro"
# Images of deploy/stack/dev.yml built from this checkout: (name in ghcr.io/${REPO}/<name>, Dockerfile).
IMAGES = {
    "core-backend": "apps/core-backend/Dockerfile",
    "ticketing-service": "apps/ticketing-service/Dockerfile",
    "notification-service": "apps/notification-service/Dockerfile",
    "payment-sim": "simulators/payment-sim/Dockerfile",
}
HTTP_SERVICES = ("core-backend", "ticketing-service", "notification-service", "payment-sim")
DJANGO_DB_SERVICES = ("core-backend", "ticketing-service", "notification-service", "payment-sim")
READY_PROBE = (
    "import urllib.request,urllib.error\n"
    "try:\n print(urllib.request.urlopen('http://localhost:8000/health/ready',timeout=5).status)\n"
    "except urllib.error.HTTPError as e:\n print(e.code)\n"
    "except Exception as e:\n print(type(e).__name__)"
)


class Exercise:
    def __init__(self, name: str) -> None:
        self.name = name
        self.steps: list[dict[str, Any]] = []

    def run(self, label: str, argv: list[str], *, timeout: int = 1800, check: bool = True, keep: int = 4000) -> str:
        started = time.monotonic()
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        output = (result.stdout + result.stderr).strip()
        self.steps.append(
            {
                "step": label,
                "command": " ".join(argv) if len(" ".join(argv)) < 400 else " ".join(argv)[:400] + " …",
                "exit_code": result.returncode,
                "duration_s": round(time.monotonic() - started, 1),
                "output_tail": output[-keep:],
            }
        )
        print(f"[{result.returncode}] {label} ({self.steps[-1]['duration_s']} s)", flush=True)
        if check and result.returncode:
            raise RuntimeError(f"{label} failed ({result.returncode}): {output[-2000:]}")
        return result.stdout.strip()

    def sh(self, label: str, script: str, *, env: dict[str, str] | None = None, **kwargs: Any) -> str:
        argv = ["docker", "exec"]
        for key, value in (env or {}).items():
            argv += ["-e", f"{key}={value}"]
        return self.run(label, [*argv, self.name, "bash", "-c", script], **kwargs)


def ci_step(name: str) -> str:
    """The `run:` script of a deploy-dev step, as committed in .github/workflows/ci.yml."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    for step in workflow["jobs"]["deploy-dev"]["steps"]:
        if step.get("name", "").startswith(name):
            return step["run"]
    raise LookupError(f"deploy-dev step not found: {name}")


def replicas_met(line: str) -> bool:
    """`metro_x 1/1` or `metro_x 1/1 (max 1 per node)`: running equals desired and is not 0."""
    running, _, desired = line.split()[1].partition("/")
    return running == desired and desired != "0"


def snapshot(ex: Exercise, label: str) -> dict[str, Any]:
    """Swarm node and secrets, as ids and creation times only (values cannot be read from Swarm)."""
    node = ex.sh(f"{label}: swarm node", "docker info --format '{{.Swarm.NodeID}}'")
    # `docker secret ls` shows a relative CreatedAt ("About a minute ago"); inspect gives the absolute time.
    raw = ex.sh(
        f"{label}: secrets",
        "for s in $(docker secret ls -q); do docker secret inspect --format '{{.Spec.Name}} {{.ID}} {{.CreatedAt}}' $s; done",
    )
    secrets = {}
    for line in raw.splitlines():
        name, secret_id, created = line.split(" ", 2)
        secrets[name] = {"id": secret_id, "created_at": created}
    return {"node": node, "secrets": secrets}


def main(out: Path) -> None:
    name = f"met145-dind-{uuid.uuid4().hex[:8]}"
    ex = Exercise(name)
    tag = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    evidence: dict[str, Any] = {
        "requirement": "NFR-097",
        "environment": "throw-away docker:dind container (privileged), removed afterwards; NOT the dev VM",
        "started_at": datetime.now(UTC).isoformat(),
        "revision": tag,
        "working_tree": subprocess.run(
            ["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True, text=True
        ).stdout.splitlines(),
        "repo_placeholder": REPO,
        "result": "incomplete",
    }
    try:
        ex.run(
            "start docker:dind",
            ["docker", "run", "-d", "--privileged", "--name", name, "--label", "met145=1",
             "-v", f"{ROOT.as_posix()}:/repo:ro", DIND_IMAGE],
        )  # fmt: skip
        deadline = time.monotonic() + 120
        while subprocess.run(["docker", "exec", name, "docker", "info"], capture_output=True).returncode:
            if time.monotonic() > deadline:
                raise RuntimeError("dind daemon did not start")
            time.sleep(2)
        evidence["dind_docker_version"] = ex.run(
            "dind docker version", ["docker", "exec", name, "docker", "version", "--format", "{{.Server.Version}}"]
        )
        ex.run("install host packages (bash, openssl)", ["docker", "exec", name, "apk", "add", "--no-cache",
                                                          "bash", "openssl"])  # fmt: skip
        evidence["swarm_before"] = ex.sh("swarm state before", "docker info --format '{{.Swarm.LocalNodeState}}'")

        for image, dockerfile in IMAGES.items():
            ex.sh(
                f"build {image}",
                f"docker build -q -f /repo/{dockerfile} -t ghcr.io/{REPO}/{image}:{tag} /repo",
                keep=300,
            )

        evidence["setup_first_run"] = ex.sh(
            "setup-dev-host.sh (first run)", "cd /repo && bash scripts/infra/setup-dev-host.sh"
        )
        first = snapshot(ex, "after first setup")

        job_env = {"TAG": tag, "GITHUB_REPOSITORY": REPO, "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1"}
        ex.sh("deploy-dev step: Deploy stack", f"cd /repo && {ci_step('Deploy stack')}", env=job_env)
        # First deploy (docs/deploy/dev-host-setup.md): wait until ticketing-db accepts connections, then run the
        # migration job. On later deploys the database is already running when deploy-dev migrates.
        ex.sh(
            "wait for ticketing-db",
            "for i in $(seq 1 90); do c=$(docker ps -q --filter label=com.docker.swarm.service.name="
            f"{STACK}_ticketing-db | head -n1); "
            '[ -n "$c" ] && docker exec "$c" pg_isready -q -U ticketing -d ticketing && exit 0; sleep 2; done; exit 1',
        )
        ex.sh(
            "deploy-dev step: Run ticketing-service migrations",
            f"cd /repo && {ci_step('Run ticketing-service migrations')}",
            env=job_env,
            check=False,
        )

        # Wait for replicas and readiness (10 minutes at most). Only the last poll is kept in the step log.
        deadline = time.monotonic() + 600
        started = time.monotonic()
        while True:
            mark = len(ex.steps)
            replicas = ex.sh(
                "service replicas",
                f"docker service ls --filter label=com.docker.stack.namespace={STACK}"
                " --format '{{.Name}} {{.Replicas}}'",
                keep=2000,
            )
            ready = {}
            for service in HTTP_SERVICES:
                ready[service] = ex.sh(
                    f"/health/ready {service}",
                    f"c=$(docker ps -q --filter label=com.docker.swarm.service.name={STACK}_{service} | head -n1); "
                    f'[ -n "$c" ] && docker exec "$c" python -c "{READY_PROBE}" || echo no-container',
                    check=False,
                    keep=200,
                )
            converged = all(replicas_met(line) for line in replicas.splitlines()) and all(
                value == "200" for value in ready.values()
            )
            if converged or time.monotonic() > deadline:
                break
            del ex.steps[mark:]
            time.sleep(5)
        evidence["converged"] = converged
        evidence["converge_wait_s"] = round(time.monotonic() - started, 1)
        evidence["replicas"] = dict(line.split(" ", 1) for line in replicas.splitlines())
        evidence["health_ready"] = ready

        evidence["unapplied_migrations"] = {}
        for service in DJANGO_DB_SERVICES:
            count = ex.sh(
                f"unapplied migrations {service}",
                f"c=$(docker ps -q --filter label=com.docker.swarm.service.name={STACK}_{service} | head -n1); "
                "docker exec \"$c\" python manage.py showmigrations --plan | grep -c '\\[ \\]' || true",
                check=False,
                keep=200,
            )
            evidence["unapplied_migrations"][service] = int(count) if count.isdigit() else count

        evidence["setup_second_run"] = ex.sh(
            "setup-dev-host.sh (second run)", "cd /repo && bash scripts/infra/setup-dev-host.sh"
        )
        second = snapshot(ex, "after second setup")
        evidence["idempotency"] = {
            "swarm_node_unchanged": first["node"] == second["node"],
            "secret_names": sorted(second["secrets"]),
            "secrets_unchanged": {
                n: first["secrets"].get(n) == second["secrets"].get(n) for n in sorted(second["secrets"])
            },
            "second_run_reports_no_change": "Done: 0 change(s) made." in evidence["setup_second_run"],
        }
        evidence["result"] = "converged" if converged else "not converged (see replicas and health_ready)"
    except Exception as exc:  # noqa: BLE001  # record the failure as evidence, then re-raise
        evidence["result"] = "failed"
        evidence["error"] = str(exc)[-3000:]
        raise
    finally:
        evidence["steps"] = ex.steps
        ex.run("remove dind container", ["docker", "rm", "-f", "-v", name], check=False)
        evidence["finished_at"] = datetime.now(UTC).isoformat()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(f"Evidence: {out}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    target = parser.parse_args().out.resolve()
    if target.exists():
        raise SystemExit("Choose a new --out path; evidence is never overwritten")
    main(target)
