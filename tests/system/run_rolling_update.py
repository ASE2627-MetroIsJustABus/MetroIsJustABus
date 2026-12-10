# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml>=6"]
# ///
"""NFR-098 / MET-146: rolling update, automatic rollback and manual rollback on a throw-away docker:dind Swarm.

Reuses the MET-145 exercise (scripts/infra/dind_exercise.py): one privileged docker:dind container with this checkout
mounted read-only, setup-dev-host.sh (generated dummy secrets), the deploy-dev steps of ci.yml, deploy/stack/dev.yml
with its update_config/rollback_config. Everything is removed at the end. Not the dev VM.

Versions (no service code change between them):
  A  the images built from this checkout, label org.opencontainers.image.version=A
  B  the same build, label version=B (a different image, so Swarm rolls the service)
  C  B plus `ENV DJANGO_SETTINGS_MODULE=config.nfr098_broken`: the container cannot start (configuration error)
Phases, with a probe inside dind calling ticketing /health/ready, ticketing GET ticket-types and core /health/ready
every 150 ms through the published ports:
  (a) deploy A;  (b) roll ticketing and core to B;  (c) roll ticketing to C -> automatic rollback to B;
  (d) `docker service rollback` of core (B -> A);
  (e) readiness-only failure: ticketing with an unreachable database host. /health/live stays 200, so the liveness
      health gate passes it; recorded as the limit of the strategy, then rolled back by hand.

    uv run tests/system/run_rolling_update.py --out docs/testing/nfr-098-deployment-strategy/rolling-update.json
"""

import argparse
import json
import statistics
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/infra"))
import dind_exercise as dx  # noqa: E402

LABEL = "org.opencontainers.image.version"
ROLLED = ("ticketing-service", "core-backend")
PROBE = r"""
import json, os, time, urllib.error, urllib.request
targets = [
    ("ticketing_ready", "http://127.0.0.1:8000/health/ready"),
    ("ticketing_ticket_types", "http://127.0.0.1:8000/api/ticketing/v1/ticket-types"),
    ("core_ready", "http://127.0.0.1:8001/health/ready"),
]
out = open("/tmp/probe.jsonl", "a", buffering=1)
while not os.path.exists("/tmp/probe.stop"):
    for name, url in targets:
        t = time.time()
        try:
            status = urllib.request.urlopen(url, timeout=3).status
        except urllib.error.HTTPError as e:
            status = e.code
        except Exception as e:
            status = type(e).__name__
        out.write(json.dumps({"t": round(t, 3), "target": name, "status": status, "ms": round((time.time() - t) * 1000, 1)}) + "\n")
    time.sleep(0.15)
"""


def ci_env(name: str) -> dict[str, str]:
    """Literal `env:` of a deploy-dev step in ci.yml (expressions such as ${{ github.sha }} are left out)."""
    workflow = dx.yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    for step in workflow["jobs"]["deploy-dev"]["steps"]:
        if step.get("name", "").startswith(name):
            return {k: str(v) for k, v in (step.get("env") or {}).items() if "${{" not in str(v)}
    raise LookupError(f"deploy-dev step not found: {name}")


def image(name: str, version: str) -> str:
    return f"ghcr.io/{dx.REPO}/{name}:{version}"


