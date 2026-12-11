#!/usr/bin/env python3
"""MET-200: import the borrowed Metro Mondego network snapshot through the core staff API.

The data comes from the public Metro Mondego trip planner and is used under
docs/decisions/met-200-external-network-data.md: credited, never fetched live, raw files kept out of this repository,
removed on request. The spec is .ai/sdd/specs/network-import/ (NI-01 to NI-13).

    python3 scripts/data/import_network.py --base https://<host> --snapshot-dir <dir> \\
        --staff-email <email> [--password-file <path>] [--ca-file <pem> | --insecure] --dry-run --report <new.json>

Every change goes through the staff API, so it is validated, audited and emits its events like a staff edit.
A rerun creates nothing new; a published schedule is never modified. Exit 0 done, 1 stopped, 2 usage error.
Standard library only, Python 3.10 or newer.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import http.client
import json
import re
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any  # Any: parsed JSON documents

SNAPSHOT_SHA256 = {
    "stops.json": "5a83410092aa304156fd5af0af46e4ca5791190bac14802d12c39fcf2377006e",
    "trips-DU.json": "54da021ed0e832e3594e41f46475eee9912425ee3d757a138607ffe14f10caf1",
    "trips-Sab.json": "14dcbd572b69af5c1faf741e79e7d16173ce37f54af3391aa4da41064845c73c",
    "trips-Dom.json": "123fa341ec3564f8c2c57550ca9b8f9072f01b322647f16446e7b766fd8dd331",
}
# file, its dayType, variant code(s) its trips go to (D-5: Sunday trips also run on public holidays)
DAY_FILES = (
    ("trips-DU.json", "DU", ("DU",)),
    ("trips-Sab.json", "Sab", ("SAB",)),
    ("trips-Dom.json", "Dom", ("DOM", "HOL")),
)
SCHEDULE_NAME = "Metro Mondego snapshot 2026-12-11"
API_PREFIX = "/api/core/v1/"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
TIME_RE = re.compile(r"^(\d{2}):([0-5]\d):([0-5]\d)$")
REQUIRED_TRIP_FIELDS = ("id", "line", "dayType", "direction", "stops")
KINDS = ("stops", "lines", "stopOrders", "holidays", "schedules", "variants", "trips", "published")


@dataclass(frozen=True)
class Variant:
    code: str
    name: str
    condition_type: str
    weekdays: list[int]


VARIANTS = (
    Variant("DU", "Weekdays (Monday to Friday)", "WEEKLY", [1, 2, 3, 4, 5]),
    Variant("SAB", "Saturdays", "WEEKLY", [6]),
    Variant("DOM", "Sundays", "WEEKLY", [7]),
    Variant("HOL", "Public holidays", "HOLIDAY", []),
)
# D-5: Portugal's national public holidays from 2026-12-11 to 2027-12-31, and Coimbra's municipal holiday.
HOLIDAYS = (
    ("2026-12-25", "Christmas Day"),
    ("2027-01-01", "New Year's Day"),
    ("2027-03-26", "Good Friday"),
    ("2027-04-25", "Freedom Day"),
    ("2027-05-01", "Labour Day"),
    ("2027-05-27", "Corpus Christi"),
    ("2027-06-10", "Portugal Day"),
    ("2027-07-04", "Coimbra municipal holiday (Rainha Santa Isabel)"),
    ("2027-08-15", "Assumption Day"),
    ("2027-10-05", "Republic Day"),
    ("2027-11-01", "All Saints' Day"),
    ("2027-12-01", "Restoration of Independence"),
    ("2027-12-08", "Immaculate Conception"),
    ("2027-12-25", "Christmas Day"),
)


class ImportFailure(Exception):
    """The import stopped; the message is safe to print (no secrets, no request bodies)."""


class SnapshotError(ImportFailure):
    """A snapshot file is missing, differs from the recorded checksum, or its content is invalid."""


class ApiError(ImportFailure):
    """The staff API answered with an HTTP error."""

    def __init__(self, method: str, path: str, status: int, code: str | None, correlation_id: str | None) -> None:
        self.method, self.path, self.status = method, path, status
        self.code, self.correlation_id = code, correlation_id
        detail = f" {code}" if code else ""
        corr = f" (correlation id {correlation_id})" if correlation_id else ""
        super().__init__(f"{method} {path} failed: HTTP {status}{detail}{corr}")


# --- snapshot (NI-01, NI-02) -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceTrip:
    id: str
    line: str
    direction: str
    file: str
    variants: tuple[str, ...]
    stops: list[tuple[str, str, int]]  # (stop name, time as given, seconds after the service day's midnight)


@dataclass
class Snapshot:
    stops: list[tuple[str, str]]  # (code, name)
    trips: list[SourceTrip]
    checksums: dict[str, str]


def _read_checked(directory: Path, name: str, expected: str) -> Any:
    path = directory / name
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise SnapshotError(f"{name}: cannot read {path} ({exc.strerror or type(exc).__name__})") from None
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise SnapshotError(f"{name}: checksum {actual} differs from the recorded {expected}")
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise SnapshotError(f"{name}: not valid JSON") from None


def _seconds(value: object) -> int | None:
    match = TIME_RE.match(value) if isinstance(value, str) else None
    if not match:
        return None
    hours, minutes, seconds = (int(part) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def _parse_stops(document: Any) -> list[tuple[str, str]]:
    if not isinstance(document, list):
        raise SnapshotError("stops.json: expected a list of stops")
    stops = []
    for index, item in enumerate(document):
        for key in ("code", "name"):
            if not isinstance(item, dict) or not isinstance(item.get(key), str) or not item[key].strip():
                raise SnapshotError(f"stops.json: stop {index} has no {key}")
        stops.append((item["code"], item["name"]))
    return stops


def _parse_trip(item: Any, name: str, day_type: str, variants: tuple[str, ...], known: set[str]) -> SourceTrip:
    trip_id = item.get("id", "?") if isinstance(item, dict) else "?"
    where = f"{name}: trip {trip_id}"
    for key in REQUIRED_TRIP_FIELDS:
        if not isinstance(item, dict) or item.get(key) in (None, "", []):
            raise SnapshotError(f"{where}: missing {key}")
    if item["dayType"] != day_type:
        raise SnapshotError(f"{where}: dayType {item['dayType']!r}, expected {day_type!r}")
    stops: list[tuple[str, str, int]] = []
    for stop in item["stops"]:
        stop_name = stop.get("name") if isinstance(stop, dict) else None
        at = _seconds(stop.get("time")) if isinstance(stop, dict) else None
        if stop_name not in known:
            raise SnapshotError(f"{where}: unknown stop {stop_name!r}")
        if at is None:
            raise SnapshotError(f"{where}: bad time {stop.get('time')!r} at {stop_name}")
        if stops and at < stops[-1][2]:
            raise SnapshotError(f"{where}: time goes back at {stop_name}")
        stops.append((stop_name, stop["time"], at))
    return SourceTrip(str(trip_id), str(item["line"]), str(item["direction"]), name, variants, stops)


def load_snapshot(directory: Path, *, checksums: dict[str, str] = SNAPSHOT_SHA256) -> Snapshot:
    """Check every file against its recorded checksum, then its content. Nothing is sent before this passes."""
    documents = {name: _read_checked(directory, name, digest) for name, digest in checksums.items()}
    stops = _parse_stops(documents["stops.json"])
    known = {stop_name for _, stop_name in stops}
    trips: list[SourceTrip] = []
    for name, day_type, variants in DAY_FILES:
        document = documents[name]
        if not isinstance(document, list):
            raise SnapshotError(f"{name}: expected a list of trips")
        seen: set[str] = set()
        for item in document:
            trip = _parse_trip(item, name, day_type, variants, known)
            if trip.id in seen:
                raise SnapshotError(f"{name}: trip {trip.id}: duplicate id")
            seen.add(trip.id)
            trips.append(trip)
    return Snapshot(stops, trips, dict(checksums))


# --- mapping (NI-03 to NI-06) ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class NetStop:
    code: str
    name: str


@dataclass(frozen=True)
class NetLine:
    code: str
    name: str


@dataclass(frozen=True)
class StopOrder:
    line: str
    label: str
    stop_codes: list[str]


@dataclass(frozen=True)
class NetTrip:
    public_id: str
    line: str
    label: str
    variant: str
    start_time: str
    offsets: list[int]


@dataclass
class Network:
    stops: list[NetStop]
    lines: list[NetLine]
    stop_orders: list[StopOrder]
    trips: list[NetTrip]
    skipped: list[dict[str, str]]


def _offsets(stops: list[tuple[str, str, int]]) -> list[int]:
    """Whole minutes from the first stop, rounded half up (D-3)."""
    first = stops[0][2]
    return [(at - first + 30) // 60 for _, _, at in stops]


def _label(trip: SourceTrip) -> str:
    """`<direction> <first stop> - <last stop>`: short runs share a direction and one end, never both ends."""
    return f"{trip.direction} {trip.stops[0][0]} - {trip.stops[-1][0]}"


def _stop_orders(trips: Iterable[SourceTrip], code_of: dict[str, str]) -> dict[tuple[str, str], list[str]]:
    orders: dict[tuple[str, str], list[str]] = {}
    for trip in trips:
        key = (trip.line, _label(trip))
        codes = [code_of[stop_name] for stop_name, _, _ in trip.stops]
        if orders.setdefault(key, codes) != codes:
            raise SnapshotError(f"{trip.file}: trip {trip.id}: another stop sequence already uses label {key[1]!r}")
    return orders


def _line_names(orders: dict[tuple[str, str], list[str]], name_of: dict[str, str]) -> list[NetLine]:
    longest: dict[str, list[str]] = {}
    for (line, _), codes in orders.items():
        if len(codes) > len(longest.get(line, [])):
            longest[line] = codes
    return [NetLine(line, f"{line} {name_of[codes[0]]} - {name_of[codes[-1]]}") for line, codes in longest.items()]


def build_network(snapshot: Snapshot) -> Network:
    """Map the snapshot onto stops, lines, stop orders and trips; trips starting at or after 24:00 are skipped (D-4)."""
    code_of = {stop_name: code for code, stop_name in snapshot.stops}
    name_of = {code: stop_name for code, stop_name in snapshot.stops}
    kept, skipped = [], []
    for trip in snapshot.trips:
        if trip.stops[0][2] >= 24 * 3600:
            skipped.append({"trip": trip.id, "file": trip.file, "reason": "starts at or after 24:00"})
        else:
            kept.append(trip)
    orders = _stop_orders(kept, code_of)
    trips = [
        NetTrip(trip.id, trip.line, _label(trip), variant, trip.stops[0][1], _offsets(trip.stops))
        for variant in (v.code for v in VARIANTS)
        for trip in kept
        if variant in trip.variants
    ]
    return Network(
        stops=[NetStop(code, stop_name) for code, stop_name in snapshot.stops],
        lines=_line_names(orders, name_of),
        stop_orders=[StopOrder(line, label, codes) for (line, label), codes in orders.items()],
        trips=trips,
        skipped=skipped,
    )


# --- staff API client (NI-09) ------------------------------------------------------------------------------------------


def _error_fields(raw: bytes) -> tuple[str | None, str | None]:
    try:
        error = json.loads(raw.decode("utf-8")).get("error", {})
        return error.get("code"), error.get("correlationId")
    except (UnicodeDecodeError, ValueError, AttributeError):
        return None, None


class StaffApi:
    """Minimal JSON client for the core staff API. The token stays in memory and is never printed."""

    def __init__(self, base: str, *, timeout: float = 30.0, ca_file: str | None = None, insecure: bool = False):
        parsed = urllib.parse.urlsplit(base.rstrip("/"))
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise ImportFailure(f"--base must be an https:// address, got {base!r}")
        if parsed.scheme == "http" and parsed.hostname not in LOCAL_HOSTS:
            raise ImportFailure(f"refusing plain http to {parsed.hostname}: use https so the password is encrypted")
        self._origin = (parsed.scheme, parsed.netloc)
        self._base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        self._timeout = timeout
        self._context = ssl.create_default_context(cafile=ca_file) if parsed.scheme == "https" else None
        if insecure and self._context is not None:
            self._context.check_hostname = False
            self._context.verify_mode = ssl.CERT_NONE
        self.token: str | None = None

    def login(self, email: str, password: str) -> None:
        document = self._json("POST", "auth/login", {"email": email, "password": password})
        token = document.get("accessToken")
        if not isinstance(token, str) or not token:
            raise ImportFailure("POST auth/login: no access token in the response")
        self.token = token

    def get(self, path: str) -> dict[str, Any]:
        return self._json("GET", path)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._json("POST", path, body)

    def put(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._json("PUT", path, body)

    def get_all(self, path: str, params: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """Every item of a cursor-paginated list; a next page on another host is refused."""
        query = urllib.parse.urlencode({**(params or {}), "limit": "200"})
        url, items = f"{self._base}{API_PREFIX}{path}?{query}", []
        while url:
            document = self._json("GET", path, url=url)
            results = document.get("results")
            if not isinstance(results, list):
                raise ImportFailure(f"GET {path}: unexpected response shape")
            items.extend(results)
            url = document.get("next") or ""
            if url:
                parsed = urllib.parse.urlsplit(url)
                if (parsed.scheme, parsed.netloc) != self._origin:
                    raise ImportFailure(f"GET {path}: next page is on another host; refusing to send the token")
        return items

    def _json(self, method: str, path: str, body: dict[str, Any] | None = None, *, url: str = "") -> dict[str, Any]:
        raw = self._send(method, path, body, url or f"{self._base}{API_PREFIX}{path}")
        try:
            document = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, ValueError):
            raise ImportFailure(f"{method} {path}: response is not valid JSON") from None
        if not isinstance(document, dict):
            raise ImportFailure(f"{method} {path}: unexpected response shape")
        return document

    def _send(self, method: str, path: str, body: dict[str, Any] | None, url: str) -> bytes:
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self._timeout, context=self._context) as response:  # noqa: S310
                return response.read()
        except urllib.error.HTTPError as exc:
            raise ApiError(method, path, exc.code, *_error_fields(_read_error_body(exc))) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ImportFailure(f"{method} {path}: timed out after {self._timeout:g} s") from None
            raise ImportFailure(f"{method} {path}: cannot reach {self._origin[1]}: {exc.reason}") from None
        except (TimeoutError, socket.timeout):
            raise ImportFailure(f"{method} {path}: timed out after {self._timeout:g} s") from None
        except (http.client.HTTPException, OSError) as exc:
            raise ImportFailure(f"{method} {path}: connection failed ({type(exc).__name__})") from None


def _read_error_body(exc: urllib.error.HTTPError) -> bytes:
    try:
        return exc.read()
    except (http.client.HTTPException, OSError):
        return b""


# --- import (NI-05, NI-07, NI-08, NI-10) -------------------------------------------------------------------------------


@dataclass
class Report:
    dry_run: bool
    skipped: list[dict[str, str]]
    created: dict[str, int] = field(default_factory=lambda: dict.fromkeys(KINDS, 0))
    present: dict[str, int] = field(default_factory=lambda: dict.fromkeys(KINDS, 0))
    notes: list[str] = field(default_factory=list)
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))

    def to_json(self, *, target: str, checksums: dict[str, str]) -> str:
        document = {
            "target": target,
            "startedAt": self.started_at,
            "dryRun": self.dry_run,
            "checksums": checksums,
            "created": self.created,
            "present": self.present,
            "skipped": self.skipped,
            "notes": self.notes,
        }
        return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


@dataclass
class _Pattern:
    id: str
    pattern_stop_ids: list[str]


class _Importer:
    """Creates what is missing, in dependency order. In a dry run it only reads and counts."""

    def __init__(self, api: Any, network: Network, *, dry_run: bool, valid_from: str) -> None:
        self.api, self.network, self.dry_run, self.valid_from = api, network, dry_run, valid_from
        self.report = Report(dry_run=dry_run, skipped=list(network.skipped))
        self.stop_ids: dict[str, str] = {}
        self.line_ids: dict[str, str] = {}
        self.patterns: dict[tuple[str, str], _Pattern] = {}

    def _count(self, kind: str, created: bool, n: int = 1) -> None:
        (self.report.created if created else self.report.present)[kind] += n

    def _create(self, kind: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
        self._count(kind, True)
        if self.dry_run:
            return {"id": f"dry-run:{kind}:{self.report.created[kind]}"}
        return self.api.post(path, body)

    @staticmethod
    def _planned(identifier: str) -> bool:
        return identifier.startswith("dry-run:")

    def _by_code(self, kind: str, path: str, wanted: Iterable[NetStop | NetLine]) -> dict[str, str]:
        existing = {item["code"]: item for item in self.api.get_all(path)}
        ids = {}
        for entity in wanted:
            found = existing.get(entity.code)
            if found and found.get("status", "ACTIVE") != "ACTIVE":
                raise ImportFailure(f"{kind[:-1]} {entity.code} exists but is {found['status']}; not reactivating it")
            if found:
                self._count(kind, False)
                ids[entity.code] = found["id"]
            else:
                ids[entity.code] = self._create(kind, path, {"code": entity.code, "name": entity.name})["id"]
        return ids

    def _existing_patterns(self) -> dict[tuple[str, str], dict[str, Any]]:
        existing = {}
        for line, line_id in self.line_ids.items():
            if not self._planned(line_id):
                for pattern in self.api.get(f"staff/lines/{line_id}/patterns").get("patterns", []):
                    existing[(line, pattern["directionLabel"])] = pattern
        return existing

    @staticmethod
    def _as_pattern(pattern: dict[str, Any]) -> _Pattern:
        stops = sorted(pattern["stops"], key=lambda s: s["position"])
        return _Pattern(pattern["id"], [s["patternStopId"] for s in stops])

    def _stop_orders(self) -> None:
        existing = self._existing_patterns()
        for order in self.network.stop_orders:  # check every existing one before writing any
            found = existing.get((order.line, order.label))
            wanted = [self.stop_ids[c] for c in order.stop_codes]
            if found and [s["stopId"] for s in sorted(found["stops"], key=lambda s: s["position"])] != wanted:
                raise ImportFailure(f"line {order.line}: stop order {order.label!r} differs from the snapshot")
        for order in self.network.stop_orders:
            key = (order.line, order.label)
            if key in existing:
                self._count("stopOrders", False)
                self.patterns[key] = self._as_pattern(existing[key])
                continue
            self._count("stopOrders", True)
            body = {"directionLabel": order.label, "stopIds": [self.stop_ids[c] for c in order.stop_codes]}
            if self.dry_run:
                self.patterns[key] = _Pattern(f"dry-run:{order.label}", [f"dry-run:{c}" for c in order.stop_codes])
                continue
            response = self.api.put(f"staff/lines/{self.line_ids[order.line]}/patterns", body)
            pattern = next(p for p in response["patterns"] if p["directionLabel"] == order.label)
            self.patterns[key] = self._as_pattern(pattern)

    def _holidays(self) -> None:
        existing = {item["serviceDate"] for item in self.api.get_all("staff/holidays")}
        for service_date, name in HOLIDAYS:
            if service_date in existing:
                self._count("holidays", False)
            else:
                self._create("holidays", "staff/holidays", {"serviceDate": service_date, "name": name})

    def _schedules(self) -> None:
        for line in self.network.lines:
            trips = [t for t in self.network.trips if t.line == line.code]
            if trips:
                self._schedule(line.code, trips)

    def _schedule(self, line: str, trips: list[NetTrip]) -> None:
        line_id = self.line_ids[line]
        found = None
        if not self._planned(line_id):
            found = next((s for s in self.api.get_all("staff/schedules", {"lineId": line_id})
                          if s.get("name") == SCHEDULE_NAME and s.get("status") != "RETIRED"), None)  # fmt: skip
        if found is None:
            body = {"lineId": line_id, "name": SCHEDULE_NAME, "validFrom": self.valid_from}
            schedule = {**self._create("schedules", "staff/schedules", body), "status": "DRAFT", "variants": []}
        else:
            self._count("schedules", False)
            schedule = self.api.get(f"staff/schedules/{found['id']}")
        variants = {v["code"]: v for v in schedule.get("variants", [])}
        trip_ids = {
            (v["code"], t["publicIdentifier"]) for v in schedule.get("variants", []) for t in v.get("trips", [])
        }
        if schedule.get("status") == "PUBLISHED":
            self._count("published", False)
            self._count_published(line, trips, variants, trip_ids)
            return
        for variant in VARIANTS:
            wanted = [t for t in trips if t.variant == variant.code]
            if wanted:
                variant_id = self._variant(schedule["id"], variant, variants)
                self._trips(schedule["id"], variant_id, variant.code, wanted, trip_ids)
        self._create("published", f"staff/schedules/{schedule['id']}/publish", {})

    def _count_published(self, line: str, trips: list[NetTrip], variants: dict[str, Any], trip_ids: set[Any]) -> None:
        wanted_variants = {t.variant for t in trips}
        self._count("variants", False, len(wanted_variants & set(variants)))
        present = sum((t.variant, t.public_id) in trip_ids for t in trips)
        self._count("trips", False, present)
        if present < len(trips) or not wanted_variants <= set(variants):
            self.report.notes.append(
                f"line {line}: schedule {SCHEDULE_NAME!r} is already published; {len(trips) - present} snapshot "
                "trips are not in it and it was not modified"
            )

    def _variant(self, schedule_id: str, variant: Variant, existing: dict[str, Any]) -> str:
        if variant.code in existing:
            self._count("variants", False)
            return existing[variant.code]["id"]
        body: dict[str, Any] = {"code": variant.code, "name": variant.name, "conditionType": variant.condition_type}
        if variant.weekdays:
            body["weekdays"] = variant.weekdays
        return self._create("variants", f"staff/schedules/{schedule_id}/variants", body)["id"]

    def _trips(self, schedule_id: str, variant_id: str, code: str, trips: list[NetTrip], existing: set[Any]) -> None:
        for trip in trips:
            if (code, trip.public_id) in existing:
                self._count("trips", False)
                continue
            pattern = self.patterns[(trip.line, trip.label)]
            stop_times = [
                {"patternStopId": ps_id, "arrivalOffsetMinutes": minutes, "departureOffsetMinutes": minutes}
                for ps_id, minutes in zip(pattern.pattern_stop_ids, trip.offsets, strict=True)
            ]
            body = {
                "patternId": pattern.id,
                "publicIdentifier": trip.public_id,
                "startTime": trip.start_time,
                "stopTimes": stop_times,
            }
            self._create("trips", f"staff/schedules/{schedule_id}/variants/{variant_id}/trips", body)

    def run(self) -> Report:
        self.stop_ids = self._by_code("stops", "staff/stops", self.network.stops)
        self.line_ids = self._by_code("lines", "staff/lines", self.network.lines)
        self._stop_orders()
        self._holidays()
        self._schedules()
        return self.report


def run_import(api: Any, network: Network, *, dry_run: bool, valid_from: str) -> Report:
    """Create through the staff API whatever the network has and the target lacks (NI-05, NI-07, NI-08)."""
    return _Importer(api, network, dry_run=dry_run, valid_from=valid_from).run()


# --- command line ------------------------------------------------------------------------------------------------------


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", required=True, help="https:// address of the web ingress or core-backend")
    parser.add_argument("--snapshot-dir", required=True, type=Path, help="folder with the four snapshot files")
    parser.add_argument("--staff-email", required=True)
    parser.add_argument("--password-file", type=Path, help="file holding the staff password (else: prompt)")
    parser.add_argument("--report", type=Path, help="new JSON report file (never overwritten)")
    parser.add_argument("--dry-run", action="store_true", help="only read; print what would be created")
    parser.add_argument("--valid-from", default=date.today().isoformat(), help="schedule validFrom (YYYY-MM-DD)")
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds per request")
    tls = parser.add_mutually_exclusive_group()
    tls.add_argument("--ca-file", help="PEM certificate to verify the server with (self-signed hosts)")
    tls.add_argument("--insecure", action="store_true", help="do not verify the TLS certificate")
    return parser.parse_args(argv)


def _password(path: Path | None) -> str:
    if path is None:
        return getpass.getpass("Staff password: ")
    try:
        return path.read_text(encoding="utf-8").rstrip("\r\n")
    except OSError as exc:
        raise ImportFailure(f"cannot read the password file ({exc.strerror or type(exc).__name__})") from None


def _summary(report: Report) -> str:
    verb = "would create" if report.dry_run else "created"
    lines = [
        f"{verb}: " + ", ".join(f"{kind} {report.created[kind]}" for kind in KINDS),
        "already present: " + ", ".join(f"{kind} {report.present[kind]}" for kind in KINDS),
        f"skipped trips: {len(report.skipped)}"
        + "".join(f"\n  {s['trip']} ({s['file']}): {s['reason']}" for s in report.skipped),
    ]
    return "\n".join([*lines, *report.notes])


def main(
    argv: list[str] | None = None,
    *,
    api_factory: Callable[..., Any] = StaffApi,
    checksums: dict[str, str] = SNAPSHOT_SHA256,
) -> int:
    args = _arguments(argv)
    if args.report and args.report.exists():
        print(f"report file exists, not overwriting: {args.report}", file=sys.stderr)
        return 2
    try:
        snapshot = load_snapshot(args.snapshot_dir, checksums=checksums)
        network = build_network(snapshot)
        tls = {"ca_file": args.ca_file} if args.ca_file else {"insecure": True} if args.insecure else {}
        api = api_factory(args.base, timeout=args.timeout, **tls)
        api.login(args.staff_email, _password(args.password_file))
        report = run_import(api, network, dry_run=args.dry_run, valid_from=args.valid_from)
    except ImportFailure as exc:
        print(f"import stopped: {exc}", file=sys.stderr)
        return 1
    print(_summary(report))
    if args.report:
        with args.report.open("x", encoding="utf-8") as handle:
            handle.write(report.to_json(target=args.base, checksums=snapshot.checksums))
    return 0


if __name__ == "__main__":
    sys.exit(main())
