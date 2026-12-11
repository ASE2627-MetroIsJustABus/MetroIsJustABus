"""MET-200: import the borrowed Metro Mondego network snapshot through the staff API (NI-01 to NI-10).

The real snapshot files stay out of this public repository (decision record point 5), so these tests use small
hand-made snapshots in the same format. The staff API is replaced by an in-memory fake for the import logic and by
local HTTP servers for the client's failure handling.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import secrets
import socket
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any  # Any: parsed JSON documents

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/data/import_network.py"
TOKEN = "tok-" + secrets.token_hex(12)  # generated per run, never a literal (gitleaks)
PASSWORD = "pw-" + secrets.token_hex(12)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("import_network", SCRIPT)
    assert spec and spec.loader, f"{SCRIPT} is missing"
    module = importlib.util.module_from_spec(spec)
    sys.modules["import_network"] = module
    spec.loader.exec_module(module)
    return module


imp = _load()


# --- snapshot fixtures ---------------------------------------------------------------------------------------------

STOPS = [
    {"id": "1", "code": "cbr_1", "name": "Alpha", "lines": ["U1", "S1"], "isSuburbanOnly": False, "coords": {}},
    {"id": "2", "code": "cbr_2", "name": "Bravo", "lines": ["U1", "S1"], "isSuburbanOnly": False, "coords": {}},
    {"id": "3", "code": "cbr_3", "name": "Charlie", "lines": ["U1", "S1"], "isSuburbanOnly": False, "coords": {}},
    {"id": "4", "code": "cbr_4", "name": "Delta (desc)", "lines": [], "isSuburbanOnly": True, "coords": {}},
]


def _trip(trip_id: str, line: str, day: str, direction: str, stops: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "id": trip_id,
        "line": line,
        "lineType": "urbana",
        "dayType": day,
        "direction": direction,
        "finalDestination": stops[-1][0],
        "stops": [{"name": name, "time": at} for name, at in stops],
    }


ABC = ["Alpha", "Bravo", "Charlie"]


def _trips() -> dict[str, list[dict[str, Any]]]:
    return {
        "DU": [
            _trip("u1-DU-0-1", "U1", "DU", "P-S", list(zip(ABC, ["05:50:00", "05:51:29", "05:52:30"], strict=True))),
            _trip("u1-DU-0-2", "U1", "DU", "P-S", list(zip(ABC, ["06:10:00", "06:11:00", "06:12:00"], strict=True))),
            _trip("u1-DU-1-5", "U1", "DU", "S-P", [("Charlie", "23:50:00"), ("Alpha", "24:05:00")]),
            _trip("u1-DU-1-6", "U1", "DU", "S-P", [("Charlie", "24:10:00"), ("Alpha", "24:20:00")]),
            _trip("s1-DU-0-3", "S1", "DU", "P-S", [("Alpha", "07:00:00"), ("Bravo", "07:04:00")]),
            _trip("s1-DU-0-4", "S1", "DU", "P-S", list(zip(ABC, ["07:30:00", "07:34:00", "07:40:00"], strict=True))),
        ],
        "Sab": [
            _trip("u1-Sab-0-1", "U1", "Sab", "P-S", list(zip(ABC, ["08:00:00", "08:01:00", "08:02:00"], strict=True)))
        ],
        "Dom": [
            _trip("u1-Dom-0-1", "U1", "Dom", "P-S", list(zip(ABC, ["09:00:00", "09:01:00", "09:02:00"], strict=True)))
        ],
    }


def _write_snapshot(directory: Path, *, stops: Any = None, trips: dict[str, Any] | None = None) -> dict[str, str]:
    """Write the four files and return their checksums, as the decision record lists them."""
    files = {"stops.json": STOPS if stops is None else stops}
    for day, items in (_trips() if trips is None else trips).items():
        files[f"trips-{day}.json"] = items
    sums = {}
    for name, content in files.items():
        data = json.dumps(content, ensure_ascii=False).encode()
        (directory / name).write_bytes(data)
        sums[name] = hashlib.sha256(data).hexdigest()
    return sums


@pytest.fixture
def snapshot(tmp_path: Path) -> Any:
    sums = _write_snapshot(tmp_path)
    return imp.load_snapshot(tmp_path, checksums=sums)


@pytest.fixture
def network(snapshot: Any) -> Any:
    return imp.build_network(snapshot)


# --- NI-01 / NI-02: snapshot checks ----------------------------------------------------------------------------------


@pytest.mark.req("FR-074")  # MET-200 NI-01
def test_shipped_checksums_are_the_ones_in_the_decision_record() -> None:
    record = (ROOT / "docs/decisions/met-200-external-network-data.md").read_text(encoding="utf-8")
    assert set(imp.SNAPSHOT_SHA256) == {"stops.json", "trips-DU.json", "trips-Sab.json", "trips-Dom.json"}
    for name, digest in imp.SNAPSHOT_SHA256.items():
        assert f"`{name}`" in record and f"`{digest}`" in record


@pytest.mark.req("FR-074")  # MET-200 NI-01
def test_a_file_with_another_checksum_is_refused(tmp_path: Path) -> None:
    sums = _write_snapshot(tmp_path)
    sums["trips-Sab.json"] = "0" * 64
    with pytest.raises(imp.SnapshotError, match="trips-Sab.json.*checksum"):
        imp.load_snapshot(tmp_path, checksums=sums)


@pytest.mark.req("FR-074")  # MET-200 NI-01
def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    sums = _write_snapshot(tmp_path)
    (tmp_path / "trips-Dom.json").unlink()
    with pytest.raises(imp.SnapshotError, match="trips-Dom.json"):
        imp.load_snapshot(tmp_path, checksums=sums)


def _broken(mutate: Callable[[dict[str, list[dict[str, Any]]]], None]) -> dict[str, list[dict[str, Any]]]:
    trips = _trips()
    mutate(trips)
    return trips


@pytest.mark.req("FR-074")  # MET-200 NI-02
@pytest.mark.parametrize(
    ("trips", "message"),
    [
        (_broken(lambda t: t["DU"][0].pop("direction")), r"trips-DU.json.*u1-DU-0-1.*direction"),
        (_broken(lambda t: t["DU"][1]["stops"][1].update(name="Nowhere")), r"trips-DU.json.*u1-DU-0-2.*Nowhere"),
        (_broken(lambda t: t["Sab"][0]["stops"][2].update(time="07:59:00")), r"trips-Sab.json.*u1-Sab-0-1.*time"),
        (_broken(lambda t: t["Dom"][0].update(dayType="DU")), r"trips-Dom.json.*u1-Dom-0-1.*dayType"),
        (_broken(lambda t: t["DU"][4]["stops"][0].update(time="7h")), r"trips-DU.json.*s1-DU-0-3.*time"),
        (_broken(lambda t: t["DU"][5].update(id=t["DU"][4]["id"])), r"trips-DU.json.*s1-DU-0-3.*duplicate"),
    ],
)
def test_invalid_content_is_refused_naming_file_and_trip(tmp_path: Path, trips: Any, message: str) -> None:
    sums = _write_snapshot(tmp_path, trips=trips)
    with pytest.raises(imp.SnapshotError, match=message):
        imp.load_snapshot(tmp_path, checksums=sums)


@pytest.mark.req("FR-074")  # MET-200 NI-02
def test_a_stop_without_code_is_refused(tmp_path: Path) -> None:
    stops = [dict(s) for s in STOPS]
    del stops[1]["code"]
    sums = _write_snapshot(tmp_path, stops=stops)
    with pytest.raises(imp.SnapshotError, match="stops.json.*code"):
        imp.load_snapshot(tmp_path, checksums=sums)


# --- NI-03 to NI-06: mapping -----------------------------------------------------------------------------------------


@pytest.mark.req("FR-070")  # MET-200 NI-03
def test_stops_keep_their_source_code_and_name(network: Any) -> None:
    assert [(s.code, s.name) for s in network.stops] == [(s["code"], s["name"]) for s in STOPS]


@pytest.mark.req("FR-070")  # MET-200 NI-03
def test_line_names_come_from_the_end_stops_of_the_longest_sequence(network: Any) -> None:
    assert {line.code: line.name for line in network.lines} == {
        "S1": "S1 Alpha - Charlie",
        "U1": "U1 Alpha - Charlie",
    }


@pytest.mark.req("FR-071")  # MET-200 NI-04
def test_each_distinct_sequence_becomes_one_labelled_stop_order(network: Any) -> None:
    orders = {(o.line, o.label): o.stop_codes for o in network.stop_orders}
    assert orders == {
        ("S1", "P-S Alpha - Bravo"): ["cbr_1", "cbr_2"],
        ("S1", "P-S Alpha - Charlie"): ["cbr_1", "cbr_2", "cbr_3"],
        ("U1", "P-S Alpha - Charlie"): ["cbr_1", "cbr_2", "cbr_3"],
        ("U1", "S-P Charlie - Alpha"): ["cbr_3", "cbr_1"],
    }


@pytest.mark.req("FR-073")  # MET-200 NI-05
def test_offsets_are_whole_minutes_from_the_first_stop_rounded_half_up(network: Any) -> None:
    trip = next(t for t in network.trips if t.public_id == "u1-DU-0-1")
    assert (trip.line, trip.label, trip.variant, trip.start_time) == ("U1", "P-S Alpha - Charlie", "DU", "05:50:00")
    assert trip.offsets == [0, 1, 3]  # 89 s -> 1 min, 150 s -> 3 min


@pytest.mark.req("FR-073")  # MET-200 NI-05
def test_a_trip_running_past_midnight_keeps_increasing_offsets(network: Any) -> None:
    trip = next(t for t in network.trips if t.public_id == "u1-DU-1-5")
    assert (trip.start_time, trip.offsets) == ("23:50:00", [0, 15])


@pytest.mark.req("FR-073")  # MET-200 NI-05
def test_day_types_map_to_variants_and_sunday_trips_also_run_on_holidays(network: Any) -> None:
    by_variant: dict[str, list[str]] = {}
    for trip in network.trips:
        by_variant.setdefault(trip.variant, []).append(trip.public_id)
    assert by_variant == {
        "DU": ["u1-DU-0-1", "u1-DU-0-2", "u1-DU-1-5", "s1-DU-0-3", "s1-DU-0-4"],
        "SAB": ["u1-Sab-0-1"],
        "DOM": ["u1-Dom-0-1"],
        "HOL": ["u1-Dom-0-1"],
    }
    assert {v.code: (v.condition_type, v.weekdays) for v in imp.VARIANTS} == {
        "DU": ("WEEKLY", [1, 2, 3, 4, 5]),
        "SAB": ("WEEKLY", [6]),
        "DOM": ("WEEKLY", [7]),
        "HOL": ("HOLIDAY", []),
    }


@pytest.mark.req("FR-073")  # MET-200 NI-05
def test_holiday_calendar_matches_the_approved_dates() -> None:
    assert [d for d, _ in imp.HOLIDAYS] == [
        "2026-12-25",
        "2027-01-01",
        "2027-03-26",
        "2027-04-25",
        "2027-05-01",
        "2027-05-27",
        "2027-06-10",
        "2027-07-04",
        "2027-08-15",
        "2027-10-05",
        "2027-11-01",
        "2027-12-01",
        "2027-12-08",
        "2027-12-25",
    ]
    assert all(name.strip() for _, name in imp.HOLIDAYS)


@pytest.mark.req("FR-073")  # MET-200 NI-06
def test_trips_starting_at_or_after_midnight_are_skipped_and_listed(network: Any) -> None:
    assert "u1-DU-1-6" not in {t.public_id for t in network.trips}
    assert network.skipped == [{"trip": "u1-DU-1-6", "file": "trips-DU.json", "reason": "starts at or after 24:00"}]


# --- fake staff API --------------------------------------------------------------------------------------------------


class FakeStaffApi:
    """In-memory stand-in for the core staff API, with the response shapes the real endpoints return."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.stops: list[dict[str, Any]] = []
        self.lines: list[dict[str, Any]] = []
        self.patterns: dict[str, list[dict[str, Any]]] = {}
        self.schedules: list[dict[str, Any]] = []
        self.holidays: list[dict[str, Any]] = []
        self.fail_on: str | None = None

    @staticmethod
    def _id() -> str:
        return str(uuid.uuid4())

    def _schedule(self, schedule_id: str) -> dict[str, Any]:
        return next(s for s in self.schedules if s["id"] == schedule_id)

    def get_all(self, path: str, params: dict[str, str] | None = None) -> list[dict[str, Any]]:
        self.calls.append(("GET", path))
        if path == "staff/stops":
            return list(self.stops)
        if path == "staff/lines":
            return list(self.lines)
        if path == "staff/holidays":
            return list(self.holidays)
        if path == "staff/schedules":
            line_id = (params or {}).get("lineId")
            return [s for s in self.schedules if line_id is None or s["lineId"] == line_id]
        raise AssertionError(f"unexpected list {path}")

    def get(self, path: str) -> dict[str, Any]:
        self.calls.append(("GET", path))
        parts = path.split("/")
        if parts[:2] == ["staff", "lines"] and parts[3] == "patterns":
            return {"lineId": parts[2], "patterns": self.patterns.get(parts[2], [])}
        if parts[:2] == ["staff", "schedules"] and len(parts) == 3:
            return self._schedule(parts[2])
        raise AssertionError(f"unexpected get {path}")

    def put(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("PUT", path))
        line_id = path.split("/")[2]
        pattern = {
            "id": self._id(),
            "directionLabel": body["directionLabel"],
            "revision": 1,
            "stops": [
                {"position": i, "stopId": sid, "patternStopId": self._id()}
                for i, sid in enumerate(body["stopIds"], start=1)
            ],
        }
        self.patterns.setdefault(line_id, []).append(pattern)
        return {"lineId": line_id, "patterns": self.patterns[line_id]}

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("POST", path))
        if self.fail_on and path.endswith(self.fail_on):
            raise imp.ApiError("POST", path, 503, "SERVICE_UNAVAILABLE", "corr-1")
        parts = path.split("/")
        if path == "staff/stops":
            item = {"id": self._id(), "code": body["code"], "name": body["name"], "status": "ACTIVE"}
            self.stops.append(item)
            return item
        if path == "staff/lines":
            item = {"id": self._id(), "code": body["code"], "name": body["name"], "status": "ACTIVE"}
            self.lines.append(item)
            return item
        if path == "staff/holidays":
            item = {"id": self._id(), "serviceDate": body["serviceDate"], "name": body["name"]}
            self.holidays.append(item)
            return item
        if path == "staff/schedules":
            item = {"id": self._id(), "lineId": body["lineId"], "name": body["name"], "status": "DRAFT", "variants": []}
            self.schedules.append(item)
            return item
        schedule = self._schedule(parts[2])
        if parts[-1] == "publish":
            schedule["status"] = "PUBLISHED"
            return schedule
        if parts[-1] == "variants":
            variant = {"id": self._id(), "code": body["code"], "conditionType": body["conditionType"], "trips": []}
            schedule["variants"].append({**variant, "weekdays": body.get("weekdays", [])})
            return variant
        if parts[-1] == "trips":
            variant = next(v for v in schedule["variants"] if v["id"] == parts[4])
            trip = {"id": self._id(), "publicIdentifier": body["publicIdentifier"], "body": body}
            variant["trips"].append(trip)
            return trip
        raise AssertionError(f"unexpected post {path}")

    def writes(self) -> list[tuple[str, str]]:
        return [c for c in self.calls if c[0] != "GET"]