def main(out: Path) -> int:
    name = f"met146-dind-{uuid.uuid4().hex[:8]}"
    ex = dx.Exercise(name)
    evidence: dict[str, Any] = {
        "requirement": "NFR-098",
        "ticket": "MET-146",
        "environment": "throw-away docker:dind Swarm (single node), removed afterwards; NOT the dev VM",
        "started_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "revision": subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip(),
        "git_dirty": bool(
            subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True, text=True).stdout
        ),
        "phases": {},
        "checks": [],
    }

    def check(label: str, ok: bool, observed: Any) -> None:
        evidence["checks"].append({"check": label, "result": "pass" if ok else "fail", "observed": observed})
        print(f"[{'PASS' if ok else 'FAIL'}] {label}: {json.dumps(observed)[:300]}", flush=True)

    def now() -> float:
        return float(ex.sh("clock", "date +%s.%N", keep=50))

    def svc(service: str) -> str:
        return f"{dx.STACK}_{service}"

    def running_versions(service: str) -> list[str]:
        """Version label of every running task of a service."""
        raw = ex.sh(
            f"running version {service}",
            f"for c in $(docker ps -q --filter label=com.docker.swarm.service.name={svc(service)}); do "
            f"docker inspect --format '{{{{index .Config.Labels \"{LABEL}\"}}}}' \"$(docker inspect --format '{{{{.Image}}}}' $c)\"; done",
            keep=200,
        )
        return sorted(raw.split())

    def tasks(service: str) -> list[dict[str, Any]]:
        """Task history with absolute timestamps (state change times), for overlap and rollback timing."""
        raw = ex.sh(
            f"tasks {service}",
            f"for t in $(docker service ps -q {svc(service)}); do docker inspect --format "
            "'{{json .ID}}|{{json .Spec.ContainerSpec.Image}}|{{json .Status.State}}|{{json .DesiredState}}|"
            "{{json .CreatedAt}}|{{json .Status.Timestamp}}|{{json .Status.Err}}' $t; done",
            keep=4000,
        )
        keys = ("id", "image", "state", "desired", "created_at", "state_since", "error")
        return [dict(zip(keys, (json.loads(p) for p in line.split("|")), strict=True)) for line in raw.splitlines()]

    def update_status(service: str) -> Any:
        raw = ex.sh(
            f"UpdateStatus {service}",
            f"docker service inspect --format '{{{{json .UpdateStatus}}}}' {svc(service)}",
            keep=2000,
        )
        return json.loads(raw) if raw and raw != "null" else None

    def update(label: str, service: str, *args: str) -> dict[str, Any]:
        t0 = now()
        ex.sh(
            label,
            f"docker service update --detach=false --no-resolve-image {' '.join(args)} {svc(service)}",
            check=False,
            keep=3000,
        )
        t1 = now()
        return {
            "start": t0,
            "end": t1,
            "seconds": round(t1 - t0, 1),
            "exit_code": ex.steps[-1]["exit_code"],
            "output_tail": ex.steps[-1]["output_tail"][-600:],
        }

    try:
        ex.run(
            "start docker:dind",
            [
                "docker",
                "run",
                "-d",
                "--privileged",
                "--name",
                name,
                "--label",
                "met146=1",
                "-v",
                f"{ROOT.as_posix()}:/repo:ro",
                dx.DIND_IMAGE,
            ],
        )
        deadline = time.monotonic() + 120
        while subprocess.run(["docker", "exec", name, "docker", "info"], capture_output=True).returncode:
            if time.monotonic() > deadline:
                raise RuntimeError("dind daemon did not start")
            time.sleep(2)
        evidence["dind_docker_version"] = ex.run(
            "dind docker version", ["docker", "exec", name, "docker", "version", "--format", "{{.Server.Version}}"]
        )
        ex.run(
            "install bash, openssl, python3",
            ["docker", "exec", name, "apk", "add", "--no-cache", "bash", "openssl", "python3"],
        )

        # Version A (all images), B (the two rolled services), C (broken ticketing, configuration only).
        for img, (dockerfile, target) in dx.IMAGES.items():
            target_flag = f" --target {target}" if target else ""
            ex.sh(
                f"build {img}:A",
                f"docker build -q{target_flag} --label {LABEL}=A -f /repo/{dockerfile} -t {image(img, 'A')} /repo",
                keep=300,
            )
        for img in ROLLED:
            ex.sh(
                f"build {img}:B",
                f"docker build -q --label {LABEL}=B -f /repo/{dx.IMAGES[img][0]} -t {image(img, 'B')} /repo",
                keep=300,
            )
        ex.sh(
            "build ticketing-service:C (broken configuration)",
            f"printf 'FROM {image('ticketing-service', 'B')}\\nENV DJANGO_SETTINGS_MODULE=config.nfr098_broken\\nLABEL {LABEL}=C\\n' "
            f"| docker build -q -t {image('ticketing-service', 'C')} -",
            keep=300,
        )

        # A Windows checkout has CRLF line endings, which bash rejects: run the scripts from an LF copy.
        ex.sh(
            "LF copy of scripts, deploy and workflows",
            "mkdir -p /work && cp -r /repo/scripts /repo/deploy /repo/.github /work/ && "
            "find /work -type f \\( -name '*.sh' -o -name '*.yml' -o -name '*.yaml' -o -name '*.py' \\) -exec sed -i 's/\\r$//' {} +",
        )
        ex.sh("setup-dev-host.sh", "cd /work && bash scripts/infra/setup-dev-host.sh", keep=500)
        job_env = {"TAG": "A", "GITHUB_REPOSITORY": dx.REPO, "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1"}
        t0 = now()
        ex.sh("deploy-dev step: Deploy stack (A)", f"cd /work && {dx.ci_step('Deploy stack')}", env=job_env)
        ex.sh(
            "wait for ticketing-db",
            f"for i in $(seq 1 90); do c=$(docker ps -q --filter label=com.docker.swarm.service.name={svc('ticketing-db')} | head -n1); "
            '[ -n "$c" ] && docker exec "$c" pg_isready -q -U ticketing -d ticketing && exit 0; sleep 2; done; exit 1',
        )
        ex.sh(
            "deploy-dev step: Run ticketing-service migrations",
            f"cd /work && {dx.ci_step('Run ticketing-service migrations')}",
            env={**job_env, **ci_env("Run ticketing-service migrations")},
            check=False,
        )
        evidence["migration_job_exit"] = ex.steps[-1]["exit_code"]
        if evidence["migration_job_exit"]:
            # Workaround recorded in the evidence: in this dind the one-off migration task could not resolve
            # ticketing-db. Migrate from the running ticketing task (on the database network) so the read
            # endpoint works; migrations are not what this demonstration tests.
            ex.sh(
                "workaround: migrate inside the running ticketing-service task",
                f"for i in $(seq 1 60); do c=$(docker ps -q --filter label=com.docker.swarm.service.name={svc('ticketing-service')} | head -n1); "
                '[ -n "$c" ] && docker exec "$c" python manage.py migrate --noinput && exit 0; sleep 3; done; exit 1',
                keep=800,
            )
            evidence["migration_workaround_exit"] = ex.steps[-1]["exit_code"]
        ex.sh(
            "deploy-dev step: Check dev environment after deploy",
            f"cd /work && {dx.ci_step('Check dev environment after deploy')}",
            env={**job_env, "POST_TIMEOUT_SECONDS": "600"},
            check=False,
        )
        evidence["phases"]["a_deploy_A"] = {
            "start": t0,
            "end": now(),
            "post_deploy_check_exit": ex.steps[-1]["exit_code"],
        }
        check(
            "(a) stack at A, post-deploy check passed",
            ex.steps[-1]["exit_code"] == 0 and all(running_versions(s) == ["A"] for s in ROLLED),
            {s: running_versions(s) for s in ROLLED},
        )
        evidence["policy"] = {
            s: json.loads(
                ex.sh(
                    f"policy {s}",
                    f"docker service inspect --format '{{{{json .Spec.UpdateConfig}}}}|{{{{json .Spec.RollbackConfig}}}}' {svc(s)}",
                )
                .replace("|", ",", 1)
                .join(["[", "]"])
            )
            for s in ROLLED
        }

        ex.sh("write probe", "cat > /tmp/probe.py <<'PY'\n" + PROBE + "\nPY")
        ex.run("start probe", ["docker", "exec", "-d", name, "python3", "/tmp/probe.py"])
        time.sleep(5)
        evidence["phases"]["baseline"] = {"start": now() - 5, "end": now()}

        # (b) rolling update to B, one service after the other.
        for s in ROLLED:
            evidence["phases"][f"b_{s}_to_B"] = update(f"(b) roll {s} to B", s, "--image", image(s, "B"))
            evidence["phases"][f"b_{s}_to_B"]["tasks"] = tasks(s)
            evidence["phases"][f"b_{s}_to_B"]["update_status"] = update_status(s)
            check(f"(b) {s} now runs B only", running_versions(s) == ["B"], running_versions(s))
        time.sleep(3)

        # (c) broken version C -> automatic rollback.
        evidence["phases"]["c_ticketing_to_C"] = update(
            "(c) roll ticketing-service to broken C", "ticketing-service", "--image", image("ticketing-service", "C")
        )
        status = update_status("ticketing-service")
        evidence["phases"]["c_ticketing_to_C"]["update_status"] = status
        evidence["phases"]["c_ticketing_to_C"]["tasks"] = tasks("ticketing-service")
        check(
            "(c) Swarm rolled ticketing-service back to B automatically",
            bool(status)
            and status.get("State") == "rollback_completed"
            and running_versions("ticketing-service") == ["B"],
            {"update_status": status, "running": running_versions("ticketing-service")},
        )
        time.sleep(3)

        # (d) manual rollback of core: B -> A.
        evidence["phases"]["d_core_manual_rollback"] = {"start": now()}
        ex.sh(
            "(d) docker service rollback core-backend",
            f"docker service rollback --detach=false {svc('core-backend')}",
            check=False,
            keep=2000,
        )
        evidence["phases"]["d_core_manual_rollback"].update(
            end=now(),
            exit_code=ex.steps[-1]["exit_code"],
            update_status=update_status("core-backend"),
            tasks=tasks("core-backend"),
        )
        check(
            "(d) manual rollback: core-backend runs A again",
            running_versions("core-backend") == ["A"],
            running_versions("core-backend"),
        )
        time.sleep(3)

        # (e) readiness-only failure: passes the liveness gate (recorded limitation), then manual rollback.
        evidence["phases"]["e_ticketing_unreachable_db"] = update(
            "(e) ticketing-service with an unreachable database host",
            "ticketing-service",
            "--env-add",
            "POSTGRES_HOST=nfr098-no-such-db",
        )
        evidence["phases"]["e_ticketing_unreachable_db"]["update_status"] = update_status("ticketing-service")
        time.sleep(10)
        evidence["phases"]["e_manual_rollback"] = {"start": now()}
        ex.sh(
            "(e) docker service rollback ticketing-service",
            f"docker service rollback --detach=false {svc('ticketing-service')}",
            check=False,
            keep=2000,
        )
        evidence["phases"]["e_manual_rollback"].update(
            end=now(), exit_code=ex.steps[-1]["exit_code"], update_status=update_status("ticketing-service")
        )
        time.sleep(8)
        evidence["phases"]["end"] = {"start": now()}

        ex.sh("stop probe", "touch /tmp/probe.stop; sleep 1")
        rows = [
            json.loads(line)
            for line in ex.sh("read probe", "cat /tmp/probe.jsonl", keep=1).splitlines()
            if line.strip()
        ]
        evidence["probe"] = summarise(rows, evidence["phases"])
        p = evidence["probe"]["by_phase"]
        failures_b = sum(v["failed"] for k, v in p.items() if k.startswith("b_"))
        check(
            "(b) no failed request while ticketing and core rolled to B",
            failures_b == 0,
            {k: v for k, v in p.items() if k.startswith("b_")},
        )
        check(
            "(c) no failed request during the broken update and its rollback",
            p.get("c_ticketing_to_C", {}).get("failed", -1) == 0,
            p.get("c_ticketing_to_C"),
        )
        check(
            "(d) no failed request during the manual rollback of core",
            p.get("d_core_manual_rollback", {}).get("failed", -1) == 0,
            p.get("d_core_manual_rollback"),
        )
        e_failed = p.get("e_ticketing_unreachable_db", {}).get("failed", 0) + p.get("e_manual_rollback", {}).get(
            "failed", 0
        )
        check(
            "(e) recorded: a readiness-only failure is not caught by the liveness gate (requests fail until rolled back)",
            e_failed > 0,
            {"failed": e_failed, "update_status": evidence["phases"]["e_ticketing_unreachable_db"]["update_status"]},
        )
        evidence["final_versions"] = {s: running_versions(s) for s in ROLLED}
    except Exception as exc:  # noqa: BLE001 - recorded in the evidence, then the run fails
        evidence["error"] = f"{type(exc).__name__}: {str(exc)[:2000]}"
        print(f"[ERROR] {evidence['error']}", file=sys.stderr)
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True, timeout=300)
        evidence["dind_removed"] = (
            subprocess.run(
                ["docker", "ps", "-aq", "--filter", f"name={name}"], capture_output=True, text=True
            ).stdout.strip()
            == ""
        )

    failed = [c for c in evidence["checks"] if c["result"] == "fail"]
    evidence.update(
        finished_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        result="pass" if evidence["checks"] and not failed and "error" not in evidence else "fail",
        steps=ex.steps,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"NFR-098 {evidence['result']}: {len(evidence['checks']) - len(failed)} passed, {len(failed)} failed")
    return 0 if evidence["result"] == "pass" else 1


