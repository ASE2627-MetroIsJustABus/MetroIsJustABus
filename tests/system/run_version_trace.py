# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5"]
# ///
"""NFR-094 / MET-142: source revision -> built image -> running version, on the MET-83 stack.

Reuses run_distributed_architecture.demonstrate() unchanged (build from a snapshot of the working tree, start,
NFR-001 journey). On the healthy stack (`on_stack`, before teardown):
1. rebuild the application images with GIT_SHA=$(git rev-parse HEAD) and BUILD_TIME, recreate every role;
2. every HTTP role answers /health/version (web: /version.json) with that revision;
3. scripts/deploy/whats-running.sh --expect <sha> reconciles every service with no mismatch;
4. scripts/deploy/record-deployment.sh writes the deployment record;
5. drill: payment-sim rebuilt with another revision -> whats-running.sh reports the mismatch (exit 2).

The working tree may differ from HEAD; GIT_SHA names the commit the snapshot is based on (recorded as git_dirty).

    uv run tests/system/run_version_trace.py --out docs/testing/nfr-094-version-trace --stack-evidence <tmp>/met83.json
"""

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: heterogeneous JSON evidence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_distributed_architecture import demonstrate  # noqa: E402

BUILDS = ("core-api", "ticketing-api", "notification-api", "payment-sim", "web")
ROLES = (
    "core-api",
    "core-relay",
    "ticketing-api",
    "relay",
    "notification-api",
    "notification-consumer",
    "payment-sim",
    "web",
)
HTTP = {
    "core-api": "core-backend",
    "ticketing-api": "ticketing-service",
    "notification-api": "notification-service",
    "payment-sim": "payment-sim",
}
PROBE = "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health/version', timeout=5).read().decode())"
OTHER_SHA = "0" * 40


def git(*args: str) -> str:
    return subprocess.run(("git", "-C", str(ROOT), *args), capture_output=True, text=True, check=True).stdout.strip()


def script(name: str, *args: str) -> tuple[int, str]:
    result = subprocess.run(
        ("bash", f"scripts/deploy/{name}", *args),
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    return result.returncode, (result.stdout + result.stderr).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stack-evidence", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    sha = git("rev-parse", "HEAD")
    evidence: dict[str, Any] = {
        "requirement": "NFR-094",
        "ticket": "MET-142",
        "environment": "MET-83 disposable Docker Compose stack; NOT the dev VM",
        "revision": sha,
        "commit_subject": git("log", "-1", "--format=%s", sha),
        "git_dirty": bool(git("status", "--porcelain")),
        "started_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "checks": [],
    }

    def check(name: str, ok: bool, observed: Any) -> None:
        evidence["checks"].append({"check": name, "result": "pass" if ok else "fail", "observed": observed})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {json.dumps(observed)[:300]}", flush=True)

    def answer(dc: Any, service: str, tries: int = 60) -> str:
        """The role's /health/version answer, waiting for the recreated container to serve."""
        for _ in range(tries):
            out = dc("exec", "-T", service, "python", "-c", PROBE, check=False).strip()
            if out.startswith("{"):
                return out.splitlines()[-1]
            time.sleep(2)
        raise RuntimeError(f"{service} did not answer /health/version")

    def on_stack(project: str, dc: Any) -> None:
        evidence["project"] = project
        built_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        dc("build", "--build-arg", f"GIT_SHA={sha}", "--build-arg", f"BUILD_TIME={built_at}", *BUILDS, timeout=1800)
        dc("up", "-d", "--no-deps", "--force-recreate", *ROLES, timeout=600)
        versions: dict[str, Any] = {}
        for service, name in HTTP.items():
            raw = answer(dc, service)
            versions[service] = json.loads(raw)
            check(
                f"{service} /health/version names the built revision",
                versions[service].get("revision") == sha and versions[service].get("service") == name,
                versions[service],
            )
        raw = ""
        for _ in range(60):
            raw = dc("exec", "-T", "web", "wget", "-q", "-O", "-", "http://127.0.0.1:8080/version.json", check=False)
            if raw.strip().startswith("{"):
                break
            time.sleep(2)
        raw = raw.strip()
        versions["web"] = json.loads(raw)
        check("web /version.json names the built revision", versions["web"].get("revision") == sha, versions["web"])
        evidence["versions"] = versions

        code, text = script("whats-running.sh", "--project", project, "--expect", sha)
        evidence["whats_running"] = {"exit_code": code, "output": text.splitlines()}
        check("whats-running.sh reconciles every service with no mismatch", code == 0 and "OK:" in text, code)

        code, text = script(
            "record-deployment.sh",
            "--project",
            project,
            "--environment",
            "local-met83",
            "--out",
            out.as_posix(),
        )
        record = json.loads((out / "deployment-record.json").read_text(encoding="utf-8"))
        with_version = [s["service"] for s in record["services"] if s["version"]]
        check(
            "record-deployment.sh writes the record with every HTTP role's /health/version",
            code == 0 and set(HTTP) | {"web"} <= set(with_version),
            {"exit_code": code, "services": len(record["services"]), "with_version": with_version},
        )

        dc("build", "--build-arg", f"GIT_SHA={OTHER_SHA}", "payment-sim", timeout=900)
        dc("up", "-d", "--no-deps", "--force-recreate", "payment-sim", timeout=600)
        answer(dc, "payment-sim")
        code, text = script("whats-running.sh", "--project", project, "--expect", sha)
        evidence["mismatch_drill"] = {"exit_code": code, "output": text.splitlines()}
        check(
            "drill: payment-sim on another revision is flagged as a mismatch",
            code == 2 and "payment-sim: running " + OTHER_SHA in text and "different revisions" in text,
            code,
        )

    error = None
    try:
        demonstrate(args.stack_evidence.resolve(), on_stack=on_stack)
    except Exception as exc:  # noqa: BLE001 - recorded in the evidence, then the run fails
        error = f"{type(exc).__name__}: {str(exc)[:2000]}"
        print(f"[ERROR] {error}", file=sys.stderr)
    failed = [c for c in evidence["checks"] if c["result"] == "fail"]
    evidence.update(
        finished_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        error=error,
        result="pass" if evidence["checks"] and not failed and not error else "fail",
    )
    out.mkdir(parents=True, exist_ok=True)
    (out / "live-check.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"NFR-094 {evidence['result']}: {len(evidence['checks']) - len(failed)} passed, {len(failed)} failed")
    return 0 if evidence["result"] == "pass" else 1


if __name__ == "__main__":
    if not sys.flags.utf8_mode:
        raise SystemExit(subprocess.run((sys.executable, "-X", "utf8", *sys.argv), check=False).returncode)
    raise SystemExit(main())