def _run(api: FakeStaffApi, network: Any, *, dry_run: bool = False) -> Any:
    return imp.run_import(api, network, dry_run=dry_run, valid_from="2026-12-11")


# --- NI-05, NI-07, NI-08, NI-10: running the import -----------------------------------------------------------------


@pytest.mark.req("FR-073")  # MET-200 NI-05
@pytest.mark.req("NFR-087")  # MET-200 NI-10
def test_first_run_creates_everything_through_the_staff_api_and_publishes(network: Any) -> None:
    api = FakeStaffApi()
    report = _run(api, network)

    assert report.created == {
        "stops": 4,
        "lines": 2,
        "stopOrders": 4,
        "holidays": 14,
        "schedules": 2,
        "variants": 5,
        "trips": 8,
        "published": 2,
    }
    assert all(s["status"] == "PUBLISHED" for s in api.schedules)
    assert {s["name"] for s in api.schedules} == {"Metro Mondego snapshot 2026-12-11"}
    u1 = next(s for s in api.schedules if s["lineId"] == next(x["id"] for x in api.lines if x["code"] == "U1"))
    assert sorted(v["code"] for v in u1["variants"]) == ["DOM", "DU", "HOL", "SAB"]


@pytest.mark.req("FR-073")  # MET-200 NI-05
def test_trip_bodies_use_the_pattern_stop_ids_from_the_stop_order_response(network: Any) -> None:
    api = FakeStaffApi()
    _run(api, network)

    line_id = next(x["id"] for x in api.lines if x["code"] == "U1")
    pattern = next(p for p in api.patterns[line_id] if p["directionLabel"] == "P-S Alpha - Charlie")
    schedule = next(s for s in api.schedules if s["lineId"] == line_id)
    trip = next(t for v in schedule["variants"] for t in v["trips"] if t["publicIdentifier"] == "u1-DU-0-1")
    assert trip["body"] == {
        "patternId": pattern["id"],
        "publicIdentifier": "u1-DU-0-1",
        "startTime": "05:50:00",
        "stopTimes": [
            {"patternStopId": s["patternStopId"], "arrivalOffsetMinutes": m, "departureOffsetMinutes": m}
            for s, m in zip(pattern["stops"], [0, 1, 3], strict=True)
        ],
    }


