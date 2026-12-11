"""NFR-100: bounded, serialized Swarm release acceptance and application-only recovery.

Uses the active Docker CLI context; never reads secret contents or existing dotenv files.
State belongs on the fixed environment manager host. All deploy/manual callers must use it.
"""

from __future__ import annotations

import argparse
import copy
import http.client
import io
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any  # Any: Docker ServiceSpec and persisted JSON have heterogeneous, versioned shapes.
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
LABEL = "metro.release.attempt"


def command(args: Sequence[str | Path], *, timeout: int = 60, output: Path | None = None) -> str:
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        # Do not echo arbitrary subprocess output: settings failures could expose credentials.
        raise RuntimeError(f"{args[0]} command failed (exit {result.returncode})")
    return result.stdout.strip()


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


@contextmanager
def release_lock(state: Path) -> Iterator[None]:
    state.mkdir(parents=True, exist_ok=True)
    lock = state / ".release-lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise RuntimeError("release locked; inspect active/abandoned attempt before manual recovery") from None
    try:
        yield
    finally:
        lock.rmdir()


def image_of(service: dict[str, Any]) -> str:
    return service["Spec"]["TaskTemplate"]["ContainerSpec"]["Image"]


class Engine:
    def __init__(self, stack: str, repo: str, timeout: int = 300, interval: float = 2) -> None:
        self.stack, self.repo = stack, repo
        self.timeout, self.interval = timeout, interval
        self.roles: dict[str, str] = {}

    def identity(self) -> str:
        info = json.loads(command(["docker", "info", "--format", "{{json .}}"]))
        if not info["Swarm"]["ControlAvailable"]:
            raise RuntimeError("active Swarm manager required")
        return info["Swarm"]["Cluster"]["ID"] + ":" + self.stack

    def inspect(self, name: str) -> dict[str, Any]:
        return json.loads(command(["docker", "service", "inspect", name]))[0]

    def plan(self, files: Sequence[str | Path]) -> dict[str, str]:
        # Same explicitly formatted application-image convention as rollback.sh; infra is excluded.
        roles = {}
        for file in files:
            service = None
            in_services = False
            for line in Path(file).read_text(encoding="utf-8").splitlines():
                if line == "services:":
                    in_services = True
                    continue
                if line and not line.startswith((" ", "#")):
                    in_services = False
                match = re.fullmatch(r"  ([a-z0-9_-]+):", line)
                if match and in_services:
                    service = match[1]
                match = re.fullmatch(r"    image: ghcr.io/\$\{REPO\}/([a-z0-9-]+):\$\{TAG\}", line)
                if match and in_services and service:
                    ref = f"ghcr.io/{self.repo}/{match[1]}:{os.environ['TAG']}"
                    image = json.loads(command(["docker", "image", "inspect", ref]))[0]
                    digests = [d for d in image.get("RepoDigests", []) if d.startswith(ref.rsplit(":", 1)[0] + "@")]
                    roles[self.stack + "_" + service] = (
                        ref + "@" + digests[0].split("@", 1)[1] if digests else image["Id"]
                    )
        if not roles:
            raise RuntimeError("no application roles found; refuse empty release")
        self.roles = roles
        return roles

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {name: {"ID": s["ID"], "Spec": s["Spec"]} for name in self.roles for s in [self.inspect(name)]}

    def deploy(self, files: Sequence[str | Path], images: dict[str, str], attempt: str) -> None:
        # No "version": the stack files declare none, and Docker refuses to merge files whose versions differ.
        override = {
            "services": {
                name.removeprefix(self.stack + "_"): {"image": image, "deploy": {"labels": {LABEL: attempt}}}
                for name, image in images.items()
            },
        }
        with tempfile.TemporaryDirectory(prefix="metro-release-") as temp:
            path = Path(temp) / "images.json"
            path.write_text(json.dumps(override), encoding="utf-8")
            args = ["docker", "stack", "deploy", "--resolve-image", "never"]
            for file in [*files, str(path)]:
                args += ["-c", str(file)]
            command([*args, self.stack], timeout=120)

    def wait(self, images: dict[str, str], *, allow_rollback: bool = False) -> None:
        deadline = time.monotonic() + self.timeout
        while True:
            pending = []
            for name, image in images.items():
                service = self.inspect(name)
                state = service.get("UpdateStatus", {}).get("State", "")
                if state in {"paused", "rollback_paused"} or (
                    state in {"rollback_started", "rollback_completed"} and not allow_rollback
                ):
                    raise RuntimeError(f"{name}: update {state}")
                if image_of(service) != image:
                    raise RuntimeError(f"{name}: application artifact mismatch")
                replicas = service["Spec"].get("Mode", {}).get("Replicated", {}).get("Replicas", 1)
                ids = command(["docker", "service", "ps", "--filter", "desired-state=running", "-q", name]).splitlines()
                tasks = json.loads(command(["docker", "inspect", "--type", "task", *ids])) if ids else []
                if (
                    replicas < 1
                    or len(tasks) != replicas
                    or state in {"updating", "rollback_started"}
                    or any(
                        t["Status"]["State"] != "running" or t["Spec"]["ContainerSpec"]["Image"] != image for t in tasks
                    )
                ):
                    pending.append(name)
            if not pending:
                return
            if time.monotonic() >= deadline:
                raise RuntimeError("convergence timeout: " + ", ".join(pending))
            time.sleep(self.interval)  # Bounded readiness polling, not a test interleaving assertion.

    def update(self, current: dict[str, Any], spec: dict[str, Any]) -> None:
        # Optimistic Docker API version check prevents a read/modify/write race. dial-stdio
        # uses the same context/auth transport as the CLI; no daemon socket or secret is opened here.
        path = f"/services/{quote(current['ID'])}/update?version={current['Version']['Index']}"
        body = json.dumps(spec).encode()
        request = (
            f"POST {path} HTTP/1.1\r\nHost: docker\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
            + body
        )
        result = subprocess.run(
            ["docker", "system", "dial-stdio"], input=request, capture_output=True, timeout=60, check=False
        )

        class ResponseSocket:
            def makefile(self, *args: Any, **kwargs: Any) -> io.BytesIO:
                return io.BytesIO(result.stdout)

        response_socket: Any = ResponseSocket()  # HTTPResponse only needs this in-memory makefile adapter.
        response = http.client.HTTPResponse(response_socket)
        response.begin()
        if result.returncode or response.status != 200:
            raise RuntimeError(f"service restore rejected ({response.status}); inspect Docker update/version")
        response.read()

    def restore(self, accepted: dict[str, Any], attempt: str) -> None:
        problems = []
        saved = accepted["services"]
        for name, old in saved.items():
            try:
                current = self.inspect(name)
                if current["ID"] != old["ID"]:
                    raise RuntimeError("service replaced outside this release")
                if current["Spec"] != old["Spec"]:
                    if current["Spec"].get("Labels", {}).get(LABEL) != attempt:
                        raise RuntimeError("foreign release owns service; refusing stale recovery")
                    self.update(current, copy.deepcopy(old["Spec"]))
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                problems.append(f"{name}: {exc}")
        owned = command(
            ["docker", "service", "ls", "--filter", f"label={LABEL}={attempt}", "--format", "{{.Name}}"]
        ).splitlines()
        for name in (self.roles.keys() | set(owned)) - saved.keys():
            try:
                if self.inspect(name)["Spec"].get("Labels", {}).get(LABEL) != attempt:
                    raise RuntimeError("foreign new role; refusing removal")
                command(["docker", "service", "rm", name])
            except RuntimeError as exc:
                problems.append(f"{name}: {exc}")
        if problems:
            raise RuntimeError("; ".join(problems))
        self.roles = {name: image_of(s) for name, s in saved.items()}

    def verify_snapshot(self, saved: dict[str, dict[str, Any]]) -> None:
        for name, old in saved.items():
            current = self.inspect(name)
            if current["ID"] != old["ID"] or current["Spec"] != old["Spec"]:
                raise RuntimeError(f"{name}: restored application configuration differs from acceptance")


