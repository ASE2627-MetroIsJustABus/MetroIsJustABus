# /// script
# requires-python = ">=3.13"
# ///
"""MET-148 real Swarm exercise; synthetic API/worker fixture, not a Django E2E proof.

Uses one verified task-owned docker:dind daemon; never initializes the outer daemon.
The fixture has real HTTP readiness/catalogue reads and a durable SQLite record.
"""

import argparse
import json
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any  # Any: heterogeneous command/evidence JSON and Docker ServiceSpecs.

ROOT = Path(__file__).resolve().parents[2]
SERVER = r"""import os,sqlite3,time,json
from http.server import BaseHTTPRequestHandler,HTTPServer
if os.getenv("FAIL_START") == "1":
    raise RuntimeError("MET148 controlled startup failure")
if os.getenv("ROLE") == "worker":
    while True: time.sleep(1)
os.makedirs("/data",exist_ok=True)
with sqlite3.connect("/data/fixture.sqlite3") as db:
    db.execute("create table if not exists catalog (id integer primary key, title text)")
    db.execute("insert or ignore into catalog values (1,'MET148 durable ticket type')")
class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        ready = os.getenv("FAIL_READY") != "1"
        code = 503 if self.path == "/health/ready" and not ready else 200
        with sqlite3.connect("/data/fixture.sqlite3") as db:
            record = db.execute("select title from catalog where id=1").fetchone()[0]
        body=json.dumps({"revision":os.environ["REVISION"],"record":record,"configuration":os.getenv("CONFIGURATION"),"ready":ready}).encode()
        self.send_response(code);self.send_header("Content-Type","application/json");self.end_headers();self.wfile.write(body)
    def log_message(self,*args: object) -> None: pass
HTTPServer(("0.0.0.0",8000),Handler).serve_forever()
"""
PROBE = r"""import json,os,sys,time,urllib.request,urllib.error
from pathlib import Path
from typing import Any  # Any: heterogeneous command/evidence JSON and Docker ServiceSpecs.
observations=[]
for attempt in range(10):
    try:
        with urllib.request.urlopen("http://127.0.0.1:18000/health/ready",timeout=2) as response:
            body=json.load(response)
        assert body["ready"] and body["record"] == "MET148 durable ticket type"
        if "--smoke" in sys.argv:
            assert body["revision"] == os.environ["RELEASE_EXPECTED_REVISION"]
            with urllib.request.urlopen("http://127.0.0.1:18000/catalog",timeout=2) as response:
                assert json.load(response)["record"] == "MET148 durable ticket type"
        observations.append({"status":200,**body})
        break
    except (OSError,AssertionError) as error:
        observations.append({"status":getattr(error,"code",None),"error":type(error).__name__})
        time.sleep(0.25)
else:
    Path("/exercise/probes").mkdir(exist_ok=True)
    Path("/exercise/probes/failed.json").write_text(json.dumps(observations))
    raise SystemExit(1)
print(json.dumps(observations[-1]))
"""
STACK = """version: "3.8"
services:
  api:
    image: ghcr.io/${REPO}/fixture:${TAG}
    environment:
      CONFIGURATION: baseline
    volumes:
      - records:/data
    ports:
      - target: 8000
        published: 18000
        mode: host
    deploy:
      replicas: 1
      update_config:
        order: stop-first
        failure_action: rollback
        monitor: 3s
      rollback_config:
        order: stop-first
        failure_action: pause
        monitor: 3s
  worker:
    image: ghcr.io/${REPO}/fixture:${TAG}
    environment:
      ROLE: worker
    deploy:
      replicas: 1
      update_config:
        order: stop-first
        failure_action: rollback
        monitor: 3s
      rollback_config:
        order: stop-first
        failure_action: pause
        monitor: 3s
volumes:
  records:
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daemon")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    name = args.daemon or "met148-dind-" + uuid.uuid4().hex[:10]
    evidence = {
        "requirement": "NFR-100",
        "fixture": "synthetic API/worker + SQLite; production coordinator and real Swarm",
        "steps": [],
        "result": "incomplete",
    }

    def run(label: str, command: list[str], expected: int | None = 0, timeout: int = 180) -> str:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        step = {
            "label": label,
            "command": command,
            "exit": result.returncode,
            "output": (result.stdout + result.stderr)[-3000:],
        }
        evidence["steps"].append(step)
        print(f"[{result.returncode}] {label}", flush=True)
        if expected is not None and result.returncode != expected:
            raise RuntimeError(f"{label}: expected {expected}, got {result.returncode}: {step['output']}")
        return result.stdout.strip()

    def shell(label: str, text: str, expected: int | None = 0, timeout: int = 180) -> str:
        return run(label, ["docker", "exec", name, "bash", "-c", text], expected, timeout)

    try:
        if not args.daemon:
            run(
                "start isolated daemon",
                [
                    "docker",
                    "run",
                    "-d",
                    "--privileged",
                    "--name",
                    name,
                    "--label",
                    "metro.task=MET-148",
                    "docker:29-dind",
                ],
            )
            deadline = time.monotonic() + 120
            while subprocess.run(
                ["docker", "exec", name, "docker", "info"], capture_output=True, check=False
            ).returncode:
                if time.monotonic() >= deadline:
                    raise RuntimeError("nested daemon readiness timeout")
                time.sleep(0.5)
            run("nested prerequisites", ["docker", "exec", name, "apk", "add", "--no-cache", "python3", "bash"])
            run("initialize nested Swarm only", ["docker", "exec", name, "sh", "-c", "docker swarm init >/dev/null"])
        owner = run(
            "verify task ownership", ["docker", "inspect", "--format", '{{index .Config.Labels "metro.task"}}', name]
        )
        if owner != "MET-148" or not name.startswith("met148-dind-"):
            raise RuntimeError("refusing unverified daemon")
        evidence["outerContext"] = run("outer context", ["docker", "context", "show"])
        evidence["outerSwarm"] = run(
            "outer swarm unchanged", ["docker", "info", "--format", "{{.Swarm.LocalNodeState}}"]
        )
        evidence["nestedVersion"] = shell("nested version", "docker version --format '{{.Server.Version}}'")
        with tempfile.TemporaryDirectory(prefix="met148-fixture-") as temp:
            work = Path(temp)
            for path, text in {
                "server.py": SERVER,
                "probe.py": PROBE,
                "stack.yml": STACK,
                "Dockerfile": 'FROM python:3.13-alpine\nARG REVISION\nENV REVISION=$REVISION\nCOPY server.py /server.py\nCMD ["python","/server.py"]\n',
            }.items():
                (work / path).write_text(text, encoding="utf-8")
            (work / "recover_release.py").write_bytes((ROOT / "scripts/deploy/recover_release.py").read_bytes())
            run("copy fixture/runtime", ["docker", "cp", str(work) + "/.", name + ":/exercise"])
        a, b, c = "a" * 40, "b" * 40, "c" * 40
        base = "cd /exercise; export REPO=met148/isolated POST_TIMEOUT_SECONDS=35 ROLLBACK_POST_CHECK='python3 /exercise/probe.py' RELEASE_SMOKE_COMMAND='python3 /exercise/probe.py --smoke'; "
        for revision in (a, b, c):
            shell(
                "build fixture " + revision[0],
                f"cd /exercise && docker build --build-arg REVISION={revision} -t ghcr.io/met148/isolated/fixture:{revision} .",
                timeout=600,
            )

        def deploy(label: str, revision: str, override: str = "", expected: int = 0) -> dict[str, Any]:
            shell(
                label,
                base
                + f"export TAG={revision}; python3 recover_release.py deploy --stack met148 --revision {revision} --state /exercise/state --file /exercise/stack.yml {override} --out /exercise/{label}.json",
                expected,
                timeout=240,
            )
            return json.loads(shell("read " + label, f"cat /exercise/{label}.json"))

        evidence["baseline"] = deploy("baseline", a)
        accepted = shell("accepted baseline", "cat /exercise/state/accepted-release.json")
        evidence["acceptedBaseline"] = json.loads(accepted)
        shell(
            "real failed build blocks promotion",
            base
            + "printf 'FROM alpine:3.23\nCOPY deliberately-missing-build-input /missing\n' > broken.Dockerfile; docker build -f broken.Dockerfile -t met148-broken . && echo promoted > /exercise/invalid-promotion",
            expected=None,
        )
        step = evidence["steps"][-1]
        assert (
            step["exit"] != 0 and "deliberately-missing-build-input" in step["output"] and "not found" in step["output"]
        )
        shell("promotion absent", "test ! -e /exercise/invalid-promotion")
        assert shell("acceptance unchanged after build", "cat /exercise/state/accepted-release.json") == accepted
        shell("post failed-build smoke", base + f"export RELEASE_EXPECTED_REVISION={a}; python3 probe.py --smoke")
        shell(
            "startup candidate configuration",
            "cat > /exercise/startup.json <<'JSON'\n"
            + json.dumps(
                {
                    "version": "3.8",
                    "services": {
                        "api": {"environment": {"CONFIGURATION": "candidate"}},
                        "worker": {"environment": {"FAIL_START": "1"}},
                    },
                }
            )
            + "\nJSON",
        )
        evidence["startupFailure"] = deploy("startup-failure", b, "--file /exercise/startup.json", expected=1)
        assert evidence["startupFailure"]["deployment"] == "fail" and evidence["startupFailure"]["recovery"] == "pass"
        assert evidence["startupFailure"]["failedPhase"] == "convergence"
        assert evidence["startupFailure"]["error"].startswith("met148_worker: update rollback_")
        assert (
            shell("acceptance unchanged after startup failure", "cat /exercise/state/accepted-release.json") == accepted
        )
        shell(
            "readiness candidate configuration",
            "cat > /exercise/readiness.json <<'JSON'\n"
            + json.dumps(
                {
                    "version": "3.8",
                    "services": {"api": {"environment": {"FAIL_READY": "1", "CONFIGURATION": "candidate"}}},
                }
            )
            + "\nJSON",
        )
        evidence["readinessFailure"] = deploy("readiness-failure", c, "--file /exercise/readiness.json", expected=1)
        assert (
            evidence["readinessFailure"]["deployment"] == "fail" and evidence["readinessFailure"]["recovery"] == "pass"
        )
        assert evidence["readinessFailure"]["failedPhase"] == "readiness"
        evidence["readinessObservations"] = json.loads(
            shell("failed readiness evidence", "cat /exercise/probes/failed.json")
        )
        assert any(row["status"] == 503 for row in evidence["readinessObservations"])
        assert (
            shell("acceptance unchanged after readiness failure", "cat /exercise/state/accepted-release.json")
            == accepted
        )
        evidence["recoveredRead"] = json.loads(
            shell("recovered business smoke", base + f"export RELEASE_EXPECTED_REVISION={a}; python3 probe.py --smoke")
        )
        assert evidence["recoveredRead"]["configuration"] == "baseline"
        evidence["recoveredServices"] = json.loads(
            shell("recovered specs", "docker service inspect met148_api met148_worker")
        )
        for service in evidence["recoveredServices"]:
            old = evidence["acceptedBaseline"]["services"][service["Spec"]["Name"]]
            assert service["Spec"] == old["Spec"]
        evidence["result"] = "pass"
        return 0
    except Exception as exc:
        evidence["error"] = str(exc)
        evidence["result"] = "fail"
        print(str(exc), flush=True)
        return 1
    finally:
        owner = subprocess.run(
            ["docker", "inspect", "--format", '{{index .Config.Labels "metro.task"}}', name],
            capture_output=True,
            text=True,
            check=False,
        )
        if owner.returncode == 0 and owner.stdout.strip() == "MET-148" and name.startswith("met148-dind-"):
            cleanup = subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True, text=True, check=False)
            evidence["cleanupExit"] = cleanup.returncode
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print("Evidence:", args.out, flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
