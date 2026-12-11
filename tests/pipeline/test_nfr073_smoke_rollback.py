"""NFR-073: deployment smoke checks and rollback to the last known good version (MET-128).

Spec: .ai/sdd/specs/deployment-smoke-rollback/. The smoke check runs against fake components (one local HTTP server
per published port); rollback.sh runs against a fake `docker` on PATH that records every call. The real exercise on
a Swarm is tests/system/run_smoke_rollback.py.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import ssl
import stat
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any  # Any: parsed YAML and JSON documents

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SMOKE = ROOT / "scripts/deploy/smoke_check.py"
ROLLBACK = ROOT / "scripts/deploy/rollback.sh"
CI = ROOT / ".github/workflows/ci.yml"
PROMOTE = ROOT / ".github/workflows/promote-prod.yml"
DEV_STACK = ROOT / "deploy/stack/dev.yml"
PROD_OVERRIDE = ROOT / "deploy/stack/prod.override.yml"

REPO = "example/metro"
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
COMPONENTS = ("web", "core", "ticketing", "notifications", "occupancy")

pytestmark = pytest.mark.req("NFR-073")

_spec = importlib.util.spec_from_file_location("smoke_check", SMOKE)
assert _spec is not None and _spec.loader is not None
smoke = importlib.util.module_from_spec(_spec)
sys.modules["smoke_check"] = smoke
_spec.loader.exec_module(smoke)


def load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


# --- Fake components --------------------------------------------------------------------------------------------

Reply = tuple[int, str, bytes]
# A reply with extra response headers, e.g. Location for a redirect.
HeaderReply = tuple[int, str, bytes, dict[str, str]]


def json_reply(body: Any, status: int = 200) -> Reply:
    return status, "application/json", json.dumps(body).encode()


def healthy_routes(component: str, revision: Callable[[], str]) -> dict[str, Callable[[], Reply]]:
    """Path (without query) -> reply of a healthy component that runs `revision()`."""

    def version() -> Reply:
        return json_reply({"service": component, "revision": revision()})

    ready = {"/health/ready": lambda: json_reply({"status": "ok"})}
    if component == "web":
        return {
            "/": lambda: (200, "text/html; charset=utf-8", b"<!doctype html><title>Metro</title>"),
            "/version.json": version,
            "/api/core/v1/lines": lambda: json_reply({"results": []}),
            "/health/ready": lambda: (200, "text/html", b"<!doctype html>"),
        }
    routes: dict[str, Callable[[], Reply]] = {**ready, "/health/version": version}
    if component == "core":
        routes |= {
            "/api/core/v1/lines": lambda: json_reply({"results": []}),
            "/api/core/v1/stops": lambda: json_reply({"results": []}),
            "/api/core/v1/auth/jwks": lambda: json_reply({"keys": [{"kty": "RSA", "kid": "k1"}]}),
        }
    elif component == "ticketing":
        routes["/api/ticketing/v1/ticket-types"] = lambda: json_reply({"results": []})
    elif component == "notifications":
        routes["/api/notifications/v1/inbox"] = lambda: json_reply(
            {"error": {"code": "NOT_AUTHENTICATED", "message": "Sign in.", "correlationId": "x"}}, 401
        )
    elif component == "occupancy":
        routes["/api/occupancy/v1/trips/00000000-0000-0000-0000-000000000000/expected-crowding"] = lambda: json_reply(
            {"tripId": "00000000-0000-0000-0000-000000000000", "expectedCrowding": "UNKNOWN"}
        )
    return routes


class FakeStack:
    """One HTTP server per published component; routes can be replaced per test."""

    def __init__(self, revision: Callable[[], str]) -> None:
        self.routes: dict[str, dict[str, Callable[[], Reply | HeaderReply]]] = {
            c: dict(healthy_routes(c, revision)) for c in COMPONENTS
        }
        self.methods: list[str] = []
        self.servers: dict[str, ThreadingHTTPServer] = {}
        for component in COMPONENTS:
            self.servers[component] = ThreadingHTTPServer(("127.0.0.1", 0), self._handler(component))
            threading.Thread(target=self.servers[component].serve_forever, daemon=True).start()

    def _handler(self, component: str) -> type[BaseHTTPRequestHandler]:
        stack = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self) -> None:
                stack.methods.append(self.command)
                route = stack.routes[component].get(self.path.split("?", 1)[0])
                reply = route() if route else json_reply({"error": {"code": "NOT_FOUND"}}, 404)
                status, ctype, body = reply[:3]
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                for name, value in (reply[3] if len(reply) == 4 else {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _reply

            def log_message(self, *args: Any) -> None:
                pass

        return Handler

    def env(self) -> dict[str, str]:
        ports = " ".join(f"{c}={self.servers[c].server_address[1]}" for c in COMPONENTS)
        return {"SMOKE_HOST": "127.0.0.1", "SMOKE_PORTS": ports}

    def close(self) -> None:
        for server in self.servers.values():
            server.shutdown()
            server.server_close()


@pytest.fixture
def stack() -> Iterator[FakeStack]:
    fake = FakeStack(lambda: SHA_B)
    yield fake
    fake.close()


def run_smoke(
    stack: FakeStack, tmp_path: Path, *args: str, extra_env: dict[str, str] | None = None
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
    out = tmp_path / "smoke.json"
    result = subprocess.run(
        [sys.executable, str(SMOKE), "--attempts", "1", "--interval", "0", "--out", str(out), *args],
        env={"PATH": os.environ["PATH"], **stack.env(), **(extra_env or {})},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    report = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    return result, report


def failed_ids(report: dict[str, Any]) -> set[str]:
    return {c["id"] for c in report["checks"] if c["result"] != "pass"}


# --- SR-01: the documented check list ---------------------------------------------------------------------------


def test_every_smoke_check_is_a_read_only_get() -> None:
    assert smoke.CHECKS, "no smoke checks defined"
    assert {c.method for c in smoke.CHECKS} == {"GET"}


def test_checks_cover_every_published_component_with_readiness_version_and_a_function() -> None:
    by_component: dict[str, set[str]] = {}
    for check in smoke.CHECKS:
        by_component.setdefault(check.component, set()).add(check.kind)
    assert set(by_component) == set(COMPONENTS)
    for component, kinds in by_component.items():
        assert "version" in kinds, component
        assert "function" in kinds, component
        if component != "web":
            assert "ready" in kinds, component


def test_check_ids_are_unique_and_documented() -> None:
    ids = [c.id for c in smoke.CHECKS]
    assert len(ids) == len(set(ids))
    doc = (ROOT / "docs/deploy/smoke-checks-and-rollback.md").read_text(encoding="utf-8")
    design = (ROOT / ".ai/sdd/specs/deployment-smoke-rollback/design.md").read_text(encoding="utf-8")
    for check in smoke.CHECKS:
        assert check.id in design, check.id
        assert check.path.split("?")[0].split("<")[0] in design, check.path
    assert "smoke_check.py" in doc and "rollback.sh rollback" in doc


def test_default_ports_are_the_ports_the_stack_publishes() -> None:
    published = {
        name: {str(p).split(":")[0] for p in spec.get("ports", [])}
        for name, spec in load(DEV_STACK)["services"].items()
    }
    service_of = {
        "web": "web",
        "core": "core-backend",
        "ticketing": "ticketing-service",
        "notifications": "notification-service",
        "occupancy": "occupancy-service",
    }
    assert set(smoke.DEFAULT_PORTS) == set(COMPONENTS)
    for component, port in smoke.DEFAULT_PORTS.items():
        assert str(port) in published[service_of[component]], component


# --- SR-01, SR-02: smoke check results --------------------------------------------------------------------------


def test_healthy_stack_on_the_expected_revision_passes(stack: FakeStack, tmp_path: Path) -> None:
    result, report = run_smoke(stack, tmp_path, "--expected-revision", SHA_B)
    assert result.returncode == 0, result.stdout + result.stderr
    assert report["result"] == "pass"
    assert report["expectedRevision"] == SHA_B
    assert failed_ids(report) == set()
    assert {c["id"] for c in report["checks"]} == {c.id for c in smoke.CHECKS}
    assert set(stack.methods) == {"GET"}, "the smoke check must not write"
    versions = {c["component"]: c["revision"] for c in report["checks"] if c["kind"] == "version"}
    assert versions == dict.fromkeys(COMPONENTS, SHA_B)


@pytest.mark.parametrize("check_id", [c.id for c in smoke.CHECKS if c.kind != "version"] if smoke.CHECKS else [])
def test_each_failing_check_fails_the_smoke_check(stack: FakeStack, tmp_path: Path, check_id: str) -> None:
    check = next(c for c in smoke.CHECKS if c.id == check_id)
    path = check.path.split("?")[0].replace("<nil>", "00000000-0000-0000-0000-000000000000")
    stack.routes[check.component][path] = lambda: json_reply({"error": {"code": "UNEXPECTED"}}, 500)
    result, report = run_smoke(stack, tmp_path, "--expected-revision", SHA_B)
    assert result.returncode == 1
    assert report["result"] == "fail"
    assert check_id in failed_ids(report)
    assert check_id in result.stdout


def test_a_component_on_another_revision_fails(stack: FakeStack, tmp_path: Path) -> None:
    # A mixed stack: Swarm rolled ticketing back while the others run the new commit.
    stack.routes["ticketing"]["/health/version"] = lambda: json_reply({"service": "ticketing", "revision": SHA_A})
    result, report = run_smoke(stack, tmp_path, "--expected-revision", SHA_B)
    assert result.returncode == 1
    failed = [c for c in report["checks"] if c["result"] != "pass"]
    assert [(c["component"], c["kind"], c["revision"]) for c in failed] == [("ticketing", "version", SHA_A)]


def test_without_expected_revision_versions_are_recorded_not_compared(stack: FakeStack, tmp_path: Path) -> None:
    stack.routes["core"]["/health/version"] = lambda: json_reply({"service": "core", "revision": SHA_A})
    result, report = run_smoke(stack, tmp_path)
    assert result.returncode == 0, result.stdout
    assert report["expectedRevision"] is None
    assert {c["component"]: c["revision"] for c in report["checks"] if c["kind"] == "version"}["core"] == SHA_A


def test_token_keys_must_not_be_empty(stack: FakeStack, tmp_path: Path) -> None:
    stack.routes["core"]["/api/core/v1/auth/jwks"] = lambda: json_reply({"keys": []})
    result, report = run_smoke(stack, tmp_path)
    assert result.returncode == 1
    assert {c["component"] for c in report["checks"] if c["result"] != "pass"} == {"core"}


def test_protected_endpoint_must_deny_an_anonymous_caller(stack: FakeStack, tmp_path: Path) -> None:
    stack.routes["notifications"]["/api/notifications/v1/inbox"] = lambda: json_reply({"results": []})
    result, report = run_smoke(stack, tmp_path)
    assert result.returncode == 1
    assert {c["component"] for c in report["checks"] if c["result"] != "pass"} == {"notifications"}


def test_unreachable_component_fails(stack: FakeStack, tmp_path: Path) -> None:
    stack.servers["occupancy"].shutdown()
    stack.servers["occupancy"].server_close()
    result, report = run_smoke(stack, tmp_path)
    assert result.returncode == 1
    assert {c["component"] for c in report["checks"] if c["result"] != "pass"} == {"occupancy"}


def test_the_check_list_is_retried_until_a_starting_service_is_ready(stack: FakeStack, tmp_path: Path) -> None:
    calls = {"n": 0}

    def starting() -> Reply:
        calls["n"] += 1
        return json_reply({"status": "starting"}, 503) if calls["n"] < 3 else json_reply({"status": "ok"})

    stack.routes["core"]["/health/ready"] = starting
    out = tmp_path / "smoke.json"
    result = subprocess.run(
        [sys.executable, str(SMOKE), "--attempts", "4", "--interval", "0", "--out", str(out)],
        env={"PATH": os.environ["PATH"], **stack.env()},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout
    assert json.loads(out.read_text(encoding="utf-8"))["attempts"] == 3


def test_summary_lists_every_check(stack: FakeStack, tmp_path: Path) -> None:
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n", encoding="utf-8")
    result, _ = run_smoke(stack, tmp_path, "--summary", str(summary))
    assert result.returncode == 0
    text = summary.read_text(encoding="utf-8")
    assert text.startswith("earlier step\n"), "the summary is appended to"
    for check in smoke.CHECKS:
        assert check.id in text


# --- NFR-052: web behind TLS (plain HTTP answers 308 to https://) -----------------------------------------------


@pytest.fixture
def tls_cert(tmp_path: Path) -> Path:
    """Self-signed certificate and key for 127.0.0.1, in one PEM file."""
    pem = tmp_path / "web-tls.pem"
    key = tmp_path / "web-tls.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "2", "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(key), "-out", str(pem)],
        check=True, capture_output=True, timeout=60,
    )  # fmt: skip
    pem.write_text(pem.read_text(encoding="utf-8") + key.read_text(encoding="utf-8"), encoding="utf-8")
    return pem


def serve_web_over_tls(stack: FakeStack, cert: Path, *, scheme: str = "https") -> int:
    """Start a TLS web server with healthy routes; the plain web port then answers 308 to it. Returns its port."""
    stack.routes["web-tls"] = dict(healthy_routes("web", lambda: SHA_B))
    server = ThreadingHTTPServer(("127.0.0.1", 0), stack._handler("web-tls"))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    stack.servers["web-tls"] = server
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    for path in list(stack.routes["web"]):
        location = f"{scheme}://127.0.0.1:{port}{path}"
        stack.routes["web"][path] = lambda location=location: (308, "text/html", b"", {"Location": location})
    return port


@pytest.mark.req("NFR-052")
def test_web_redirected_to_https_passes_and_says_tls_was_not_verified(
    stack: FakeStack, tmp_path: Path, tls_cert: Path
) -> None:
    port = serve_web_over_tls(stack, tls_cert)
    result, report = run_smoke(stack, tmp_path, "--expected-revision", SHA_B)
    assert result.returncode == 0, result.stdout + result.stderr
    web = [c for c in report["checks"] if c["component"] == "web"]
    assert web and all(c["result"] == "pass" for c in web)
    assert all(f"https://127.0.0.1:{port}" in c["detail"] and "TLS not verified" in c["detail"] for c in web)


@pytest.mark.req("NFR-052")
def test_web_redirect_is_verified_against_the_given_ca(stack: FakeStack, tmp_path: Path, tls_cert: Path) -> None:
    serve_web_over_tls(stack, tls_cert)
    result, report = run_smoke(
        stack, tmp_path, "--expected-revision", SHA_B, extra_env={"SMOKE_CA_FILE": str(tls_cert)}
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert all("TLS verified" in c["detail"] for c in report["checks"] if c["component"] == "web")


@pytest.mark.req("NFR-052")
def test_web_certificate_not_signed_by_the_given_ca_fails(stack: FakeStack, tmp_path: Path, tls_cert: Path) -> None:
    serve_web_over_tls(stack, tls_cert)
    other = tmp_path / "other"
    other.mkdir()
    other_ca = other / "ca.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=other",
         "-keyout", str(other / "k.pem"), "-out", str(other_ca)],
        check=True, capture_output=True, timeout=60,
    )  # fmt: skip
    result, report = run_smoke(stack, tmp_path, extra_env={"SMOKE_CA_FILE": str(other_ca)})
    assert result.returncode == 1
    assert failed_ids(report) == {"SC-01", "SC-02", "SC-03"}


@pytest.mark.req("NFR-052")
def test_web_redirect_to_plain_http_is_not_followed(stack: FakeStack, tmp_path: Path, tls_cert: Path) -> None:
    serve_web_over_tls(stack, tls_cert, scheme="http")
    result, report = run_smoke(stack, tmp_path)
    assert result.returncode == 1
    assert failed_ids(report) == {"SC-01", "SC-02", "SC-03"}
    assert all(c["status"] == 308 for c in report["checks"] if c["component"] == "web")


@pytest.mark.req("NFR-052")
def test_web_redirect_to_another_host_is_not_followed(stack: FakeStack, tmp_path: Path) -> None:
    for path in list(stack.routes["web"]):
        stack.routes["web"][path] = lambda: (308, "text/html", b"", {"Location": "https://example.invalid/"})
    result, report = run_smoke(stack, tmp_path)
    assert result.returncode == 1
    assert failed_ids(report) == {"SC-01", "SC-02", "SC-03"}


@pytest.mark.req("NFR-052")
def test_web_redirect_to_an_unreachable_https_port_fails(stack: FakeStack, tmp_path: Path, tls_cert: Path) -> None:
    serve_web_over_tls(stack, tls_cert)
    tls_server = stack.servers.pop("web-tls")
    tls_server.shutdown()
    tls_server.server_close()
    result, report = run_smoke(stack, tmp_path)
    assert result.returncode == 1
    assert failed_ids(report) == {"SC-01", "SC-02", "SC-03"}


# --- SR-04 to SR-06: rollback.sh with a fake docker -------------------------------------------------------------

FAKE_DOCKER = r"""#!/usr/bin/env bash
# Test double for rollback.sh: state in $FAKE_DOCKER_DIR, every call logged.
d="$FAKE_DOCKER_DIR"
echo "docker $*" >> "$d/calls.log"
lookup() { awk -v k="$1" '$1 == k { print $2; found = 1 } END { exit !found }' "$2"; }
case "$1 $2" in
  "service inspect") lookup "${@: -1}" "$d/services.txt" ;;
  "image inspect") lookup "${@: -1}" "$d/images.txt" ;;
  "stack deploy")
    echo "TAG=$TAG REPO=$REPO PROD_PUBLIC_HOST=${PROD_PUBLIC_HOST:-} $*" >> "$d/deploy.log"
    [[ -f "$d/deploy_fails" ]] && exit 1
    printf '%s' "$TAG" > "$d/running_tag"
    sed -i -E "s/:[0-9a-f]{40}$/:$TAG/" "$d/services.txt"
    ;;
  pull*)
    id="$(lookup "$2" "$d/registry.txt")" || exit 1
    echo "$2 $id" >> "$d/images.txt"
    ;;
  *) echo "fake docker: unsupported: $*" >&2; exit 3 ;;
