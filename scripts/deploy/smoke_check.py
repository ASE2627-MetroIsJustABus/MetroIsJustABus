#!/usr/bin/env python3
"""NFR-073 (MET-128): smoke check of a deployment through its published ports.

Read-only: every check is one GET, so it is safe in production (decision D-1). The check list is documented in
.ai/sdd/specs/deployment-smoke-rollback/design.md and docs/deploy/smoke-checks-and-rollback.md.

    python3 scripts/deploy/smoke_check.py --expected-revision "$TAG" --out smoke.json --summary "$GITHUB_STEP_SUMMARY"

Settings: SMOKE_HOST (127.0.0.1), SMOKE_PORTS ("web=8080 core=8001 ticketing=8000 notifications=8002
occupancy=8003", the published ports of deploy/stack/dev.yml). The whole list is retried until every check passes or
--attempts runs out (--interval seconds apart). Exit 0 all passed, 1 a check failed, 2 usage error.
NFR-052: with TLS on, the web's plain HTTP port answers 308 to https:// on the same host. One such redirect is
followed; the HTTPS answer is judged and the detail names it. SMOKE_CA_FILE (PEM) verifies the certificate; without it
the chain is not verified and the detail says so (the dev certificate is self-signed, as in check-tls.sh). A redirect to
plain HTTP or to another host is not followed and fails the check.
Standard library only, Python 3.8 or newer (the runner hosts use their system python3).
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any  # Any: parsed JSON bodies

DEFAULT_PORTS = {"web": 8080, "core": 8001, "ticketing": 8000, "notifications": 8002, "occupancy": 8003}
NIL_UUID = "00000000-0000-0000-0000-000000000000"


@dataclass(frozen=True)
class Response:
    status: int | None  # None: no HTTP answer (connection refused, timeout)
    content_type: str
    body: bytes
    error: str = ""
    location: str = ""  # Location header of a redirect
    via: str = ""  # set when a redirect to https:// was followed

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


# A check's verdict: (passed, detail).
Verdict = tuple[bool, str]


def status_is(expected: int) -> Callable[[Response], Verdict]:
    def judge(r: Response) -> Verdict:
        return r.status == expected, f"status {r.status}, expected {expected}"

    return judge


def json_object(*keys: str) -> Callable[[Response], Verdict]:
    """200 with a JSON body; with keys, the body is an object that has them."""

    def judge(r: Response) -> Verdict:
        if r.status != 200:
            return False, f"status {r.status}, expected 200"
        try:
            body = r.json()
        except ValueError:
            return False, "body is not JSON"
        missing = [k for k in keys if not isinstance(body, dict) or k not in body]
        return (not missing, f"missing {', '.join(missing)}" if missing else "JSON")

    return judge


def html(r: Response) -> Verdict:
    if r.status != 200:
        return False, f"status {r.status}, expected 200"
    return r.content_type.startswith("text/html"), f"content type {r.content_type or 'none'}"


def has_keys(r: Response) -> Verdict:
    ok, detail = json_object("keys")(r)
    if not ok:
        return ok, detail
    keys = r.json()["keys"]
    return bool(isinstance(keys, list) and keys), f"{len(keys) if isinstance(keys, list) else 0} key(s)"


def denies_anonymous(r: Response) -> Verdict:
    if r.status != 401:
        return False, f"status {r.status}, expected 401 for an anonymous caller"
    try:
        code = r.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return False, "401 without the error shape"
    return True, f"401 {code}"


@dataclass(frozen=True)
class Check:
    id: str
    component: str  # key of SMOKE_PORTS
    kind: str  # ready | version | function
    path: str  # <nil> and <today> are filled in when the check runs
    judge: Callable[[Response], Verdict]
    purpose: str
    method: str = "GET"


def version_check(check_id: str, component: str, path: str) -> Check:
    # The revision comparison is done in run_check: it needs the expected revision.
    return Check(check_id, component, "version", path, json_object("revision"), f"{component} runs the expected build")


CHECKS: tuple[Check, ...] = (
    Check("SC-01", "web", "function", "/", html, "the web application is served"),
    Check("SC-02", "web", "function", "/api/core/v1/lines", json_object(), "web ingress routes API calls to core"),
    version_check("SC-03", "web", "/version.json"),
    Check("SC-04", "core", "ready", "/health/ready", status_is(200), "core database reachable"),
    version_check("SC-05", "core", "/health/version"),
    Check("SC-06", "core", "function", "/api/core/v1/lines", json_object(), "network consultation: lines"),
    Check("SC-07", "core", "function", "/api/core/v1/stops", json_object(), "network consultation: stops"),
    Check("SC-08", "core", "function", "/api/core/v1/auth/jwks", has_keys, "token verification keys published"),
    Check("SC-09", "ticketing", "ready", "/health/ready", status_is(200), "ticketing database reachable"),
    version_check("SC-10", "ticketing", "/health/version"),
    Check("SC-11", "ticketing", "function", "/api/ticketing/v1/ticket-types", json_object(), "ticket catalogue read"),
    Check("SC-12", "notifications", "ready", "/health/ready", status_is(200), "notification database reachable"),
    version_check("SC-13", "notifications", "/health/version"),
    Check(
        "SC-14",
        "notifications",
        "function",
        "/api/notifications/v1/inbox",
        denies_anonymous,
        "API and authentication answer",
    ),
    Check("SC-15", "occupancy", "ready", "/health/ready", status_is(200), "occupancy database reachable"),
    version_check("SC-16", "occupancy", "/health/version"),
    Check(
        "SC-17",
        "occupancy",
        "function",
        "/api/occupancy/v1/trips/<nil>/expected-crowding?serviceDate=<today>",
        json_object("expectedCrowding"),
        "public expected crowding (database read)",
    ),
)


def parse_ports(raw: str) -> dict[str, int]:
    ports = dict(DEFAULT_PORTS)
    for item in raw.split():
        name, _, port = item.partition("=")
        if name not in DEFAULT_PORTS or not port.isdigit():
            raise ValueError(f"SMOKE_PORTS entry not understood: {item!r}")
        ports[name] = int(port)
    return ports


REDIRECTS = (301, 302, 307, 308)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are followed by fetch() itself, only to https:// on the same host (Python 3.8+ alike)."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def tls_context() -> tuple[ssl.SSLContext, str]:
    ca_file = os.environ.get("SMOKE_CA_FILE", "")
    if ca_file:
        return ssl.create_default_context(cafile=ca_file), "TLS verified"
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # dev certificate is self-signed; pin it with SMOKE_CA_FILE
    return context, "TLS not verified"


def _get(url: str, timeout: float, context: ssl.SSLContext | None) -> Response:
    request = urllib.request.Request(url, method="GET", headers={"Accept": "application/json, text/html"})
    handlers: list[urllib.request.BaseHandler] = [_NoRedirect()]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as r:
            return Response(r.status, r.headers.get("Content-Type", ""), r.read(65536))
    except urllib.error.HTTPError as e:
        try:
            body = e.read(65536)
        except (OSError, http.client.HTTPException):
            body = b""
        location = e.headers.get("Location", "") if e.headers else ""
        content_type = e.headers.get("Content-Type", "") if e.headers else ""
        return Response(e.code, content_type, body, location=location)
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        # OSError covers ssl.SSLError and certificate errors; HTTPException a cut-off or malformed answer.
        reason = getattr(e, "reason", e)
        return Response(None, "", b"", f"{type(e).__name__}: {reason}")


def fetch(url: str, timeout: float) -> Response:
    response = _get(url, timeout, None)
    if response.status not in REDIRECTS:
        return response
    target = urllib.parse.urljoin(url, response.location)
    parsed = urllib.parse.urlsplit(target)
    if parsed.scheme != "https" or parsed.hostname != urllib.parse.urlsplit(url).hostname:
        return Response(
            response.status, response.content_type, response.body, f"redirect to {target or 'nothing'} not followed"
        )
    context, trust = tls_context()
    followed = _get(target, timeout, context)
    via = f"via {response.status} to {target} ({trust})"
    return Response(followed.status, followed.content_type, followed.body, f"{followed.error} {via}".strip(), via=via)


def run_check(check: Check, base: str, expected: str | None, timeout: float) -> dict[str, Any]:
    path = check.path.replace("<nil>", NIL_UUID).replace("<today>", datetime.now(timezone.utc).date().isoformat())
    url = base + path
    response = fetch(url, timeout)
    if response.status is None:
        passed, detail = False, response.error
    else:
        passed, detail = check.judge(response)
    revision = None
    if check.kind == "version" and passed:
        revision = str(response.json().get("revision"))
        if expected is not None and revision != expected:
            passed, detail = False, f"revision {revision}, expected {expected}"
        else:
            detail = f"revision {revision}"
    note = response.via or (response.error if response.status is not None else "")
    if note and note not in detail:
        detail = f"{detail}; {note}"
    return {
        "id": check.id,
        "component": check.component,
        "kind": check.kind,
        "purpose": check.purpose,
        "method": check.method,
        "url": url,
        "status": response.status,
        "revision": revision,
        "result": "pass" if passed else "fail",
        "detail": detail,
    }


def run_all(host: str, ports: dict[str, int], expected: str | None, timeout: float) -> list[dict[str, Any]]:
    return [run_check(c, f"http://{host}:{ports[c.component]}", expected, timeout) for c in CHECKS]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def markdown(report: dict[str, Any]) -> str:
    lines = [
        f"### Deployment smoke check (NFR-073): {report['result'].upper()}",
        "",
        f"Expected revision: `{report['expectedRevision'] or 'not given'}`; attempts: {report['attempts']}",
        "",
        "| Check | Component | Request | Status | Result | Detail |",
        "|---|---|---|---|---|---|",
    ]
    for c in report["checks"]:
        lines.append(
            f"| {c['id']} | {c['component']} | `GET {c['url']}` | {c['status']} | {c['result']} | {c['detail']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--expected-revision", help="git SHA every published component must report")
    parser.add_argument("--attempts", type=int, default=int(os.environ.get("SMOKE_ATTEMPTS", "6")))
    parser.add_argument("--interval", type=float, default=float(os.environ.get("SMOKE_INTERVAL", "5")))
    parser.add_argument("--timeout", type=float, default=5.0, help="seconds per request")
    parser.add_argument("--out", type=Path, help="write the JSON report here")
    parser.add_argument("--summary", type=Path, help="append a Markdown table here (GitHub step summary)")
    args = parser.parse_args(argv)
    try:
        ports = parse_ports(os.environ.get("SMOKE_PORTS", ""))
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if args.attempts < 1:
        print("ERROR: --attempts must be at least 1", file=sys.stderr)
        return 2
    host = os.environ.get("SMOKE_HOST", "127.0.0.1")

    started = now()
    for attempt in range(1, args.attempts + 1):
        checks = run_all(host, ports, args.expected_revision, args.timeout)
        if all(c["result"] == "pass" for c in checks):
            break
        if attempt < args.attempts:
            time.sleep(args.interval)
    report = {
        "requirement": "NFR-073",
        "result": "pass" if all(c["result"] == "pass" for c in checks) else "fail",
        "expectedRevision": args.expected_revision,
        "host": host,
        "attempts": attempt,
        "startedAt": started,
        "finishedAt": now(),
        "checks": checks,
    }

    print(f"== Deployment smoke check (expected revision: {args.expected_revision or 'not given'})")
    for c in checks:
        print(
            f"{'ok    ' if c['result'] == 'pass' else 'FAILED'} {c['id']} {c['component']:<13} GET {c['url']}: {c['detail']}"
        )
    failed = [c["id"] for c in checks if c["result"] != "pass"]
    print(f"Smoke check {'passed' if not failed else 'FAILED: ' + ', '.join(failed)} after {attempt} attempt(s).")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as f:
            f.write(markdown(report))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
