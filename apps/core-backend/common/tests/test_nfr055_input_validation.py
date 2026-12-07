"""NFR-055: server-side validation of malformed and unauthorised input on core-backend write endpoints.

Every rejection must use the single error shape (conventions.md, API) and expose no internals (NFR-063).
"""

import uuid
from typing import Any

import pytest
from django.test import Client
from rest_framework.test import APIClient

from accounts.models import RoleAssignment, User
from accounts.services import create_user_credentials
from disruptions.models import Disruption
from network.models import Line, Stop

REGISTER_URL = "/api/core/v1/auth/register"
LOGIN_URL = "/api/core/v1/auth/login"
STAFF_LINES_URL = "/api/core/v1/staff/lines"
STAFF_STOPS_URL = "/api/core/v1/staff/stops"
STAFF_DISRUPTIONS_URL = "/api/core/v1/staff/disruptions"

SQL_PAYLOAD = "Robert'); DROP TABLE users;--"
SCRIPT_PAYLOAD = '<script>alert("x")</script>'
INTERNAL_MARKERS = ("Traceback", 'File "', "django.", "psycopg", "sqlite", "IntegrityError", "SELECT ")

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-055")]


def assert_error(response: Any, status: int, code: str) -> None:
    """Standard error shape, the expected code, and no stack trace or internals in the body."""
    assert response.status_code == status, response.content
    assert response["Content-Type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "correlationId"}
    assert body["error"]["code"] == code
    text = response.content.decode("utf-8")
    for marker in INTERNAL_MARKERS:
        assert marker not in text


def _client_for(role: str) -> APIClient:
    email = f"{role}-{uuid.uuid4().hex[:8]}@example.com"
    password = "nfr055-password-1234"
    create_user_credentials(email=email, raw_password=password, full_name=f"NFR-055 {role}", role=role)
    login = APIClient().post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert login.status_code == 200
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.json()['accessToken']}")
    return client


def _register_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "email": f"p-{uuid.uuid4().hex[:8]}@example.com",
        "password": "a-long-enough-password",
        "fullName": "Ana Passenger",
    }
    payload.update(overrides)
    return payload


# --- registration and login (public endpoints) ---


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing-all-fields"),
        pytest.param(_register_payload(email=None), id="email-null"),
        pytest.param(_register_payload(email=12345), id="email-wrong-type"),
        pytest.param(_register_payload(fullName=["a", "b"]), id="fullname-list"),
        pytest.param(_register_payload(password={"x": 1}), id="password-object"),
        pytest.param(_register_payload(fullName="x" * 201), id="fullname-over-long"),
        pytest.param(_register_payload(password="p" * 129), id="password-over-long"),
        pytest.param(_register_payload(email="a" * 250 + "@example.com"), id="email-over-long"),
        pytest.param(_register_payload(email=f"{SQL_PAYLOAD}@example.com"), id="email-sql-payload"),
    ],
)
def test_register_rejects_malformed_input(payload: dict[str, Any]) -> None:
    before = User.objects.count()
    assert_error(APIClient().post(REGISTER_URL, payload, format="json"), 400, "VALIDATION_ERROR")
    assert User.objects.count() == before


def test_register_rejects_unparseable_json() -> None:
    response = Client().post(REGISTER_URL, data='{"email": "broken', content_type="application/json")
    assert_error(response, 400, "MALFORMED_REQUEST")


@pytest.mark.parametrize("name", [SQL_PAYLOAD, SCRIPT_PAYLOAD], ids=["sql", "script"])
def test_register_stores_sql_and_script_text_as_inert_data(name: str) -> None:
    response = APIClient().post(REGISTER_URL, _register_payload(fullName=name), format="json")

    assert response.status_code == 201
    assert response["Content-Type"].startswith("application/json")
    assert response.json()["fullName"] == name
    assert User.objects.filter(id=response.json()["id"]).exists()


def test_register_never_applies_role_or_status_from_the_client() -> None:
    payload = _register_payload(role="staff", status="DISABLED", id=str(uuid.uuid4()))

    response = APIClient().post(REGISTER_URL, payload, format="json")

    assert response.status_code == 201
    body = response.json()
    assert (body["role"], body["status"]) == ("passenger", "ACTIVE")
    assert body["id"] != payload["id"]
    assert not RoleAssignment.objects.filter(user_id=body["id"], role=RoleAssignment.Role.STAFF).exists()


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing-all-fields"),
        pytest.param({"email": ["x@example.com"], "password": "x"}, id="email-list"),
        pytest.param({"email": "' OR '1'='1", "password": "' OR '1'='1"}, id="sql-in-email"),
    ],
)
def test_login_rejects_malformed_input(payload: dict[str, Any]) -> None:
    assert_error(APIClient().post(LOGIN_URL, payload, format="json"), 400, "VALIDATION_ERROR")


def test_login_sql_payload_in_password_is_just_a_wrong_password() -> None:
    create_user_credentials(
        email="victim@example.com", raw_password="correct-password-1", full_name="Victim", role="passenger"
    )
    response = APIClient().post(LOGIN_URL, {"email": "victim@example.com", "password": "' OR '1'='1"}, format="json")
    assert_error(response, 401, "INVALID_CREDENTIALS")


# --- staff write endpoints: authentication and role ---

