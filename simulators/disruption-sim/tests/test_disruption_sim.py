import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from metro_common.correlation import HEADER as CORRELATION_HEADER

from disruption_sim import cli
from disruption_sim.client import (
    AuthenticationError,
    AuthorizationError,
    DisruptionSimClient,
)
from disruption_sim.config import SimulatorSettings
from disruption_sim.scenarios import run_disruption_lifecycle_scenario


class _FakeCoreBackendTransport:
    """In-memory ASGI/HTTP simulator stub recording every request sent by DisruptionSimClient."""

    def __init__(self, *, auth_status: int = 200, staff_status: int | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._auth_status = auth_status
        self._staff_status = staff_status
        self._disruption_id = "11111111-1111-1111-1111-111111111111"
        self._line_id = "22222222-2222-2222-2222-222222222222"
        self._stop_id = "33333333-3333-3333-3333-333333333333"
        self._disruption: dict[str, Any] | None = None
        self._history: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        self.calls.append(
            {
                "method": request.method,
                "path": request.url.path,
                "headers": dict(request.headers),
                "body": body,
            }
        )
        path = request.url.path

        if path == "/api/core/v1/auth/login":
            if self._auth_status != 200:
                return httpx.Response(self._auth_status, json={"error": {"message": "Invalid credentials"}})
            return httpx.Response(200, json={"accessToken": "test-jwt-token", "tokenType": "Bearer"})

        if path == "/api/core/v1/lines":
            return httpx.Response(200, json={"results": [{"id": self._line_id, "code": "L1", "name": "Blue"}]})

        if path == "/api/core/v1/stops":
            return httpx.Response(200, json={"results": [{"id": self._stop_id, "code": "S1", "name": "Central"}]})

        if path.startswith("/api/core/v1/staff/"):
            if self._staff_status is not None:
                return httpx.Response(self._staff_status, json={"error": {"message": "Forbidden"}})
            if request.headers.get("authorization") != "Bearer test-jwt-token":
                return httpx.Response(401, json={"error": {"message": "Unauthorized"}})

        if path == "/api/core/v1/staff/disruptions" and request.method == "POST":
            assert body is not None
            self._disruption = {
                "id": self._disruption_id,
                "type": body["type"],
                "status": "ACTIVE",
                "title": body["title"],
                "description": body.get("description", ""),
                "delayMinutes": body.get("delayMinutes"),
                "effectiveFrom": body.get("effectiveFrom"),
                "effectiveTo": body.get("effectiveTo"),
                "source": body["source"],
                "version": 1,
                "scope": body.get("scope", {}),
            }
            self._history.append({"action": "REGISTERED", "source": body["source"]})
            return httpx.Response(201, json=self._disruption)

        if path == f"/api/core/v1/disruptions/{self._disruption_id}" and request.method == "GET":
            assert self._disruption is not None
            return httpx.Response(200, json=self._disruption)

        if path == "/api/core/v1/disruptions" and request.method == "GET":
            active = (
                [self._disruption]
                if self._disruption is not None and self._disruption["status"] != "CLOSED"
                else []
            )
            return httpx.Response(200, json={"results": active})

        if path == f"/api/core/v1/staff/disruptions/{self._disruption_id}" and request.method == "PATCH":
            assert self._disruption is not None and body is not None
            self._disruption["title"] = body.get("title", self._disruption["title"])
            self._disruption["delayMinutes"] = body.get("delayMinutes", self._disruption["delayMinutes"])
            self._disruption["version"] += 1
            self._history.append({"action": "UPDATED", "source": body["source"]})
            return httpx.Response(200, json=self._disruption)

        if path == f"/api/core/v1/staff/disruptions/{self._disruption_id}/extend" and request.method == "POST":
            assert self._disruption is not None and body is not None
            self._disruption["effectiveTo"] = body["effectiveTo"]
            self._disruption["version"] += 1
            self._history.append({"action": "UPDATED", "source": body["source"]})
            return httpx.Response(200, json=self._disruption)

        if path == f"/api/core/v1/staff/disruptions/{self._disruption_id}/close" and request.method == "POST":
            assert self._disruption is not None and body is not None
            self._disruption["status"] = "CLOSED"
            self._disruption["version"] += 1
            self._history.append({"action": "CLOSED", "source": body["source"]})
            return httpx.Response(200, json=self._disruption)

        if path == f"/api/core/v1/staff/disruptions/{self._disruption_id}/history" and request.method == "GET":
            return httpx.Response(200, json={"results": self._history})

        return httpx.Response(404, json={"error": {"message": f"Unexpected route {request.method} {path}"}})


@pytest.mark.unit
@pytest.mark.req("FR-096")
@pytest.mark.req("NFR-070")
def test_lifecycle_scenario_drives_staff_api_and_checks_passenger_visibility() -> None:
    fake = _FakeCoreBackendTransport()
    transport = httpx.MockTransport(fake.handler)
    fixed_now = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)

    with DisruptionSimClient("http://core.test", transport=transport, correlation_id="dsim-e2e-1") as client:
        report = run_disruption_lifecycle_scenario(
            client,
            email="sim-staff@example.com",
            password="test-only-credential",
            now=fixed_now,
        )

    assert report.source == "SIMULATOR"
    assert report.initial_status == "ACTIVE"
    assert report.updated_delay_minutes == 20
    assert report.final_status == "CLOSED"
    assert report.passenger_visible_while_active is True
    assert report.passenger_hidden_after_close is True
    assert report.history_actions == ["REGISTERED", "UPDATED", "UPDATED", "CLOSED"]
    assert report.history_sources == ["SIMULATOR", "SIMULATOR", "SIMULATOR", "SIMULATOR"]
    assert report.extended_to == (fixed_now + timedelta(minutes=60)).isoformat().replace("+00:00", "Z")

    staff_calls = [call for call in fake.calls if call["path"].startswith("/api/core/v1/staff/")]
    assert len(staff_calls) == 5
    for call in staff_calls:
        assert call["headers"]["authorization"] == "Bearer test-jwt-token"
        assert call["headers"][CORRELATION_HEADER.lower()] == "dsim-e2e-1"

    write_calls = [call for call in staff_calls if call["method"] in {"POST", "PATCH"}]
    assert all(call["body"]["source"] == "SIMULATOR" for call in write_calls)


