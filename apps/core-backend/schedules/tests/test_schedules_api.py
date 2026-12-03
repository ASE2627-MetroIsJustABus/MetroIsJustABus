import json
import uuid
from datetime import UTC, date, datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from network.models import Line
from network.services import deactivate_line
from schedules.models import Holiday, Schedule, ScheduleVariant
from schedules.selectors import operating_today, to_service_date

LOGIN_URL = "/api/core/v1/auth/login"
STAFF_HOLIDAYS_URL = "/api/core/v1/staff/holidays"
STAFF_SCHEDULES_URL = "/api/core/v1/staff/schedules"


def _staff_holiday_url(holiday_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/holidays/{holiday_id}"


def _staff_holiday_deactivate_url(holiday_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/holidays/{holiday_id}/deactivate"


def _staff_schedule_url(schedule_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}"


def _staff_schedule_publish_url(schedule_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/publish"


def _staff_schedule_retire_url(schedule_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/retire"


def _staff_schedule_revise_url(schedule_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/revise"


def _staff_schedule_variants_url(schedule_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/variants"


def _staff_schedule_variant_url(schedule_id: uuid.UUID, variant_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/variants/{variant_id}"


def _staff_schedule_variant_deactivate_url(schedule_id: uuid.UUID, variant_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/variants/{variant_id}/deactivate"


def _staff_line_resolution_url(line_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/lines/{line_id}/schedule-resolution"


def _signed_in_client(*, email: str, role: str) -> APIClient:
    password = "pass-staff-schedules-1234"
    create_user_credentials(
        email=email,
        raw_password=password,
        full_name=f"Test {role}",
        role=role,
    )
    client = APIClient()
    login_resp = client.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert login_resp.status_code == 200
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {login_resp.json()['accessToken']}")
    return authed


class _FixedClock:
    def __init__(self, instant: datetime) -> None:
        self._instant = instant

    def now(self) -> datetime:
        return self._instant


@pytest.mark.django_db
@pytest.mark.req("FR-072")
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-050")
def test_staff_schedules_and_holidays_deny_visitors_and_passengers() -> None:
    line = Line.objects.create(code="L-SCH-AUTH", name="Auth Schedule Line")
    holiday = Holiday.objects.create(service_date=date(2026, 12, 25), name="Christmas")
    schedule = Schedule.objects.create(line=line, name="Base Timetable")
    variant = ScheduleVariant.objects.create(
        schedule=schedule,
        code="WEEKDAYS",
        name="Weekdays",
        condition_type=ScheduleVariant.ConditionType.WEEKLY,
        weekdays=[1, 2, 3, 4, 5],
    )
    visitor = APIClient()
    passenger = _signed_in_client(email="passenger-sched@example.com", role=RoleAssignment.Role.PASSENGER)

    requests_to_check = [
        ("get", STAFF_HOLIDAYS_URL, None),
        ("post", STAFF_HOLIDAYS_URL, {"serviceDate": "2026-01-01", "name": "New Year"}),
        ("get", _staff_holiday_url(holiday.id), None),
        ("patch", _staff_holiday_url(holiday.id), {"name": "Christmas Day"}),
        ("post", _staff_holiday_deactivate_url(holiday.id), None),
        ("get", STAFF_SCHEDULES_URL, None),
        ("post", STAFF_SCHEDULES_URL, {"lineId": str(line.id), "name": "Winter"}),
        ("get", _staff_schedule_url(schedule.id), None),
        ("patch", _staff_schedule_url(schedule.id), {"name": "Updated"}),
        ("post", _staff_schedule_publish_url(schedule.id), {}),
        ("post", _staff_schedule_retire_url(schedule.id), None),
        ("post", _staff_schedule_revise_url(schedule.id), None),
        (
            "post",
            _staff_schedule_variants_url(schedule.id),
            {"code": "SAT", "name": "Saturday", "conditionType": "WEEKLY", "weekdays": [6]},
        ),
        (
            "patch",
            _staff_schedule_variant_url(schedule.id, variant.id),
            {"name": "Mon-Fri"},
        ),
        ("post", _staff_schedule_variant_deactivate_url(schedule.id, variant.id), None),
        ("get", _staff_line_resolution_url(line.id), None),
    ]

    for method, url, payload in requests_to_check:
        visitor_resp = getattr(visitor, method)(url, payload, format="json")
        assert visitor_resp.status_code == 401
        assert visitor_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"

        passenger_resp = getattr(passenger, method)(url, payload, format="json")
        assert passenger_resp.status_code == 403
        assert passenger_resp.json()["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.django_db
@pytest.mark.req("FR-072")
@pytest.mark.req("FR-075")
@pytest.mark.req("FR-103")
def test_staff_can_create_edit_revise_and_publish_schedule_variants() -> None:
    staff = _signed_in_client(email="staff-sched@example.com", role=RoleAssignment.Role.STAFF)
    line = Line.objects.create(code="L-RED", name="Red Line")

    create_resp = staff.post(
        STAFF_SCHEDULES_URL,
        {
            "lineId": str(line.id),
            "name": "  Winter 2026  ",
            "validFrom": "2026-12-01",
            "validTo": "2027-03-31",
            "variants": [
                {
                    "code": "WEEKDAYS",
                    "name": "Weekdays",
                    "conditionType": "WEEKLY",
                    "weekdays": [5, 1, 2, 3, 4],
                },
                {
                    "code": "HOLIDAYS",
                    "name": "Public Holidays",
                    "conditionType": "HOLIDAY",
                },
            ],
        },
        format="json",
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    schedule_id = uuid.UUID(created["id"])
    assert created["lineCode"] == "L-RED"
    assert created["name"] == "Winter 2026"
    assert created["revision"] == 1
    assert created["status"] == "DRAFT"
    assert len(created["variants"]) == 2
    weekdays_variant = next(v for v in created["variants"] if v["code"] == "WEEKDAYS")
    assert weekdays_variant["weekdays"] == [1, 2, 3, 4, 5]

    patch_schedule = staff.patch(
        _staff_schedule_url(schedule_id),
        {"name": "Winter 2026 Express", "validTo": "2027-04-30"},
        format="json",
    )
    assert patch_schedule.status_code == 200
    assert patch_schedule.json()["name"] == "Winter 2026 Express"
    assert patch_schedule.json()["validTo"] == "2027-04-30"
    assert patch_schedule.json()["version"] == 2

    add_special = staff.post(
        _staff_schedule_variants_url(schedule_id),
        {
            "code": "FESTIVAL",
            "name": "City Festival",
            "conditionType": "SPECIAL_DATE",
            "startDate": "2026-12-20",
        },
        format="json",
    )
    assert add_special.status_code == 201
    special_id = uuid.UUID(add_special.json()["id"])
    assert add_special.json()["startDate"] == "2026-12-20"
    assert add_special.json()["endDate"] == "2026-12-20"

    edit_special = staff.patch(
        _staff_schedule_variant_url(schedule_id, special_id),
        {"endDate": "2026-12-21", "name": "City Festival Weekend"},
        format="json",
    )
    assert edit_special.status_code == 200
    assert edit_special.json()["endDate"] == "2026-12-21"
    assert edit_special.json()["version"] == 2

    deactivate_special = staff.post(_staff_schedule_variant_deactivate_url(schedule_id, special_id))
    assert deactivate_special.status_code == 200
    assert deactivate_special.json()["status"] == "INACTIVE"
    assert deactivate_special.json()["version"] == 3

    publish_resp = staff.post(_staff_schedule_publish_url(schedule_id), {}, format="json")
    assert publish_resp.status_code == 200
    published = publish_resp.json()
    assert published["status"] == "PUBLISHED"
    assert published["publishedAt"].endswith("Z")

    # Published revision cannot be mutated in place (FR-075).
    blocked_patch = staff.patch(_staff_schedule_url(schedule_id), {"name": "Tampered"}, format="json")
    assert blocked_patch.status_code == 409
    assert blocked_patch.json()["error"]["code"] == "SCHEDULE_NOT_EDITABLE"

    blocked_add = staff.post(
        _staff_schedule_variants_url(schedule_id),
        {"code": "SAT", "name": "Saturday", "conditionType": "WEEKLY", "weekdays": [6]},
        format="json",
    )
    assert blocked_add.status_code == 409

    # Revise creates revision 2 draft cloning only active variants.
    revise_resp = staff.post(_staff_schedule_revise_url(schedule_id))
    assert revise_resp.status_code == 201
    rev2 = revise_resp.json()
    rev2_id = uuid.UUID(rev2["id"])
    assert rev2["revision"] == 2
    assert rev2["status"] == "DRAFT"
    assert [v["code"] for v in rev2["variants"]] == ["HOLIDAYS", "WEEKDAYS"]

    # Publishing rev 2 with supersedeExisting retires rev 1 cleanly.
    publish_rev2 = staff.post(
        _staff_schedule_publish_url(rev2_id),
        {"supersedeExisting": True},
        format="json",
    )
    assert publish_rev2.status_code == 200
    assert publish_rev2.json()["status"] == "PUBLISHED"

    rev1_after = staff.get(_staff_schedule_url(schedule_id))
    assert rev1_after.status_code == 200
    assert rev1_after.json()["status"] == "RETIRED"
    assert rev1_after.json()["retiredAt"].endswith("Z")


@pytest.mark.django_db
@pytest.mark.req("FR-072")
@pytest.mark.req("NFR-033")
def test_schedule_variant_resolution_follows_a01_precedence_and_no_fallback() -> None:
    staff = _signed_in_client(email="staff-a01@example.com", role=RoleAssignment.Role.STAFF)
    line = Line.objects.create(code="L-A01", name="Precedence Line")

    # Manage holidays via staff endpoints (TUE 2026-12-08 & FRI 2026-12-25).
    h1_resp = staff.post(
        STAFF_HOLIDAYS_URL,
        {"serviceDate": "2026-12-08", "name": "Immaculate Conception"},
        format="json",
    )
    assert h1_resp.status_code == 201
    holiday_dec8_id = uuid.UUID(h1_resp.json()["id"])

    h2_resp = staff.post(
        STAFF_HOLIDAYS_URL,
        {"serviceDate": "2026-12-25", "name": "Christmas Day"},
        format="json",
    )
    assert h2_resp.status_code == 201

    create_resp = staff.post(
        STAFF_SCHEDULES_URL,
        {
            "lineId": str(line.id),
            "name": "December Service",
            "validFrom": "2026-12-01",
            "validTo": "2026-12-31",
            "variants": [
                {"code": "WEEKDAYS", "name": "Weekdays", "conditionType": "WEEKLY", "weekdays": [1, 2, 3, 4, 5]},
                {"code": "SAT", "name": "Saturday", "conditionType": "WEEKLY", "weekdays": [6]},
                {"code": "HOL", "name": "Holiday", "conditionType": "HOLIDAY"},
                {
                    "code": "XMAS",
                    "name": "Christmas Reduced",
                    "conditionType": "SPECIAL_DATE",
                    "startDate": "2026-12-25",
                    "endDate": "2026-12-26",
                },
            ],
        },
        format="json",
    )
    assert create_resp.status_code == 201
    schedule_id = uuid.UUID(create_resp.json()["id"])
    assert staff.post(_staff_schedule_publish_url(schedule_id), {}, format="json").status_code == 200

    # Ordinary Monday (2026-12-07) -> WEEKLY Weekdays
    mon = staff.get(f"{_staff_line_resolution_url(line.id)}?serviceDate=2026-12-07")
    assert mon.status_code == 200
    assert mon.json()["variant"]["code"] == "WEEKDAYS"

    # Holiday on Tuesday (2026-12-08) -> HOLIDAY overrides WEEKLY
    tue_hol = staff.get(f"{_staff_line_resolution_url(line.id)}?serviceDate=2026-12-08")
    assert tue_hol.status_code == 200
    assert tue_hol.json()["variant"]["code"] == "HOL"

    # Special date on Friday Christmas (2026-12-25) -> SPECIAL_DATE overrides HOLIDAY & WEEKLY
    xmas = staff.get(f"{_staff_line_resolution_url(line.id)}?serviceDate=2026-12-25")
    assert xmas.status_code == 200
    assert xmas.json()["variant"]["code"] == "XMAS"

    # Saturday (2026-12-12) -> WEEKLY Saturday
    sat = staff.get(f"{_staff_line_resolution_url(line.id)}?serviceDate=2026-12-12")
    assert sat.status_code == 200
    assert sat.json()["variant"]["code"] == "SAT"

    # Sunday (2026-12-13) has no variant -> no fallback invention
    sun = staff.get(f"{_staff_line_resolution_url(line.id)}?serviceDate=2026-12-13")
    assert sun.status_code == 200
    assert sun.json()["schedule"]["id"] == str(schedule_id)
    assert sun.json()["variant"] is None

    # Date outside validity window -> no schedule and no variant
    outside = staff.get(f"{_staff_line_resolution_url(line.id)}?serviceDate=2027-01-05")
    assert outside.status_code == 200
    assert outside.json()["schedule"] is None
    assert outside.json()["variant"] is None

    # Deactivating holiday reverts 2026-12-08 back to Tuesday WEEKLY
    assert staff.post(_staff_holiday_deactivate_url(holiday_dec8_id)).status_code == 200
    tue_reverted = staff.get(f"{_staff_line_resolution_url(line.id)}?serviceDate=2026-12-08")
    assert tue_reverted.status_code == 200
    assert tue_reverted.json()["variant"]["code"] == "WEEKDAYS"

    # Operating timezone conversion: summer 23:30 UTC is already the next day in Europe/Lisbon (+01:00)
    summer_clock = _FixedClock(datetime(2026, 7, 1, 23, 30, tzinfo=UTC))
    assert operating_today(summer_clock) == date(2026, 7, 2)
    assert to_service_date(datetime(2026, 7, 1, 22, 59, tzinfo=UTC)) == date(2026, 7, 1)


@pytest.mark.django_db
@pytest.mark.req("FR-072")
@pytest.mark.req("FR-074")
def test_schedule_consistency_rejects_same_tier_overlaps_and_invalid_state() -> None:
    staff = _signed_in_client(email="staff-fr074@example.com", role=RoleAssignment.Role.STAFF)
    line = Line.objects.create(code="L-CONS", name="Consistency Line")

    # Empty schedule cannot be published.
    empty_sched = staff.post(
        STAFF_SCHEDULES_URL,
        {"lineId": str(line.id), "name": "Empty Draft"},
        format="json",
    ).json()
    empty_id = uuid.UUID(empty_sched["id"])
    empty_pub = staff.post(_staff_schedule_publish_url(empty_id), {}, format="json")
    assert empty_pub.status_code == 422
    assert empty_pub.json()["error"]["code"] == "INVALID_SCHEDULE_PUBLISH"

    # Same-tier WEEKLY overlap rejected and not persisted.
    assert (
        staff.post(
            _staff_schedule_variants_url(empty_id),
            {"code": "WK", "name": "Mon-Fri", "conditionType": "WEEKLY", "weekdays": [1, 2, 3, 4, 5]},
            format="json",
        ).status_code
        == 201
    )
    weekly_overlap = staff.post(
        _staff_schedule_variants_url(empty_id),
        {"code": "FRI-SUN", "name": "Fri-Sun", "conditionType": "WEEKLY", "weekdays": [5, 6, 7]},
        format="json",
    )
    assert weekly_overlap.status_code == 422
    assert weekly_overlap.json()["error"]["code"] == "SCHEDULE_VARIANT_OVERLAP"
    assert ScheduleVariant.objects.filter(schedule_id=empty_id).count() == 1

    # Same-tier SPECIAL_DATE overlap rejected.
    assert (
        staff.post(
            _staff_schedule_variants_url(empty_id),
            {
                "code": "SP1",
                "name": "Special 1",
                "conditionType": "SPECIAL_DATE",
                "startDate": "2026-12-24",
                "endDate": "2026-12-26",
            },
            format="json",
        ).status_code
        == 201
    )
    special_overlap = staff.post(
        _staff_schedule_variants_url(empty_id),
        {
            "code": "SP2",
            "name": "Special 2",
            "conditionType": "SPECIAL_DATE",
            "startDate": "2026-12-26",
            "endDate": "2026-12-27",
        },
        format="json",
    )
    assert special_overlap.status_code == 422
    assert special_overlap.json()["error"]["code"] == "SCHEDULE_VARIANT_OVERLAP"

    # Disjoint explicit HOLIDAY dates allowed, overlapping explicit date rejected.
    assert (
        staff.post(
            _staff_schedule_variants_url(empty_id),
            {
                "code": "HOL-JAN",
                "name": "Jan Holiday",
                "conditionType": "HOLIDAY",
                "holidayDates": ["2026-01-01"],
            },
            format="json",
        ).status_code
        == 201
    )
    assert (
        staff.post(
            _staff_schedule_variants_url(empty_id),
            {
                "code": "HOL-MAY",
                "name": "May Holiday",
                "conditionType": "HOLIDAY",
                "holidayDates": ["2026-05-01"],
            },
            format="json",
        ).status_code
        == 201
    )
    catch_all_overlap = staff.post(
        _staff_schedule_variants_url(empty_id),
        {"code": "HOL-ALL", "name": "All Holidays", "conditionType": "HOLIDAY"},
        format="json",
    )
    assert catch_all_overlap.status_code == 422
    assert catch_all_overlap.json()["error"]["code"] == "SCHEDULE_VARIANT_OVERLAP"

    # Publish schedule 1 covering 2026-01-01..2026-06-30, then verify window overlap check.
    staff.patch(
        _staff_schedule_url(empty_id),
        {"validFrom": "2026-01-01", "validTo": "2026-06-30"},
        format="json",
    )
    assert staff.post(_staff_schedule_publish_url(empty_id), {}, format="json").status_code == 200

    overlapping_draft = staff.post(
        STAFF_SCHEDULES_URL,
        {
            "lineId": str(line.id),
            "name": "Overlapping",
            "validFrom": "2026-06-01",
            "validTo": "2026-12-31",
            "variants": [
                {
                    "code": "ALL",
                    "name": "Daily",
                    "conditionType": "WEEKLY",
                    "weekdays": [1, 2, 3, 4, 5, 6, 7],
                }
            ],
        },
        format="json",
    ).json()
    overlap_pub = staff.post(_staff_schedule_publish_url(uuid.UUID(overlapping_draft["id"])), {}, format="json")
    assert overlap_pub.status_code == 409
    assert overlap_pub.json()["error"]["code"] == "SCHEDULE_WINDOW_OVERLAP"

    # Inactive line rejects new schedule creation.
    deactivate_line(line)
    inactive_resp = staff.post(
        STAFF_SCHEDULES_URL,
        {"lineId": str(line.id), "name": "Blocked"},
        format="json",
    )
    assert inactive_resp.status_code == 422
    assert inactive_resp.json()["error"]["code"] == "INACTIVE_SCHEDULE_LINE"


@pytest.mark.django_db
@pytest.mark.req("FR-072")
@pytest.mark.req("FR-074")
def test_schedule_models_enforce_database_constraints() -> None:
    line = Line.objects.create(code="L-DB", name="DB Constraints Line")
    schedule = Schedule.objects.create(
        line=line,
        name="Valid Window",
        revision=1,
        valid_from=date(2026, 1, 1),
        valid_to=date(2026, 12, 31),
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        Holiday.objects.create(service_date=date(2026, 1, 1), name="")

    with pytest.raises(IntegrityError), transaction.atomic():
        Schedule.objects.create(
            line=line,
            name="Bad Window",
            revision=2,
            valid_from=date(2026, 5, 10),
            valid_to=date(2026, 5, 1),
        )

    with pytest.raises(IntegrityError), transaction.atomic():
        ScheduleVariant.objects.create(
            schedule=schedule,
            code="BAD_SPECIAL",
            name="Missing Dates",
            condition_type=ScheduleVariant.ConditionType.SPECIAL_DATE,
        )

    with pytest.raises(IntegrityError), transaction.atomic():
        ScheduleVariant.objects.create(
            schedule=schedule,
            code="BAD_WEEKLY",
            name="Weekly With Date",
            condition_type=ScheduleVariant.ConditionType.WEEKLY,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 2),
        )


@pytest.mark.unit
@pytest.mark.req("FR-072")
def test_openapi_schema_includes_schedule_endpoints_without_warnings() -> None:
    output = StringIO()
    call_command("spectacular", format="openapi-json", validate=True, fail_on_warn=True, stdout=output)
    schema = json.loads(output.getvalue())

    assert "200" in schema["paths"][STAFF_HOLIDAYS_URL]["get"]["responses"]
    assert "201" in schema["paths"][STAFF_HOLIDAYS_URL]["post"]["responses"]
    assert "200" in schema["paths"][STAFF_SCHEDULES_URL]["get"]["responses"]
    assert "201" in schema["paths"][STAFF_SCHEDULES_URL]["post"]["responses"]
    assert "200" in schema["paths"]["/api/core/v1/staff/schedules/{schedule_id}/publish"]["post"]["responses"]
    assert "200" in schema["paths"]["/api/core/v1/staff/lines/{line_id}/schedule-resolution"]["get"]["responses"]


@pytest.mark.django_db
@pytest.mark.req("FR-074")
def test_schedule_edit_rollbacks_leave_no_partial_or_inconsistent_variants() -> None:
    """Verify invalid variant creation, PATCH overlap, and reactivation leave persisted data intact."""
    staff = _signed_in_client(email="staff-fr074-rollback@example.com", role=RoleAssignment.Role.STAFF)
    line = Line.objects.create(code="L-ROLLBACK", name="Rollback Line")

    # Creating a schedule with overlapping inline variants rolls back the entire schedule.
    bad_create = staff.post(
        STAFF_SCHEDULES_URL,
        {
            "lineId": str(line.id),
            "name": "Atomic Rollback",
            "variants": [
                {"code": "WK-A", "name": "Mon-Wed", "conditionType": "WEEKLY", "weekdays": [1, 2, 3]},
                {"code": "WK-B", "name": "Wed-Fri", "conditionType": "WEEKLY", "weekdays": [3, 4, 5]},
            ],
        },
        format="json",
    )
    assert bad_create.status_code == 422
    assert bad_create.json()["error"]["code"] == "SCHEDULE_VARIANT_OVERLAP"
    assert Schedule.objects.filter(line=line).count() == 0
    assert ScheduleVariant.objects.filter(schedule__line=line).count() == 0

    # Create a valid draft schedule with two disjoint WEEKLY variants.
    draft_resp = staff.post(
        STAFF_SCHEDULES_URL,
        {
            "lineId": str(line.id),
            "name": "Valid Draft",
            "variants": [
                {"code": "WK-MON", "name": "Mon-Tue", "conditionType": "WEEKLY", "weekdays": [1, 2]},
                {"code": "WK-THU", "name": "Thu-Fri", "conditionType": "WEEKLY", "weekdays": [4, 5]},
            ],
        },
        format="json",
    )
    assert draft_resp.status_code == 201
    draft_id = uuid.UUID(draft_resp.json()["id"])
    thu_variant = ScheduleVariant.objects.get(schedule_id=draft_id, code="WK-THU")
    initial_schedule_version = Schedule.objects.get(id=draft_id).version
    initial_variant_version = thu_variant.version

    # PATCHing WK-THU to overlap WK-MON is rejected and preserves persisted weekdays/versions.
    overlap_patch = staff.patch(
        _staff_schedule_variant_url(draft_id, thu_variant.id),
        {"weekdays": [2, 4, 5]},
        format="json",
    )
    assert overlap_patch.status_code == 422
    assert overlap_patch.json()["error"]["code"] == "SCHEDULE_VARIANT_OVERLAP"
    thu_variant.refresh_from_db()
    assert thu_variant.weekdays == [4, 5]
    assert thu_variant.version == initial_variant_version
    assert Schedule.objects.get(id=draft_id).version == initial_schedule_version

    # Deactivate WK-THU, add WK-ALL covering Thursday, then verify reactivating WK-THU is rejected.
    deact_resp = staff.post(_staff_schedule_variant_deactivate_url(draft_id, thu_variant.id), {}, format="json")
    assert deact_resp.status_code == 200
    assert (
        staff.post(
            _staff_schedule_variants_url(draft_id),
            {"code": "WK-ALL", "name": "Wed-Sun", "conditionType": "WEEKLY", "weekdays": [3, 4, 5, 6, 7]},
            format="json",
        ).status_code
        == 201
    )
    reactivate_overlap = staff.patch(
        _staff_schedule_variant_url(draft_id, thu_variant.id),
        {"status": "ACTIVE"},
        format="json",
    )
    assert reactivate_overlap.status_code == 422
    assert reactivate_overlap.json()["error"]["code"] == "SCHEDULE_VARIANT_OVERLAP"
    thu_variant.refresh_from_db()
    assert thu_variant.status == ScheduleVariant.Status.INACTIVE