@pytest.mark.req("NFR-013")  # MET-200 NI-07
def test_second_run_writes_nothing_and_reports_everything_present(network: Any) -> None:
    api = FakeStaffApi()
    first = _run(api, network)
    api.calls.clear()

    second = _run(api, network)

    assert api.writes() == []
    assert set(second.created.values()) == {0}
    assert second.present == {k: v for k, v in first.created.items() if k != "published"} | {"published": 2}


@pytest.mark.req("NFR-013")  # MET-200 NI-07
def test_a_published_schedule_is_never_modified(network: Any) -> None:
    api = FakeStaffApi()
    _run(api, network)
    for schedule in api.schedules:
        for variant in schedule["variants"]:
            variant["trips"] = variant["trips"][:1]
    api.calls.clear()

    report = _run(api, network)

    assert not [c for c in api.writes() if c[1].startswith("staff/schedules")]
    assert report.notes and "already published" in report.notes[0]


@pytest.mark.req("NFR-013")  # MET-200 NI-07
def test_an_interrupted_run_is_completed_on_the_next_run(network: Any) -> None:
    api = FakeStaffApi()
    api.fail_on = "/trips"
    with pytest.raises(imp.ApiError):
        _run(api, network)
    assert any(s["status"] == "DRAFT" for s in api.schedules)
    api.fail_on = None

    report = _run(api, network)

    assert all(s["status"] == "PUBLISHED" for s in api.schedules)
    assert report.created["trips"] == 8
    assert sum(len(v["trips"]) for s in api.schedules for v in s["variants"]) == 8


