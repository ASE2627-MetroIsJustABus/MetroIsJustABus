# /// script
# requires-python = ">=3.13"
# dependencies = ["pyyaml>=6"]
# ///
"""NFR-073 / MET-128: smoke checks, a forced failed deployment and the rollback to the last known good version.

Runs on a throw-away docker:dind Swarm (decision D-4), like the NFR-098 demo (tests/system/run_rolling_update.py):
one privileged docker:dind container with this checkout mounted read-only, setup-dev-host.sh (generated dummy
secrets), and the committed steps of the `deploy-dev` and `verify-dev` jobs of ci.yml, run one after the other
as GitHub Actions would (a failing step stops its job; verify-dev runs only after deploy-dev passed). Everything is
removed at the end. Not the dev VM.

Versions, every image built from this checkout with GIT_SHA set, so /health/version reports the version:
  A  revision aaaa…   first deployment
  B  revision bbbb…   a new version: validated by the smoke check, becomes the last known good
  C  revision cccc…   core-backend cannot start (DJANGO_SETTINGS_MODULE of a missing module): Swarm rolls core back
                      on its own and the stack is left mixed (core at B, the rest at C). The post-deploy check fails
                      the deploy-dev job; an operator smoke check against C shows the mismatch. Recovery: rollback.sh.
  D  revision dddd…   ticketing-service:D is the B image under the D tag (a wrong artefact). Every service is healthy,
                      so deploy-dev passes; the verify-dev smoke check fails on ticketing's revision and the last
                      known good is not updated. Recovery: rollback.sh.

    uv run tests/system/run_smoke_rollback.py --out docs/testing/nfr-073-smoke-rollback/smoke-rollback.json

Needs Docker with the Swarm routing mesh (IPVS) and network access for the image builds.
"""

import argparse
import json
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

SHA = {v: v.lower() * 40 for v in "ABCD"}
STATE = "/root/.metro-deploy/metro"
APP_SERVICES = [
    name
    for name, spec in dx.yaml.safe_load((ROOT / "deploy/stack/dev.yml").read_text(encoding="utf-8"))["services"].items()
    if str(spec["image"]).startswith("ghcr.io/${REPO}/")
]


def workflow_step(job: str, name: str) -> dict[str, Any]:
    """A step of ci.yml as committed: its `run:` and its literal `env:` (expressions are set by job_env)."""
    workflow = dx.yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    for step in workflow["jobs"][job]["steps"]:
        if str(step.get("name", "")).startswith(name):
            env = {k: str(v) for k, v in (step.get("env") or {}).items() if "${{" not in str(v)}
            return {"run": step["run"], "env": env}
    raise LookupError(f"{job} step not found: {name}")


def image(name: str, version: str) -> str:
    return f"ghcr.io/{dx.REPO}/{name}:{SHA[version]}"


