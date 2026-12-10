"""NFR-026 / MET-102: availability probes and the availability calculation for consultation and validation.

The measurement method, its parameters and their status are in docs/decisions/nfr-026-availability-target.md. The
99.5 % monthly target there is a **team proposal, not approved**: this module compares a result with it only for a
complete, sufficiently observed calendar month, and labels every other window as an exercise.

Standard library only, so the probe can run in a bare `python:3.13` container next to the system it watches.

    # probe every 60 s until stopped (or for --duration seconds), appending one JSON line per probe
    python availability.py probe --consultation-url http://127.0.0.1:8001 --validation-url http://127.0.0.1:8000 \
        --validator-id <uuid> --validator-token-file /run/secrets/validator_device_token --out samples.jsonl

    # compute availability per SLI for a window, with declared planned-maintenance windows
    python availability.py report --samples samples.jsonl --start 2027-01-01T00:00:00Z --end 2027-02-01T00:00:00Z \
        --maintenance maintenance.json

The validator token is read from a `*_FILE` path, like every service does; it is never printed or written.
"""

import argparse
import http.client
import json
import math
import sys
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any  # Any: parsed JSON bodies and evidence records
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# Proposed values (decision record, section 3). Not approved by the team or the teaching staff.
PROPOSED_TARGET = 0.995
PROPOSED_INTERVAL_SECONDS = 60
PROPOSED_TIMEOUT_SECONDS = 5.0
PROPOSED_MIN_COVERAGE = 0.95
PROPOSED_MIN_NOTICE = timedelta(hours=24)

SLIS = ("consultation", "validation")
CONSULTATION_PATH = "/api/core/v1/lines?limit=1"
VALIDATION_PATH = "/api/ticketing/v1/validations"
# A ticket id that is never issued (UUIDv5 in its own namespace): every validation probe must be REJECTED with
# UNKNOWN_TICKET, so the probe exercises authentication, the validator lookup, the ticket-row read, the decision and
# the attempt record without spending a journey or emitting TicketValidated.
PROBE_TICKET_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, "metroisjustabus:nfr-026:availability-probe"))


@dataclass(frozen=True)
class Outcome:
    """How one probe is counted: GOOD and BAD count; UNOBSERVED (the probe itself was wrong) does not."""

    counted: bool
    ok: bool
    reason: str


GOOD = "ok"


def classify(sli: str, status: int | None, elapsed_s: float, body: Any, timeout_s: float) -> Outcome:
    """Classify one probe response (decision record, section 3.3)."""
    if status is None:
        return Outcome(True, False, "no_response")  # connection refused/reset or timeout
    if elapsed_s > timeout_s:
        return Outcome(True, False, "too_slow")
    if status == 429 or status >= 500:
        return Outcome(True, False, f"http_{status}")
    if 400 <= status < 500:
        # A rejected probe credential or request is a fault of the probe, not evidence about the service.
        return Outcome(False, False, f"probe_invalid_http_{status}")
    if status != 200 or not isinstance(body, dict):
        return Outcome(True, False, f"unexpected_http_{status}")
    if sli == "consultation":
        return Outcome(True, True, GOOD) if isinstance(body.get("results"), list) else Outcome(True, False, "bad_body")
    if sli == "validation":
        if body.get("result") == "REJECTED" and body.get("reason") == "UNKNOWN_TICKET":
            return Outcome(True, True, GOOD)
        # A wrong decision for a ticket that cannot exist is a failure of the service, never a success.
        return Outcome(True, False, "unexpected_decision")
    raise ValueError(f"unknown SLI {sli!r}")


@dataclass(frozen=True)
class Sample:
    sli: str
    at: datetime
    counted: bool
    ok: bool
    reason: str
    status: int | None = None
    elapsed_ms: int | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "sli": self.sli,
            "at": iso(self.at),
            "counted": self.counted,
            "ok": self.ok,
            "reason": self.reason,
            "status": self.status,
            "elapsed_ms": self.elapsed_ms,
        }

    @classmethod
    def from_json(cls, row: dict[str, Any]) -> "Sample":
        return cls(
            sli=row["sli"],
            at=parse_time(row["at"]),
            counted=bool(row["counted"]),
            ok=bool(row["ok"]),
            reason=str(row["reason"]),
            status=row.get("status"),
            elapsed_ms=row.get("elapsed_ms"),
        )