@pytest.mark.req("NFR-013")  # MET-200 NI-07
def test_a_stop_order_with_the_same_label_but_other_stops_stops_the_run(network: Any) -> None:
    api = FakeStaffApi()
    _run(api, network)
    line_id = next(x["id"] for x in api.lines if x["code"] == "S1")
    pattern = next(p for p in api.patterns[line_id] if p["directionLabel"] == "P-S Alpha - Bravo")
    swapped = [s["stopId"] for s in pattern["stops"]][::-1]
    for stop, stop_id in zip(pattern["stops"], swapped, strict=True):
        stop["stopId"] = stop_id  # same positions, other stops at them
    api.calls.clear()

    with pytest.raises(imp.ImportFailure, match="S1.*P-S Alpha - Bravo"):
        _run(api, network)
    assert api.writes() == []


@pytest.mark.req("NFR-087")  # MET-200 NI-08
def test_dry_run_only_reads_and_reports_what_it_would_create(network: Any) -> None:
    api = FakeStaffApi()
    report = _run(api, network, dry_run=True)

    assert api.writes() == []
    assert report.dry_run is True
    assert report.created["stops"] == 4 and report.created["trips"] == 8


@pytest.mark.req("NFR-087")  # MET-200 NI-10
def test_report_is_json_with_target_checksums_counts_and_skipped_trips(network: Any, snapshot: Any) -> None:
    report = _run(FakeStaffApi(), network)
    document = json.loads(report.to_json(target="https://dev.example", checksums=snapshot.checksums))

    assert document["target"] == "https://dev.example"
    assert document["dryRun"] is False
    assert set(document["checksums"]) == {"stops.json", "trips-DU.json", "trips-Sab.json", "trips-Dom.json"}
    assert document["created"]["trips"] == 8
    assert document["skipped"] == network.skipped
    assert document["startedAt"].endswith("Z")


