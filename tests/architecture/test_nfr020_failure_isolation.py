"""NFR-020 static guards: nothing outside notification-service needs it to be up (MET-96).

The deployed outage check is tests/system/run_component_isolation.py; these guards keep the property from
regressing between deployed runs. Design: .ai/sdd/specs/component-isolation/design.md.
"""

import ast
import re
from typing import Any  # Any: parsed Compose/Swarm configuration mappings

import pytest
import yaml
from test_nfr032_entity_ownership import ROOT, _python_files

pytestmark = pytest.mark.req("NFR-020")

# Runtime code that must keep working while notification-service is down.
INDEPENDENT = {
    "core-backend": ROOT / "apps/core-backend",
    "ticketing-service": ROOT / "apps/ticketing-service",
    "occupancy-service": ROOT / "apps/occupancy-service",
    "payment-sim": ROOT / "simulators/payment-sim",
    "validator-sim": ROOT / "simulators/validator-sim",
    "disruption-sim": ROOT / "simulators/disruption-sim",
    "metro_common": ROOT / "packages/metro_common/metro_common",
}
STACKS = ("deploy/stack/dev.yml", "tests/system/distributed-architecture.compose.yml")
# A host name or HTTP route of notification-service. AMQP queue names such as
# "notification-service.events" are broker topology, not a call to the service, and do not match.
NOTIFICATION_ENDPOINT = re.compile(r"notification-(?:api|service|consumer)(?![.\w-])|/api/notifications\b")
# Services allowed to know where notification-service is: itself and the passenger ingress.
NOTIFICATION_SERVICES = {"notification-api", "notification-consumer", "notification-service", "notification-db"}
INGRESS = {"web"}


def endpoint_references(source: str) -> list[str]:
    """String literals in Python source that address notification-service (comments do not count)."""
    return [
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and NOTIFICATION_ENDPOINT.search(node.value)
    ]


def stack_violations(stack: dict[str, Any]) -> list[str]:
    """Services outside notification-service and the ingress that depend on, or point at, notification-service."""
    problems = []
    for name, service in (stack.get("services") or {}).items():
        if name in NOTIFICATION_SERVICES | INGRESS:
            continue
        depends = service.get("depends_on") or []
        for target in depends if isinstance(depends, list) else list(depends):
            if target in NOTIFICATION_SERVICES:
                problems.append(f"{name} depends_on {target}")
        environment = service.get("environment") or {}
        items = environment.items() if isinstance(environment, dict) else (e.partition("=")[::2] for e in environment)
        for key, value in items:
            if NOTIFICATION_ENDPOINT.search(str(value)):
                problems.append(f"{name} environment {key} points at notification-service")
    return problems


def ingress_violations(nginx_conf: str) -> list[str]:
    """The notification location must resolve at request time and map upstream failure to the error shape."""
    match = re.search(r"location /api/notifications/ \{(?P<body>.*?)\n\s*\}", nginx_conf, re.S)
    if not match:
        return ["no /api/notifications/ location"]
    body = match["body"]
    problems = []
    if not re.search(r"^\s*resolver\s", body, re.M):
        problems.append("no runtime resolver")
    if not re.search(r"set \$upstream http://notification-api:\d+;", body) or "proxy_pass $upstream;" not in body:
        problems.append("static upstream: nginx would refuse to start while notification-api does not resolve")
    if "error_page 502 503 504 @api_unavailable;" not in body:
        problems.append("upstream failure is not mapped to DEPENDENCY_UNAVAILABLE")
    if re.search(r"^\s*upstream\s+\S*notification", nginx_conf, re.M):
        problems.append("static upstream block for notification-api")
    return problems


def test_independent_runtime_code_never_addresses_notification_service() -> None:
    problems = []
    for owner, root in INDEPENDENT.items():
        for path in _python_files(root):
            if {"tests", "migrations", "secrets"}.intersection(path.relative_to(root).parts):
                continue
            for literal in endpoint_references(path.read_text(encoding="utf-8")):
                problems.append(f"{owner}: {path.relative_to(ROOT)} addresses notification-service: {literal!r}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("stack", STACKS)
def test_stacks_start_and_run_without_notification_service(stack: str) -> None:
    assert not stack_violations(yaml.safe_load((ROOT / stack).read_text(encoding="utf-8"))), stack


def test_web_ingress_isolates_the_notification_location() -> None:
    assert not ingress_violations((ROOT / "apps/web/nginx.conf").read_text(encoding="utf-8"))


# Negative controls: each guard fires on a seeded violation.
@pytest.mark.parametrize(
    "source",
    [
        "URL = 'http://notification-api:8000/api/notifications/v1/inbox'",  # gitleaks:allow
        "client.get(f'http://{host}/api/notifications/v1/preferences')",
        "HOST = 'notification-service'",
    ],
)
def test_negative_control_runtime_reference(source: str) -> None:
    assert endpoint_references(source)


def test_queue_names_and_comments_are_not_endpoint_references() -> None:
    source = "# calls notification-api? never\nQUEUE = 'notification-service.events'\nDLQ = 'notification-service.events.dlq'"
    assert endpoint_references(source) == []


@pytest.mark.parametrize(
    "service",
    [
        {"depends_on": ["notification-api"]},
        {"depends_on": {"notification-consumer": {"condition": "service_started"}}},
        {"environment": {"NOTIFY_URL": "http://notification-api:8000"}},
        {"environment": ["NOTIFY_URL=http://notification-service:8000/api/notifications/v1"]},
    ],
)
def test_negative_control_stack(service: dict[str, Any]) -> None:
    assert stack_violations({"services": {"ticketing-api": service}})
    assert not stack_violations({"services": {"web": service}})


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        (
            "set $upstream http://notification-api:8000;\n        proxy_pass $upstream;",
            "proxy_pass http://notification-api:8000;",
        ),
        (
            "resolver ${NGINX_LOCAL_RESOLVERS} valid=10s ipv6=off;\n        set $upstream http://notification-api",
            "set $upstream http://notification-api",
        ),
        ("error_page 502 503 504 @api_unavailable;\n    }\n    # nginx's own", "}\n    # nginx's own"),
    ],
)
def test_negative_control_ingress(original: str, replacement: str) -> None:
    conf = (ROOT / "apps/web/nginx.conf").read_text(encoding="utf-8")
    location = conf[conf.index("location /api/notifications/") :]
    assert original in location, "negative control no longer matches nginx.conf"
    assert ingress_violations(conf.replace(original, replacement, 1))


def test_negative_control_static_upstream_block() -> None:
    assert ingress_violations("upstream notification { server notification-api:8000; }\n")