@dataclass(frozen=True)
class Maintenance:
    """A planned-maintenance window. It is excluded only if declared at least `min_notice` before it starts."""

    start: datetime
    end: datetime
    declared_at: datetime
    slis: tuple[str, ...]
    reason: str

    @classmethod
    def from_json(cls, row: dict[str, Any]) -> "Maintenance":
        slis = tuple(row.get("slis", SLIS))
        unknown = set(slis) - set(SLIS)
        if unknown:
            raise ValueError(f"unknown SLI in maintenance window: {sorted(unknown)}")
        window = cls(
            start=parse_time(row["start"]),
            end=parse_time(row["end"]),
            declared_at=parse_time(row["declared_at"]),
            slis=slis,
            reason=str(row.get("reason", "")),
        )
        if window.end <= window.start:
            raise ValueError("maintenance window must end after it starts")
        return window

    def planned(self, min_notice: timedelta) -> bool:
        return self.start - self.declared_at >= min_notice


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp without a time zone: {value!r}")
    return parsed.astimezone(UTC)


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def is_calendar_month(start: datetime, end: datetime) -> bool:
    """True for [first instant of a UTC month, first instant of the next month)."""
    if start != start.replace(day=1, hour=0, minute=0, second=0, microsecond=0):
        return False
    following = (
        start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    )
    return end == following