# --- NI-09: command line, credentials and no secrets ----------------------------------------------------------------


class _LoggedInFake(FakeStaffApi):
    instances: list[_LoggedInFake] = []

    def __init__(self, base: str, *, timeout: float) -> None:
        super().__init__()
        self.base, self.logins = base, []
        _LoggedInFake.instances.append(self)

    def login(self, email: str, password: str) -> None:
        self.logins.append((email, password))
        self.token = TOKEN


def _main(tmp_path: Path, *extra: str) -> tuple[int, Path]:
    sums = _write_snapshot(tmp_path)
    secret = tmp_path / "password.txt"
    secret.write_text(PASSWORD + "\n", encoding="utf-8")
    report = tmp_path / "out" / "report.json"
    report.parent.mkdir()
    argv = [
        "--base",
        "https://dev.example",
        "--snapshot-dir",
        str(tmp_path),
        "--staff-email",
        "staff@example.invalid",
        "--password-file",
        str(secret),
        "--report",
        str(report),
        "--valid-from",
        "2026-12-11",
        *extra,
    ]
    return imp.main(argv, api_factory=_LoggedInFake, checksums=sums), report


@pytest.mark.req("NFR-054")  # MET-200 NI-09
@pytest.mark.req("NFR-087")  # MET-200 NI-10
def test_cli_signs_in_with_the_password_file_and_never_prints_or_writes_secrets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _LoggedInFake.instances.clear()
    code, report = _main(tmp_path)

    out = capsys.readouterr()
    assert code == 0
    assert _LoggedInFake.instances[-1].logins == [("staff@example.invalid", PASSWORD)]
    written = report.read_text(encoding="utf-8")
    for text in (out.out, out.err, written):
        assert PASSWORD not in text and TOKEN not in text
    assert json.loads(written)["created"]["stops"] == 4