STAFF_WRITES = [
    (STAFF_LINES_URL, {"code": "L-NFR", "name": "NFR line"}),
    (STAFF_STOPS_URL, {"code": "S-NFR", "name": "NFR stop"}),
    (STAFF_DISRUPTIONS_URL, {"type": "DELAY", "title": "NFR delay", "delayMinutes": 5}),
]


@pytest.mark.parametrize(("url", "payload"), STAFF_WRITES, ids=["lines", "stops", "disruptions"])
def test_staff_writes_require_a_token(url: str, payload: dict[str, Any]) -> None:
    assert_error(APIClient().post(url, payload, format="json"), 401, "NOT_AUTHENTICATED")


@pytest.mark.parametrize(("url", "payload"), STAFF_WRITES, ids=["lines", "stops", "disruptions"])
def test_staff_writes_reject_a_forged_token(url: str, payload: dict[str, Any]) -> None:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer eyJhbGciOiJub25lIn0.eyJyb2xlIjoic3RhZmYifQ.")  # gitleaks:allow
    assert_error(client.post(url, payload, format="json"), 401, "NOT_AUTHENTICATED")


@pytest.mark.parametrize(("url", "payload"), STAFF_WRITES, ids=["lines", "stops", "disruptions"])
def test_staff_writes_reject_the_passenger_role(url: str, payload: dict[str, Any]) -> None:
    passenger = _client_for(RoleAssignment.Role.PASSENGER)
    assert_error(passenger.post(url, payload, format="json"), 403, "PERMISSION_DENIED")
    assert not Line.objects.filter(code="L-NFR").exists()
    assert not Stop.objects.filter(code="S-NFR").exists()
    assert not Disruption.objects.filter(title="NFR delay").exists()


# --- staff write endpoints: malformed bodies ---


@pytest.mark.parametrize("url", [STAFF_LINES_URL, STAFF_STOPS_URL], ids=["lines", "stops"])
@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing-fields"),
        pytest.param({"code": ["L1"], "name": "x"}, id="code-list"),
        pytest.param({"code": "L1", "name": {"en": "x"}}, id="name-object"),
        pytest.param({"code": "C" * 51, "name": "x"}, id="code-over-long"),
        pytest.param({"code": "L1", "name": "n" * 201}, id="name-over-long"),
        pytest.param({"code": "   ", "name": "x"}, id="code-blank"),
    ],
)
def test_staff_line_and_stop_create_reject_malformed_bodies(url: str, payload: dict[str, Any]) -> None:
    staff = _client_for(RoleAssignment.Role.STAFF)
    assert_error(staff.post(url, payload, format="json"), 400, "VALIDATION_ERROR")


def test_staff_line_create_stores_script_text_as_data_and_ignores_extra_fields() -> None:
    staff = _client_for(RoleAssignment.Role.STAFF)
    forced_id = str(uuid.uuid4())

    response = staff.post(
        STAFF_LINES_URL,
        {"code": "L-XSS", "name": SCRIPT_PAYLOAD, "id": forced_id, "isActive": False, "status": "INACTIVE"},
        format="json",
    )

    assert response.status_code == 201
    assert response["Content-Type"].startswith("application/json")
    line = Line.objects.get(code="L-XSS")
    assert line.name == SCRIPT_PAYLOAD
    assert str(line.id) != forced_id
    assert not Line.objects.filter(id=forced_id).exists()
    assert response.json()["id"] == str(line.id)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing-fields"),
        pytest.param({"type": "EARTHQUAKE", "title": "x"}, id="type-not-a-choice"),
        pytest.param({"type": "DELAY", "title": "x", "delayMinutes": "five"}, id="delay-wrong-type"),
        pytest.param({"type": "DELAY", "title": "x", "delayMinutes": -3}, id="delay-negative"),
        pytest.param({"type": "DELAY", "title": "t" * 161}, id="title-over-long"),
        pytest.param({"type": "DELAY", "title": "x", "effectiveFrom": "yesterday"}, id="date-malformed"),
        pytest.param({"type": "DELAY", "title": "x", "scope": {"lineIds": ["not-a-uuid"]}}, id="scope-bad-uuid"),
        pytest.param({"type": "DELAY", "title": "x", "source": "GPS"}, id="source-not-a-choice"),
    ],
)
def test_staff_disruption_create_rejects_malformed_bodies(payload: dict[str, Any]) -> None:
    staff = _client_for(RoleAssignment.Role.STAFF)
    assert_error(staff.post(STAFF_DISRUPTIONS_URL, payload, format="json"), 400, "VALIDATION_ERROR")
    assert not Disruption.objects.exists()


def test_staff_disruption_create_ignores_client_supplied_author_and_status() -> None:
    staff = _client_for(RoleAssignment.Role.STAFF)
    other_author = str(uuid.uuid4())
    line = Line.objects.create(code="L-SCOPE", name="Scoped line")

    response = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DELAY",
            "title": SQL_PAYLOAD,
            "delayMinutes": 5,
            "scope": {"lineIds": [str(line.id)]},
            "authorId": other_author,
            "status": "CLOSED",
        },
        format="json",
    )

    assert response.status_code == 201
    disruption = Disruption.objects.get()
    assert disruption.title == SQL_PAYLOAD
    assert str(disruption.author_id) != other_author
    assert disruption.status != "CLOSED"