esac
"""


def stack_apps() -> dict[str, str]:
    apps = {}
    for service, spec in load(DEV_STACK)["services"].items():
        image = str(spec["image"])
        if image.startswith("ghcr.io/${REPO}/"):
            apps[service] = image.split("/")[2].split(":")[0]
    return apps


def image_id(image: str, tag: str) -> str:
    return "sha256:" + (image.replace("-", "") + tag[:8]).ljust(64, "0")[:64]


class Host:
    """A fake deployment host: docker state, a state directory and the fake components."""

    def __init__(self, tmp_path: Path, running: str) -> None:
        self.dir = tmp_path / "docker"
        self.dir.mkdir()
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        docker = bin_dir / "docker"
        docker.write_text(FAKE_DOCKER, encoding="utf-8")
        docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        self.state = tmp_path / "state"
        self.set_running(running)
        (self.dir / "images.txt").write_text(
            "".join(
                f"ghcr.io/{REPO}/{img}:{tag} {image_id(img, tag)}\n"
                for tag in (SHA_A, SHA_B, SHA_C)
                for img in sorted(set(stack_apps().values()))
            ),
            encoding="utf-8",
        )
        (self.dir / "registry.txt").write_text("", encoding="utf-8")
        self.stack = FakeStack(lambda: (self.dir / "running_tag").read_text(encoding="utf-8"))

    def set_running(self, tag: str, overrides: dict[str, str] | None = None) -> None:
        (self.dir / "running_tag").write_text(tag, encoding="utf-8")
        (self.dir / "services.txt").write_text(
            "".join(
                f"metro_{svc} ghcr.io/{REPO}/{img}:{(overrides or {}).get(svc, tag)}\n"
                for svc, img in stack_apps().items()
            ),
            encoding="utf-8",
        )

    def run(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        bash = shutil.which("bash")
        assert bash
        full_env = {
            "PATH": self.path,
            "HOME": str(self.state.parent),
            "FAKE_DOCKER_DIR": str(self.dir),
            "REPO": REPO,
            "DEPLOY_STATE_DIR": str(self.state),
            "ROLLBACK_POST_CHECK": "true",
            "SMOKE_ATTEMPTS": "1",
            "SMOKE_INTERVAL": "0",
            **self.stack.env(),
            **env,
        }
        return subprocess.run(
            [bash, str(ROLLBACK), *args],
            cwd=ROOT,
            env=full_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )

    def calls(self) -> str:
        log = self.dir / "calls.log"
        return log.read_text(encoding="utf-8") if log.exists() else ""

    def deploys(self) -> list[str]:
        log = self.dir / "deploy.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.fixture
def host(tmp_path: Path) -> Iterator[Host]:
    fake = Host(tmp_path, running=SHA_B)
    yield fake
    fake.stack.close()


def test_record_stores_the_running_commit_as_last_known_good(host: Host) -> None:
    result = host.run("record", TAG=SHA_B, RUN_URL="https://ci.example/runs/7")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (host.state / "last-known-good").read_text(encoding="utf-8").strip() == SHA_B
    record = host.state / "known-good" / SHA_B
    images = (record / "images.txt").read_text(encoding="utf-8").splitlines()
    assert sorted(images) == sorted(
        f"ghcr.io/{REPO}/{img}:{SHA_B} {image_id(img, SHA_B)}" for img in set(stack_apps().values())
    )
    assert (record / "stack" / "1-dev.yml").read_text(encoding="utf-8") == DEV_STACK.read_text(encoding="utf-8")
    assert "https://ci.example/runs/7" in (record / "record.txt").read_text(encoding="utf-8")
    history = (host.state / "history.log").read_text(encoding="utf-8")
    assert "recorded" in history and SHA_B in history
    assert host.deploys() == [], "record never deploys"


def test_record_refuses_a_stack_that_does_not_run_the_commit(host: Host) -> None:
    assert host.run("record", TAG=SHA_A).returncode == 1, "the stack runs B, so A cannot be recorded"
    assert not (host.state / "last-known-good").exists()
    host.set_running(SHA_A)
    assert host.run("record", TAG=SHA_A).returncode == 0
    host.set_running(SHA_C, overrides={"ticketing-service": SHA_B})
    result = host.run("record", TAG=SHA_C)
    assert result.returncode == 1
    assert "ticketing-service" in result.stdout + result.stderr
    assert (host.state / "last-known-good").read_text(encoding="utf-8").strip() == SHA_A
    assert not (host.state / "known-good" / SHA_C).exists()


def test_a_newer_passing_version_replaces_the_last_known_good(host: Host) -> None:
    host.set_running(SHA_A)
    assert host.run("record", TAG=SHA_A).returncode == 0
    host.set_running(SHA_B)
    assert host.run("record", TAG=SHA_B).returncode == 0
    assert (host.state / "last-known-good").read_text(encoding="utf-8").strip() == SHA_B
    history = (host.state / "history.log").read_text(encoding="utf-8")
    assert history.index(SHA_A) < history.index(SHA_B)
    shown = host.run("show")
    assert shown.returncode == 0 and SHA_B in shown.stdout and SHA_A in shown.stdout


def test_rollback_without_a_record_changes_nothing(host: Host, tmp_path: Path) -> None:
    result = host.run("rollback", str(tmp_path / "out"))
    assert result.returncode == 1
    assert "no last known good" in (result.stdout + result.stderr).lower()
    assert host.deploys() == []


def test_rollback_redeploys_the_last_known_good_and_rechecks_it(host: Host, tmp_path: Path) -> None:
    assert host.run("record", TAG=SHA_B).returncode == 0
    # A failed deployment of C: core at C, ticketing rolled back by Swarm to B.
    host.set_running(SHA_C, overrides={"ticketing-service": SHA_B})
    out = tmp_path / "out"
    result = host.run("rollback", str(out))
    assert result.returncode == 0, result.stdout + result.stderr
    deploys = host.deploys()
    assert len(deploys) == 1
    assert f"TAG={SHA_B} REPO={REPO}" in deploys[0]
    assert "--resolve-image never" in deploys[0]
    assert f"-c {host.state}/known-good/{SHA_B}/stack/1-dev.yml" in deploys[0]
    assert deploys[0].rstrip().endswith(" metro")
    assert "migrat" not in host.calls(), "a rollback never runs migrations"
    smoke_report = json.loads((out / "smoke.json").read_text(encoding="utf-8"))
    assert smoke_report["result"] == "pass" and smoke_report["expectedRevision"] == SHA_B
    record = (out / "rollback.txt").read_text(encoding="utf-8")
    assert f"to {SHA_B}" in record and "result pass" in record
    assert f"ghcr.io/{REPO}/core-backend:{SHA_C}" in record, "the version rolled back from is recorded"
    assert "rollback" in (host.state / "history.log").read_text(encoding="utf-8")


def test_rollback_pulls_a_pruned_image_and_checks_its_id(host: Host, tmp_path: Path) -> None:
    assert host.run("record", TAG=SHA_B).returncode == 0
    ref = f"ghcr.io/{REPO}/web:{SHA_B}"
    images = host.dir / "images.txt"
    images.write_text(
        "".join(line + "\n" for line in images.read_text(encoding="utf-8").splitlines() if not line.startswith(ref)),
        encoding="utf-8",
    )
    (host.dir / "registry.txt").write_text(f"{ref} {image_id('web', SHA_B)}\n", encoding="utf-8")
    result = host.run("rollback", str(tmp_path / "out"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"docker pull {ref}" in host.calls()


@pytest.mark.parametrize("registry", ["", "different"], ids=["missing", "different-id"])
def test_rollback_refuses_an_image_that_is_not_the_recorded_one(host: Host, tmp_path: Path, registry: str) -> None:
    assert host.run("record", TAG=SHA_B).returncode == 0
    ref = f"ghcr.io/{REPO}/ticketing-service:{SHA_B}"
    images = host.dir / "images.txt"
    images.write_text(
        "".join(line + "\n" for line in images.read_text(encoding="utf-8").splitlines() if not line.startswith(ref)),
        encoding="utf-8",
    )
    if registry:
        (host.dir / "registry.txt").write_text(f"{ref} sha256:{'f' * 64}\n", encoding="utf-8")
    result = host.run("rollback", str(tmp_path / "out"))
    assert result.returncode == 1
    assert ref in result.stdout + result.stderr
    assert host.deploys() == [], "nothing is deployed when an image does not match"


def test_rollback_refuses_when_a_stack_variable_is_unset(host: Host, tmp_path: Path) -> None:
    files = "deploy/stack/dev.yml deploy/stack/prod.override.yml"
    assert host.run("record", TAG=SHA_B, STACK_FILES=files).returncode == 0
    result = host.run("rollback", str(tmp_path / "out1"))
    assert result.returncode == 1
    assert "PROD_PUBLIC_HOST" in result.stdout + result.stderr
    assert host.deploys() == []
    result = host.run("rollback", str(tmp_path / "out2"), PROD_PUBLIC_HOST="metro.example")
    assert result.returncode == 0, result.stdout + result.stderr
    deploy = host.deploys()[0]
    assert "PROD_PUBLIC_HOST=metro.example" in deploy
    assert f"/known-good/{SHA_B}/stack/1-dev.yml -c " in deploy and "/stack/2-prod.override.yml" in deploy


def test_rollback_fails_when_the_deploy_or_a_recheck_fails(host: Host, tmp_path: Path) -> None:
    assert host.run("record", TAG=SHA_B).returncode == 0
    host.set_running(SHA_C)
    result = host.run("rollback", str(tmp_path / "post"), ROLLBACK_POST_CHECK="false")
    assert result.returncode == 1
    assert "result fail" in (tmp_path / "post" / "rollback.txt").read_text(encoding="utf-8")

    # The deploy succeeds, but one component keeps answering with C: the smoke check against B fails.
    host.set_running(SHA_C)
    host.stack.routes["occupancy"]["/health/version"] = lambda: json_reply({"service": "occupancy", "revision": SHA_C})
    result = host.run("rollback", str(tmp_path / "smoke"))
    assert result.returncode == 1
    assert "result fail" in (tmp_path / "smoke" / "rollback.txt").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "smoke" / "smoke.json").read_text(encoding="utf-8"))["result"] == "fail"

    # The deploy itself fails.
    (host.dir / "deploy_fails").write_text("", encoding="utf-8")
    result = host.run("rollback", str(tmp_path / "deploy"))
    assert result.returncode == 1
    assert "result fail" in (tmp_path / "deploy" / "rollback.txt").read_text(encoding="utf-8")
    assert "rollback-failed" in (host.state / "history.log").read_text(encoding="utf-8")


# --- SR-03, SR-04: the pipeline runs the smoke check and records only after it passed ---------------------------


def step_index(steps: list[dict[str, Any]], marker: str) -> int:
    return next(i for i, s in enumerate(steps) if marker in str(s.get("run", "")))


@pytest.mark.parametrize(("workflow", "job"), [(CI, "verify-dev"), (PROMOTE, "deploy-prod")], ids=["dev", "prod"])
def test_deployment_jobs_smoke_check_then_record_the_last_known_good(workflow: Path, job: str) -> None:
    steps = load(workflow)["jobs"][job]["steps"]
    smoke_step = step_index(steps, "smoke_check.py")
    record_step = step_index(steps, "rollback.sh record")
    assert step_index(steps, "promotion-check.sh smoke") < smoke_step < record_step
    smoke_run = str(steps[smoke_step]["run"])
    assert '--expected-revision "$TAG"' in smoke_run and "--out" in smoke_run and "--summary" in smoke_run
    assert "if" not in steps[record_step], "the record must only follow a passed smoke check"
    assert "if" not in steps[smoke_step]
    uploads = [
        s
        for s in steps
        if str(s.get("uses", "")).startswith("actions/upload-artifact@") and "smoke" in s["with"]["name"]
    ]
    assert len(uploads) == 1
    assert uploads[0].get("if") == "always()" and uploads[0]["with"]["retention-days"] == 90


def test_prod_records_the_stack_files_it_deploys() -> None:
    steps = load(PROMOTE)["jobs"]["deploy-prod"]["steps"]
    record = steps[step_index(steps, "rollback.sh record")]
    assert record["env"]["STACK_FILES"] == "deploy/stack/dev.yml deploy/stack/prod.override.yml"
    deploy_cmd = str(steps[step_index(steps, "recover_release.py deploy")]["run"])
    assert "--file deploy/stack/dev.yml --file deploy/stack/prod.override.yml" in deploy_cmd