@pytest.mark.unit
@pytest.mark.req("FR-096")
@pytest.mark.req("NFR-050")
def test_simulator_raises_on_unauthenticated_and_non_staff_responses() -> None:
    unauth_client = DisruptionSimClient(
        "http://core.test",
        transport=httpx.MockTransport(_FakeCoreBackendTransport(auth_status=401).handler),
    )
    with pytest.raises(AuthenticationError):
        unauth_client.login(email="bad@example.com", password="wrong")
    unauth_client.close()

    non_staff_client = DisruptionSimClient(
        "http://core.test",
        transport=httpx.MockTransport(_FakeCoreBackendTransport(staff_status=403).handler),
    )
    non_staff_client.login(email="passenger@example.com", password="test-only-credential")
    with pytest.raises(AuthorizationError):
        non_staff_client.create_disruption(disruption_type="DELAY", title="Blocked call", delay_minutes=5)
    non_staff_client.close()


@pytest.mark.unit
@pytest.mark.req("FR-096")
def test_cli_run_scenario_and_settings_password_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    secret_file = tmp_path / "staff_password"
    secret_file.write_text("file-backed-credential\n", encoding="utf-8")
    settings = SimulatorSettings(disruption_sim_staff_password_file=str(secret_file))
    assert settings.resolve_staff_password() == "file-backed-credential"

    fake = _FakeCoreBackendTransport()
    client = DisruptionSimClient(
        "http://core.test",
        transport=httpx.MockTransport(fake.handler),
        correlation_id="cli-corr-1",
    )
    exit_code = cli.main(
        [
            "--base-url",
            "http://core.test",
            "--email",
            "sim@example.com",
            "--password",
            "cli-credential",
            "run-scenario",
        ],
        client=client,
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    parsed = json.loads(captured.out)
    assert parsed["correlation_id"] == "cli-corr-1"
    assert parsed["history_sources"] == ["SIMULATOR", "SIMULATOR", "SIMULATOR", "SIMULATOR"]