@pytest.mark.req("NFR-087")  # MET-200 NI-08
def test_cli_dry_run_writes_nothing(tmp_path: Path) -> None:
    _LoggedInFake.instances.clear()
    code, report = _main(tmp_path, "--dry-run")
    assert code == 0
    assert _LoggedInFake.instances[-1].writes() == []
    assert json.loads(report.read_text(encoding="utf-8"))["dryRun"] is True


@pytest.mark.req("NFR-087")  # MET-200 NI-10
def test_cli_refuses_to_overwrite_an_existing_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sums = _write_snapshot(tmp_path)
    existing = tmp_path / "report.json"
    existing.write_text("{}", encoding="utf-8")
    argv = ["--base", "https://x", "--snapshot-dir", str(tmp_path), "--staff-email", "a@b.invalid"]
    code = imp.main([*argv, "--report", str(existing)], api_factory=_LoggedInFake, checksums=sums)
    assert code == 2
    assert existing.read_text(encoding="utf-8") == "{}"
    assert "exists" in capsys.readouterr().err


@pytest.mark.req("FR-074")  # MET-200 NI-01
def test_cli_exits_non_zero_without_signing_in_when_the_snapshot_is_wrong(tmp_path: Path) -> None:
    _LoggedInFake.instances.clear()
    _write_snapshot(tmp_path)
    argv = ["--base", "https://x", "--snapshot-dir", str(tmp_path), "--staff-email", "a@b.invalid", "--dry-run"]
    code = imp.main(argv, api_factory=_LoggedInFake)  # the shipped checksums do not match the test files
    assert code == 1
    assert _LoggedInFake.instances == []