def main(out: Path) -> int:
    name = f"met128-dind-{uuid.uuid4().hex[:8]}"
    ex = dx.Exercise(name)
    evidence: dict[str, Any] = {
        "requirement": "NFR-073",
        "ticket": "MET-128",
        "environment": "throw-away docker:dind Swarm (single node), removed afterwards; NOT the dev VM",
        "started_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "revision": subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip(),
        "git_dirty": bool(
            subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True, text=True).stdout
        ),
        "versions": SHA,
        "phases": {},
        "checks": [],
    }

    def check(label: str, ok: bool, observed: Any) -> None:
        evidence["checks"].append({"check": label, "result": "pass" if ok else "fail", "observed": observed})
        print(f"[{'PASS' if ok else 'FAIL'}] {label}: {json.dumps(observed)[:300]}", flush=True)

    def job_env(version: str, phase: str) -> dict[str, str]:
        return {
            "TAG": SHA[version],
            "GITHUB_REPOSITORY": dx.REPO,
            "GITHUB_RUN_ID": str(1000 + ord(phase[0])),
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SERVER_URL": "https://github.example",
            "RUNNER_TEMP": f"/work/runner-temp/{phase}",
            "GITHUB_STEP_SUMMARY": f"/work/runner-temp/{phase}/summary.md",
        }

    def step(job: str, step_name: str, env: dict[str, str]) -> int:
        s = workflow_step(job, step_name)
        ex.sh(f"{job}: {step_name}", f"cd /work && {s['run']}", env={**env, **s["env"]}, check=False, keep=3000)
        return int(ex.steps[-1]["exit_code"])

    def run_job(job: str, steps: list[str], env: dict[str, str]) -> dict[str, Any]:
        """Steps in order; the first failing step fails the job and the later steps do not run."""
        results: dict[str, Any] = {}
        for step_name in steps:
            results[step_name] = step(job, step_name, env)
            if results[step_name]:
                return {"result": "fail", "failed_step": step_name, "steps": results}
        return {"result": "pass", "steps": results}

    def running() -> dict[str, Any]:
        """Configured image tag of every application service, the revision each published component reports,
        and the last known good."""
        tags = {}
        for service in APP_SERVICES:
            ref = ex.sh(
                f"image {service}",
                f"docker service inspect --format '{{{{.Spec.TaskTemplate.ContainerSpec.Image}}}}' {dx.STACK}_{service}",
                check=False,
            )
            tags[service] = next((v for v, sha in SHA.items() if ref.split("@")[0].endswith(":" + sha)), ref)
        ex.sh(
            "smoke check without expected revision (observation)",
            "cd /work && python3 scripts/deploy/smoke_check.py --attempts 1 --out /tmp/observe.json",
            check=False,
        )
        report = json.loads(ex.sh("read observation", "cat /tmp/observe.json", keep=1))
        revisions = {
            c["component"]: next((v for v, sha in SHA.items() if c["revision"] == sha), c["revision"])
            for c in report["checks"]
            if c["kind"] == "version"
        }
        lkg_sha = ex.sh("last known good", f"cat {STATE}/last-known-good 2>/dev/null || true", check=False)
        lkg = next((v for v, sha in SHA.items() if sha == lkg_sha.strip()), lkg_sha.strip() or None)
        return {"service_images": tags, "reported_revisions": revisions, "last_known_good": lkg}

    def read_json(path: str) -> Any:
        raw = ex.sh(f"read {path}", f"cat {path} 2>/dev/null || echo null", check=False, keep=1)
        return json.loads(raw)

    def failed_checks(report: Any) -> list[str]:
        return [c["id"] for c in (report or {}).get("checks", []) if c["result"] != "pass"]

    deploy_steps = [
        "Check dev environment before deploy",
        "Run ticketing-service migrations",
        "Deploy stack",
        "Check dev environment after deploy",
    ]
    verify_steps = [
        # "Check that dev runs this commit and record the image digests" needs registry digests (no registry here).
        "Smoke check dev through the published ports",
        "Smoke check essential functions (NFR-073)",
        "Record dev last known good (NFR-073)",
    ]

    def pipeline(version: str, phase: str) -> dict[str, Any]:
        env = job_env(version, phase)
        ex.sh(f"{phase}: runner temp", f"mkdir -p {env['RUNNER_TEMP']}")
        started = time.time()
        deploy = run_job("deploy-dev", deploy_steps, env)
        verify = run_job("verify-dev", verify_steps, env) if deploy["result"] == "pass" else {"result": "skipped"}
        smoke = read_json(f"{env['RUNNER_TEMP']}/smoke/smoke-dev.json")
        return {
            "version": version,
            "seconds": round(time.time() - started, 1),
            "deploy_dev": deploy,
            "verify_dev": verify,
            "smoke": smoke,
            "smoke_failed_checks": failed_checks(smoke),
            "after": running(),
        }

    def recover(phase: str) -> dict[str, Any]:
        out_dir = f"/work/rollback-{phase}"
        started = time.time()
        ex.sh(
            f"{phase}: rollback.sh rollback",
            f"cd /work && bash scripts/deploy/rollback.sh rollback {out_dir}",
            check=False,
            keep=4000,
        )
        exit_code = ex.steps[-1]["exit_code"]
        return {
            "exit_code": exit_code,
            "seconds": round(time.time() - started, 1),
            "rollback_txt": ex.sh("read rollback.txt", f"cat {out_dir}/rollback.txt", check=False, keep=4000),
            "smoke": read_json(f"{out_dir}/smoke.json"),
            "after": running(),
        }

    def all_at(state: dict[str, Any], version: str) -> bool:
        return set(state["service_images"].values()) == {version} and set(state["reported_revisions"].values()) == {
            version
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
                "met128=1",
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
            "install bash, curl, openssl, python3",
            ["docker", "exec", name, "apk", "add", "--no-cache", "bash", "curl", "openssl", "python3"],
        )

        for version in "ABCD":
            for img, (dockerfile, target) in dx.IMAGES.items():
                target_flag = f" --target {target}" if target else ""
                ex.sh(
                    f"build {img} {version}",
                    f"docker build -q{target_flag} --build-arg GIT_SHA={SHA[version]} "
                    f"-f /repo/{dockerfile} -t {image(img, version)} /repo",
                    keep=300,
                )
        ex.sh(
            "C: core-backend cannot start (configuration error)",
            f"printf 'FROM {image('core-backend', 'C')}\\nENV DJANGO_SETTINGS_MODULE=config.nfr073_broken\\n' "
            f"| docker build -q -t {image('core-backend', 'C')} -",
            keep=300,
        )
        ex.sh(
            "D: ticketing-service:D is the B image (wrong artefact under the tag)",
            f"docker tag {image('ticketing-service', 'B')} {image('ticketing-service', 'D')}",
        )

        # A Windows checkout has CRLF line endings, which bash rejects: run the scripts from an LF copy.
        ex.sh(
            "LF copy of scripts, deploy and workflows",
            "mkdir -p /work && cp -r /repo/scripts /repo/deploy /repo/.github /work/ && "
            "find /work -type f \\( -name '*.sh' -o -name '*.yml' -o -name '*.yaml' -o -name '*.py' \\) "
            "-exec sed -i 's/\\r$//' {} +",
        )
        ex.sh("setup-dev-host.sh", "cd /work && bash scripts/infra/setup-dev-host.sh", keep=500)

        # A: the first deployment of a stack deploys before the migration job (dev.yml header, NFR-098 demo).
        env_a = job_env("A", "a")
        ex.sh("a: runner temp", f"mkdir -p {env_a['RUNNER_TEMP']}")
        first = {"Deploy stack": step("deploy-dev", "Deploy stack", env_a)}
        ex.sh(
            "wait for ticketing-db",
            f"for i in $(seq 1 90); do c=$(docker ps -q --filter label=com.docker.swarm.service.name={dx.STACK}_ticketing-db | head -n1); "
            '[ -n "$c" ] && docker exec "$c" pg_isready -q -U ticketing -d ticketing && exit 0; sleep 2; done; exit 1',
        )
        for step_name in ("Run ticketing-service migrations", "Check dev environment after deploy"):
            first[step_name] = step("deploy-dev", step_name, env_a)
        verify_a = run_job("verify-dev", verify_steps, env_a)
        evidence["phases"]["a_first_deployment"] = {
            "deploy_dev": first,
            "verify_dev": verify_a,
            "smoke": read_json(f"{env_a['RUNNER_TEMP']}/smoke/smoke-dev.json"),
            "after": running(),
        }
        a = evidence["phases"]["a_first_deployment"]
        check(
            "A deployed, smoke check passed, recorded as last known good",
            not any(first.values()) and verify_a["result"] == "pass" and a["after"]["last_known_good"] == "A",
            {"deploy": first, "verify": verify_a["result"], "after": a["after"]},
        )

        b = evidence["phases"]["b_new_version"] = pipeline("B", "b")
        check(
            "B (new version) validated: pipeline passed, every component reports B, last known good is B",
            b["deploy_dev"]["result"] == "pass"
            and b["verify_dev"]["result"] == "pass"
            and all_at(b["after"], "B")
            and b["after"]["last_known_good"] == "B",
            {k: b[k] for k in ("deploy_dev", "verify_dev", "smoke_failed_checks", "after")},
        )

        c = evidence["phases"]["c_core_cannot_start"] = pipeline("C", "c")
        c["core_update_status"] = json.loads(
            ex.sh(
                "core UpdateStatus",
                f"docker service inspect --format '{{{{json .UpdateStatus}}}}' {dx.STACK}_core-backend",
                check=False,
            )
            or "null"
        )
        ex.sh(
            "c: operator smoke check against C",
            f"cd /work && python3 scripts/deploy/smoke_check.py --expected-revision {SHA['C']} --attempts 1 "
            "--out /work/operator-c.json",
            check=False,
            keep=3000,
        )
        c["operator_smoke_exit"] = ex.steps[-1]["exit_code"]
        c["operator_smoke"] = read_json("/work/operator-c.json")
        check(
            "C failed: deploy-dev failed, Swarm rolled core back, the smoke check against C fails, last known good stays B",
            c["deploy_dev"]["result"] == "fail"
            and (c["core_update_status"] or {}).get("State") == "rollback_completed"
            and c["after"]["service_images"]["core-backend"] == "B"
            and c["operator_smoke_exit"] == 1
            and "SC-05" in failed_checks(c["operator_smoke"])
            and c["after"]["last_known_good"] == "B",
            {
                "deploy_dev": c["deploy_dev"],
                "core_update_status": c["core_update_status"],
                "failed_checks": failed_checks(c["operator_smoke"]),
                "after": c["after"],
            },
        )
        rc = evidence["phases"]["c_recovery"] = recover("c")
        check(
            "C recovered: rollback passed, every component runs and reports B, essential functions pass",
            rc["exit_code"] == 0
            and (rc["smoke"] or {}).get("result") == "pass"
            and (rc["smoke"] or {}).get("expectedRevision") == SHA["B"]
            and all_at(rc["after"], "B"),
            {"exit_code": rc["exit_code"], "failed_checks": failed_checks(rc["smoke"]), "after": rc["after"]},
        )

        d = evidence["phases"]["d_wrong_artefact"] = pipeline("D", "d")
        check(
            "D failed: deploy-dev passed, the NFR-073 smoke check failed on ticketing's revision, last known good stays B",
            d["deploy_dev"]["result"] == "pass"
            and d["verify_dev"].get("failed_step") == "Smoke check essential functions (NFR-073)"
            and failed_checks(d["smoke"]) == ["SC-10"]
            and d["after"]["last_known_good"] == "B",
            {k: d[k] for k in ("deploy_dev", "verify_dev", "smoke_failed_checks", "after")},
        )
        rd = evidence["phases"]["d_recovery"] = recover("d")
        check(
            "D recovered: rollback passed, every component runs and reports B, essential functions pass",
            rd["exit_code"] == 0 and (rd["smoke"] or {}).get("result") == "pass" and all_at(rd["after"], "B"),
            {"exit_code": rd["exit_code"], "failed_checks": failed_checks(rd["smoke"]), "after": rd["after"]},
        )

        evidence["history_log"] = ex.sh("history", f"cat {STATE}/history.log", check=False, keep=4000)
        show = ex.sh("rollback.sh show", "cd /work && bash scripts/deploy/rollback.sh show", check=False, keep=4000)
        evidence["rollback_show"] = show
        history = evidence["history_log"]
        check(
            "results retained: history has both recorded versions and both rollbacks",
            f"recorded {SHA['A']}" in history
            and f"recorded {SHA['B']}" in history
            and history.count(f"rollback {SHA['B']} pass") == 2,
            history.splitlines(),
        )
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
        result="pass" if len(evidence["checks"]) == 6 and not failed and "error" not in evidence else "fail",
        steps=ex.steps,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"NFR-073 {evidence['result']}: {len(evidence['checks']) - len(failed)} passed, {len(failed)} failed")
    return 0 if evidence["result"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    raise SystemExit(main(parser.parse_args().out.resolve()))