def summarise(rows: list[dict[str, Any]], phases: dict[str, Any]) -> dict[str, Any]:
    """Probe results per phase window (same dind clock as the phase markers), per target and overall."""
    ordered = sorted(((k, v["start"], v.get("end")) for k, v in phases.items() if "start" in v), key=lambda x: x[1])
    windows = [
        (k, start, end if end is not None else (ordered[i + 1][1] if i + 1 < len(ordered) else float("inf")))
        for i, (k, start, end) in enumerate(ordered)
    ]

    def stats(sample: list[dict[str, Any]]) -> dict[str, Any]:
        ok = [r["ms"] for r in sample if r["status"] == 200]
        failed = [r for r in sample if r["status"] != 200]
        return {
            "requests": len(sample),
            "ok": len(ok),
            "failed": len(failed),
            "failed_statuses": sorted({str(r["status"]) for r in failed}),
            "failed_window_s": round(max(r["t"] for r in failed) - min(r["t"] for r in failed), 1) if failed else 0,
            "latency_ms": {
                "p50": round(statistics.median(ok), 1),
                "p95": round(sorted(ok)[int(0.95 * (len(ok) - 1))], 1),
                "max": max(ok),
            }
            if ok
            else None,
        }

    by_phase: dict[str, Any] = {}
    for key, start, end in windows:
        sample = [r for r in rows if start <= r["t"] < end]
        by_phase[key] = {
            **stats(sample),
            "by_target": {
                t: stats([r for r in sample if r["target"] == t]) for t in sorted({r["target"] for r in sample})
            },
        }
    return {"total": stats(rows), "interval_ms": 150, "by_phase": by_phase}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    raise SystemExit(main(parser.parse_args().out.resolve()))