# --- NI-09: HTTP client failure handling ----------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    routes: dict[tuple[str, str], Callable[[BaseHTTPRequestHandler], None]] = {}
    seen: list[dict[str, Any]] = []

    def _dispatch(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        _Handler.seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body})
        _Handler.routes[(self.command, self.path.split("?")[0])](self)

    do_GET = do_POST = do_PUT = _dispatch

    def log_message(self, *args: object) -> None:
        return


def _json(status: int, document: Any) -> Callable[[BaseHTTPRequestHandler], None]:
    def respond(handler: BaseHTTPRequestHandler) -> None:
        data = json.dumps(document).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    return respond


def _raw(status: int, data: bytes, *, length: int | None = None) -> Callable[[BaseHTTPRequestHandler], None]:
    def respond(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data) if length is None else length))
        handler.end_headers()
        handler.wfile.write(data)
        handler.wfile.flush()
        handler.close_connection = True

    return respond


@pytest.fixture
def server() -> Iterator[str]:
    _Handler.routes, _Handler.seen = {}, []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


LOGIN = ("POST", "/api/core/v1/auth/login")


def _signed_in(base: str) -> Any:
    _Handler.routes[LOGIN] = _json(200, {"accessToken": TOKEN, "tokenType": "Bearer", "expiresIn": 900})
    api = imp.StaffApi(base, timeout=0.5)
    api.login("staff@example.invalid", PASSWORD)
    return api


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_login_then_requests_carry_the_bearer_token(server: str) -> None:
    api = _signed_in(server)
    _Handler.routes[("GET", "/api/core/v1/staff/lines/x/patterns")] = _json(200, {"patterns": []})

    assert api.get("staff/lines/x/patterns") == {"patterns": []}
    assert json.loads(_Handler.seen[0]["body"]) == {"email": "staff@example.invalid", "password": PASSWORD}
    assert _Handler.seen[1]["headers"]["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_get_all_follows_cursor_pages_on_the_same_host(server: str) -> None:
    api = _signed_in(server)
    _Handler.routes[("GET", "/api/core/v1/staff/stops")] = lambda h: _json(
        200,
        {"next": f"{server}/api/core/v1/staff/stops?cursor=p2", "results": [{"code": "a"}]}
        if "cursor" not in h.path
        else {"next": None, "results": [{"code": "b"}]},
    )(h)

    assert [s["code"] for s in api.get_all("staff/stops")] == ["a", "b"]
    assert "limit=200" in _Handler.seen[1]["path"]


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_a_next_page_on_another_host_is_refused_so_the_token_never_leaves(server: str) -> None:
    api = _signed_in(server)
    page = {"next": "https://elsewhere.example/api/core/v1/staff/stops?cursor=p2", "results": []}
    _Handler.routes[("GET", "/api/core/v1/staff/stops")] = _json(200, page)

    with pytest.raises(imp.ImportFailure, match="another host"):
        api.get_all("staff/stops")


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_an_http_error_names_status_code_and_correlation_id_but_no_secret(server: str) -> None:
    api = _signed_in(server)
    error = {"error": {"code": "INVALID_STOP_REFERENCE", "message": "bad", "correlationId": "corr-42"}}
    _Handler.routes[("POST", "/api/core/v1/staff/stops")] = _json(400, error)

    with pytest.raises(imp.ApiError) as caught:
        api.post("staff/stops", {"code": "x", "name": PASSWORD})

    text = str(caught.value)
    assert (caught.value.status, caught.value.code, caught.value.correlation_id) == (
        400,
        "INVALID_STOP_REFERENCE",
        "corr-42",
    )
    assert "POST" in text and "staff/stops" in text and "corr-42" in text
    assert TOKEN not in text and PASSWORD not in text


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_a_failed_login_is_reported_without_the_password(server: str) -> None:
    _Handler.routes[LOGIN] = _json(401, {"error": {"code": "INVALID_CREDENTIALS", "message": "no"}})
    with pytest.raises(imp.ApiError) as caught:
        imp.StaffApi(server, timeout=0.5).login("staff@example.invalid", PASSWORD)
    assert caught.value.code == "INVALID_CREDENTIALS" and PASSWORD not in str(caught.value)


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_an_error_without_a_json_body_is_still_reported(server: str) -> None:
    api = _signed_in(server)
    _Handler.routes[("POST", "/api/core/v1/staff/lines")] = _raw(502, b"<html>bad gateway</html>")
    with pytest.raises(imp.ApiError) as caught:
        api.post("staff/lines", {})
    assert caught.value.status == 502 and caught.value.code is None


@pytest.mark.req("NFR-054")  # MET-200 NI-09
@pytest.mark.parametrize(
    "respond",
    [
        _raw(200, b"{not json"),
        _raw(200, b'{"partial": ', length=500),
        _raw(200, b'["a list, not an object"]'),
    ],
    ids=["invalid-json", "cut-off-body", "unexpected-shape"],
)
def test_a_malformed_or_cut_off_success_response_stops_the_run(server: str, respond: Any) -> None:
    api = _signed_in(server)
    _Handler.routes[("GET", "/api/core/v1/staff/schedules/s1")] = respond
    with pytest.raises(imp.ImportFailure, match="staff/schedules/s1"):
        api.get("staff/schedules/s1")


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_a_timeout_stops_the_run_with_a_clear_message(server: str) -> None:
    api = _signed_in(server)

    def slow(handler: BaseHTTPRequestHandler) -> None:
        time.sleep(2)
        _json(200, {})(handler)

    _Handler.routes[("GET", "/api/core/v1/staff/schedules/slow")] = slow
    with pytest.raises(imp.ImportFailure, match="timed out|timeout"):
        api.get("staff/schedules/slow")


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_a_refused_connection_stops_the_run_with_a_clear_message() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(imp.ImportFailure, match="127.0.0.1"):
        imp.StaffApi(f"http://127.0.0.1:{port}", timeout=0.5).login("a@b.invalid", PASSWORD)


@pytest.mark.req("NFR-054")  # MET-200 NI-09
def test_a_plain_http_base_other_than_localhost_is_refused() -> None:
    with pytest.raises(imp.ImportFailure, match="https"):
        imp.StaffApi("http://metro-prod.example:8080", timeout=0.5)