def compute(
    samples: Iterable[Sample],
    *,
    sli: str,
    start: datetime,
    end: datetime,
    interval_s: int = PROPOSED_INTERVAL_SECONDS,
    maintenance: Sequence[Maintenance] = (),
    min_notice: timedelta = PROPOSED_MIN_NOTICE,
    min_coverage: float = PROPOSED_MIN_COVERAGE,
    target: float = PROPOSED_TARGET,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Availability of one SLI over [start, end), time-sliced into probe slots (decision record, section 3.2).

    Slot i is [start + i*interval, start + (i+1)*interval). A slot whose start lies in a planned window for this SLI
    is excluded from numerator and denominator. Otherwise it is GOOD when every counted probe in it succeeded, BAD
    when any counted probe failed, UNOBSERVED when it holds no counted probe. Availability = GOOD / (GOOD + BAD).
    Coverage = (GOOD + BAD) / eligible slots, where eligible = all slots - excluded.
    """
    if sli not in SLIS:
        raise ValueError(f"unknown SLI {sli!r}")
    if end <= start or interval_s <= 0:
        raise ValueError("need end > start and a positive interval")
    now = now or datetime.now(UTC)
    slots = math.floor((end - start).total_seconds() / interval_s)
    step = timedelta(seconds=interval_s)
    planned = [w for w in maintenance if sli in w.slis and w.planned(min_notice)]
    unplanned = [w for w in maintenance if sli in w.slis and not w.planned(min_notice)]

    outcome: dict[int, bool] = {}  # slot -> all counted probes ok
    for sample in samples:
        if sample.sli != sli or not sample.counted or not (start <= sample.at < start + step * slots):
            continue
        slot = int((sample.at - start).total_seconds() // interval_s)
        outcome[slot] = outcome.get(slot, True) and sample.ok

    good = bad = unobserved = excluded = 0
    bad_slots: list[int] = []
    for slot in range(slots):
        slot_start = start + step * slot
        if any(w.start <= slot_start < w.end for w in planned):
            excluded += 1
        elif slot not in outcome:
            unobserved += 1
        elif outcome[slot]:
            good += 1
        else:
            bad += 1
            bad_slots.append(slot)

    measured = good + bad
    eligible = slots - excluded
    availability = good / measured if measured else None
    coverage = measured / eligible if eligible else None
    monthly = is_calendar_month(start, end)
    if not monthly:
        kind, verdict = "exercise", "not_assessed"
    elif end > now:
        kind, verdict = "monthly", "incomplete_month"
    elif coverage is None or coverage < min_coverage:
        kind, verdict = "monthly", "insufficient_coverage"
    else:
        kind = "monthly"
        verdict = (
            "meets_proposed_target" if availability is not None and availability >= target else "below_proposed_target"
        )

    return {
        "sli": sli,
        "kind": kind,
        "verdict": verdict,
        "window": {"start": iso(start), "end": iso(end)},
        "interval_seconds": interval_s,
        "slots": {"total": slots, "good": good, "bad": bad, "unobserved": unobserved, "excluded_maintenance": excluded},
        "availability": availability,
        "coverage": coverage,
        "downtime_seconds": bad * interval_s,
        "excluded_seconds": excluded * interval_s,
        "bad_periods": _periods(bad_slots, start, step),
        "maintenance_not_excluded": [
            {"start": iso(w.start), "end": iso(w.end), "declared_at": iso(w.declared_at), "reason": w.reason}
            for w in unplanned
        ],
        "proposed_target": target,
        "target_status": "proposed, not approved",
    }


def _periods(slots: list[int], start: datetime, step: timedelta) -> list[dict[str, str]]:
    periods: list[list[int]] = []
    for slot in slots:
        if periods and periods[-1][1] == slot - 1:
            periods[-1][1] = slot
        else:
            periods.append([slot, slot])
    return [{"start": iso(start + step * a), "end": iso(start + step * (b + 1))} for a, b in periods]


# --- probing ---------------------------------------------------------------------------------------------------------


def _call(request: Request, timeout_s: float) -> tuple[int | None, float, Any]:
    t0 = time.monotonic()
    try:
        with urlopen(request, timeout=timeout_s) as response:  # noqa: S310 - operator-supplied http(s) base URL
            raw, status = response.read(), response.status
    except HTTPError as error:
        status = error.code
        try:
            raw = error.read()
        except (OSError, http.client.HTTPException):  # cut-off error body: the status line is still the answer
            raw = b""
    except (URLError, OSError, http.client.HTTPException):  # no usable answer, e.g. BadStatusLine, IncompleteRead
        return None, time.monotonic() - t0, None
    elapsed = time.monotonic() - t0
    try:
        return status, elapsed, json.loads(raw) if raw else None
    except ValueError:
        return status, elapsed, None


def probe_consultation(base_url: str, timeout_s: float) -> Sample:
    at = datetime.now(UTC)
    request = Request(base_url.rstrip("/") + CONSULTATION_PATH, method="GET")
    request.add_header("X-Correlation-Id", f"nfr026-probe-{uuid.uuid4()}")
    status, elapsed, body = _call(request, timeout_s)
    outcome = classify("consultation", status, elapsed, body, timeout_s)
    return Sample("consultation", at, outcome.counted, outcome.ok, outcome.reason, status, round(elapsed * 1000))


def probe_validation(base_url: str, validator_id: str, token: str, timeout_s: float) -> Sample:
    at = datetime.now(UTC)
    body = json.dumps({"ticketId": PROBE_TICKET_ID, "validatorId": validator_id, "usedAt": iso(at)}).encode()
    request = Request(base_url.rstrip("/") + VALIDATION_PATH, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("X-Correlation-Id", f"nfr026-probe-{uuid.uuid4()}")
    status, elapsed, data = _call(request, timeout_s)
    outcome = classify("validation", status, elapsed, data, timeout_s)
    return Sample("validation", at, outcome.counted, outcome.ok, outcome.reason, status, round(elapsed * 1000))


def run_probes(args: argparse.Namespace) -> int:
    token = Path(args.validator_token_file).read_text(encoding="utf-8").strip()
    deadline = time.monotonic() + args.duration if args.duration else math.inf
    next_tick = time.monotonic()
    with Path(args.out).open("a", encoding="utf-8") as out:
        while next_tick < deadline:
            for sample in (
                probe_consultation(args.consultation_url, args.timeout),
                probe_validation(args.validation_url, args.validator_id, token, args.timeout),
            ):
                out.write(json.dumps(sample.to_json()) + "\n")
            out.flush()
            next_tick += args.interval
            time.sleep(max(0.0, next_tick - time.monotonic()))
    return 0


def load_samples(path: Path) -> list[Sample]:
    return [Sample.from_json(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load_maintenance(path: Path | None) -> list[Maintenance]:
    if path is None:
        return []
    return [Maintenance.from_json(row) for row in json.loads(path.read_text(encoding="utf-8"))]


def run_report(args: argparse.Namespace) -> int:
    samples = load_samples(Path(args.samples))
    maintenance = load_maintenance(Path(args.maintenance) if args.maintenance else None)
    report = {
        sli: compute(
            samples,
            sli=sli,
            start=parse_time(args.start),
            end=parse_time(args.end),
            interval_s=args.interval,
            maintenance=maintenance,
            min_notice=timedelta(seconds=args.min_notice),
        )
        for sli in SLIS
    }
    print(json.dumps(report, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    probe = sub.add_parser("probe", help="probe both SLIs every --interval seconds and append JSON lines")
    probe.add_argument("--consultation-url", required=True, help="base URL that serves /api/core/v1/")
    probe.add_argument("--validation-url", required=True, help="base URL that serves /api/ticketing/v1/")
    probe.add_argument("--validator-id", required=True, help="the dedicated probe validator (decision record 3.1)")
    probe.add_argument("--validator-token-file", required=True)
    probe.add_argument("--interval", type=float, default=PROPOSED_INTERVAL_SECONDS)
    probe.add_argument("--timeout", type=float, default=PROPOSED_TIMEOUT_SECONDS)
    probe.add_argument("--duration", type=float, default=0, help="seconds; 0 = until stopped")
    probe.add_argument("--out", required=True)
    report = sub.add_parser("report", help="compute availability per SLI for [--start, --end)")
    report.add_argument("--samples", required=True)
    report.add_argument("--start", required=True)
    report.add_argument("--end", required=True)
    report.add_argument("--interval", type=int, default=PROPOSED_INTERVAL_SECONDS)
    report.add_argument("--maintenance", help="JSON list of {start, end, declared_at, slis, reason}")
    report.add_argument("--min-notice", type=int, default=int(PROPOSED_MIN_NOTICE.total_seconds()), help="seconds")
    args = parser.parse_args(argv)
    return run_probes(args) if args.command == "probe" else run_report(args)


if __name__ == "__main__":
    sys.exit(main())