class Coordinator:
    def __init__(self, engine: Engine, state: Path, post: Callable[[], None], smoke: Callable[[str], None]) -> None:
        self.engine, self.state, self.post, self.smoke = engine, Path(state), post, smoke
        self.accepted = self.state / "accepted-release.json"

    def previous(self) -> dict[str, Any] | None:
        old = json.loads(self.accepted.read_text(encoding="utf-8")) if self.accepted.exists() else None
        if old and old["identity"] != self.engine.identity():
            raise RuntimeError("accepted release identity differs from target Swarm/stack")
        return old

    def checks(self, revision: str, images: dict[str, str], *, recovering: bool = False) -> None:
        self.phase = "convergence"
        self.engine.wait(images, allow_rollback=recovering)
        self.phase = "readiness"
        self.post()
        self.phase = "smoke"
        self.smoke(revision)

    def recover(self, old: dict[str, Any], attempt: str) -> None:
        self.engine.restore(old, attempt)
        self.checks(old["revision"], {n: image_of(s) for n, s in old["services"].items()}, recovering=True)
        self.engine.verify_snapshot(old["services"])

    def deploy(
        self, revision: str, files: Sequence[str | Path], prepare: Callable[[], None] | None = None
    ) -> dict[str, Any]:
        with release_lock(self.state):
            old = self.previous()
            attempt = uuid.uuid4().hex
            report: dict[str, Any] = {
                "revision": revision,
                "attempt": attempt,
                "deployment": "fail",
                "recovery": "not-needed",
            }
            touched = False
            self.phase = "image-plan"
            try:
                images = self.engine.plan(files)
                if old and old["services"].keys() - images.keys():
                    raise RuntimeError("application role removal needs an explicit compatible release plan")
                if prepare:
                    self.phase = "prepare"
                    prepare()
                self.phase = "deploy"
                touched = True  # stack deploy can partially apply even when its CLI exits nonzero.
                self.engine.deploy(files, images, attempt)
                self.checks(revision, images)
                saved = self.engine.snapshot()
                if {n: image_of(s) for n, s in saved.items()} != images:
                    raise RuntimeError("application identities changed before acceptance")
                atomic_json(
                    self.accepted, {"identity": self.engine.identity(), "revision": revision, "services": saved}
                )
                report["deployment"] = "pass"
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                report["error"] = str(exc)
                report["failedPhase"] = self.phase
                if old:
                    try:
                        if touched:
                            self.recover(old, attempt)
                        else:
                            self.checks(old["revision"], {n: image_of(s) for n, s in old["services"].items()})
                        report["recovery"] = "pass" if touched else "unchanged-verified"
                    except (RuntimeError, OSError, subprocess.TimeoutExpired) as recovery_error:
                        report["recovery"] = "fail"
                        report["recoveryError"] = str(recovery_error)
                else:
                    report["recovery"] = "no-accepted-release"
            atomic_json(self.state / "attempts" / (attempt + ".json"), report)
            return report

    def verify(self, revision: str) -> None:
        with release_lock(self.state):
            old = self.previous()
            if not old or old["revision"] != revision:
                raise RuntimeError("revision is not the accepted release; stale record refused")
            self.checks(revision, {n: image_of(s) for n, s in old["services"].items()}, recovering=True)
            self.engine.verify_snapshot(old["services"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("deploy", "verify", "recover"))
    parser.add_argument("--stack", default=os.environ.get("STACK_NAME", "metro"))
    parser.add_argument("--state", type=Path)
    parser.add_argument("--file", action="append", default=[])
    parser.add_argument("--revision", default=os.environ.get("TAG"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.revision:
        os.environ["TAG"] = args.revision
    state = args.state or Path(os.environ.get("DEPLOY_STATE_DIR", str(Path.home() / ".metro-deploy" / args.stack)))
    engine = Engine(args.stack, os.environ.get("REPO", ""), timeout=int(os.environ.get("POST_TIMEOUT_SECONDS", "300")))
    out = args.out or state / "latest-attempt.json"

    post_checks = 0
    smoke_checks = 0

    def post() -> None:
        nonlocal post_checks
        post_checks += 1
        command(
            [
                "bash",
                "-c",
                os.environ.get("ROLLBACK_POST_CHECK", f"bash {HERE.as_posix()}/check-dev-environment.sh post"),
            ],
            timeout=engine.timeout + 30,
            output=out.parent / f"post-{post_checks}.txt",
        )

    def smoke(revision: str) -> None:
        nonlocal smoke_checks
        smoke_checks += 1
        if custom := os.environ.get("RELEASE_SMOKE_COMMAND"):
            os.environ["RELEASE_EXPECTED_REVISION"] = revision
            command(["bash", "-c", custom], timeout=240, output=out.parent / f"smoke-{smoke_checks}.txt")
            return
        command(
            [
                os.environ.get("PYTHON", "python3"),
                str(HERE / "smoke_check.py"),
                "--expected-revision",
                revision,
                "--out",
                str(out.parent / f"smoke-{smoke_checks}.json"),
            ],
            timeout=240,
        )

    coordinator = Coordinator(engine, state, post, smoke)
    try:
        if args.action == "deploy":
            if not args.revision or not args.file:
                raise RuntimeError("revision and stack files required")
            prepare_cmd = os.environ.get("RELEASE_PREPARE")

            def prepare() -> None:
                if prepare_cmd:
                    command(["bash", "-c", prepare_cmd], timeout=600)

            report = coordinator.deploy(args.revision, args.file, prepare=prepare if prepare_cmd else None)
        elif args.action == "verify":
            coordinator.verify(args.revision or "")
            report = {"deployment": "pass", "recovery": "not-needed", "verification": "pass"}
        else:
            with release_lock(state):
                old = coordinator.previous()
                if not old:
                    raise RuntimeError("no accepted release; cannot recover")
                engine.roles = {n: image_of(s) for n, s in old["services"].items()}
                # Manual recovery is allowed only from the last recorded failed attempt.
                attempts = sorted((state / "attempts").glob("*.json"), key=lambda p: p.stat().st_mtime)
                attempt = json.loads(attempts[-1].read_text())["attempt"] if attempts else ""
                coordinator.recover(old, attempt)
                report = {"deployment": "fail", "recovery": "pass", "manual": True}
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        report = {"deployment": "fail", "recovery": "not-run", "error": str(exc)}
    atomic_json(out, report)
    print(json.dumps(report))
    return 0 if report["deployment"] == "pass" or report.get("manual") else 1


if __name__ == "__main__":
    raise SystemExit(main())
