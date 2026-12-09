"""A-10 configuration consistency only: no load, credentials or performance pass criteria."""

import json
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "docs/benchmarks/a10-profile.json"
pytestmark = [pytest.mark.req(req) for req in ("NFR-040", "NFR-041", "NFR-042", "NFR-043")]


def profile():
    return json.loads(PROFILE.read_text(encoding="utf-8"), parse_float=Fraction)


def test_approval_scope_does_not_enable_acceptance_thresholds():
    p = profile()
    assert p["approval"]["status"] == "approved_dataset_and_offered_load_only"
    assert p["acceptance"]["status"] == "unresolved"
    assert all(value is None for key, value in p["acceptance"].items() if key != "status")
    assert (ROOT / p["decision"]).is_file()
    assert p["infrastructure"]["vm_cpu"] == p["infrastructure"]["vm_ram"] == "unknown"


def test_shared_stop_graph_has_uniform_line_membership():
    d = profile()["dataset"]
    degrees = Counter(
        (base + offset) % d["lines"]
        for _ in range(d["shared_groups"])
        for base in range(d["shared_bases"])
        for offset in range(d["lines_per_shared_stop"])
    )
    assert d["exclusive_stops"] + d["shared_stops"] == 200
    assert d["shared_groups"] * d["shared_bases"] == d["shared_stops"]
    assert d["exclusive_stops_per_line"] * d["lines"] == d["exclusive_stops"]
    assert set(degrees) == set(range(d["lines"]))
    assert set(degrees.values()) == {15}
    assert sum(degrees.values()) + d["exclusive_stops"] == 400


def test_calendar_templates_and_dated_occurrences_are_distinct():
    d = profile()["dataset"]
    assert d["service_weeks"] == d["weeks_before_run_week"] + 1 + d["weeks_after_run_week"]
    assert d["weekdays_per_week"] + d["weekend_days_per_week"] == 7
    assert d["variants_per_line"] == 2  # Disjoint weekday/weekend conditions, not precedence.
    templates = d["lines"] * (d["weekday_trips_per_line"] + d["weekend_trips_per_line"])
    occurrences = (
        d["lines"]
        * d["service_weeks"]
        * (
            d["weekdays_per_week"] * d["weekday_trips_per_line"]
            + d["weekend_days_per_week"] * d["weekend_trips_per_line"]
        )
    )
    assert templates == 2000
    assert templates * 20 == 40000
    assert occurrences == 98800
    assert occurrences * 20 == 1976000
    first = sum(int(value) * scale for value, scale in zip(d["first_departure"].split(":"), (60, 1, 0), strict=True))
    final_arrivals = {
        kind: first + (d[f"{kind}_trips_per_line"] - 1) * d[f"{kind}_headway_minutes"] + 19 * d["stop_offset_minutes"]
        for kind in ("weekday", "weekend")
    }
    # Detect rollover without inventing a calendar/model policy or changing approved times.
    assert final_arrivals == {"weekday": 24 * 60 + 1, "weekend": 23 * 60 + 52}
    assert profile()["infrastructure"]["overnight_trip_representation"].startswith("unresolved:")


def test_history_and_notification_conditioning_are_consistent():
    d = profile()["dataset"]
    tickets = d["fresh_single_tickets"] + d["exhausted_ten_journey_tickets"]
    accepted = d["exhausted_ten_journey_tickets"] * d["journeys_per_exhausted_ticket"]
    events = d["closed_disruptions"] * d["events_per_historical_disruption"]
    assert tickets == 100000
    assert accepted + d["historical_rejected_validations"] == 200000
    assert tickets + 2 * d["exhausted_ten_journey_tickets"] == 120000
    assert d["line_subscriptions"] % d["lines"] == 0
    followers = d["line_subscriptions"] // d["lines"]
    assert 0 < d["email_followers_per_line"] <= followers
    assert tickets + events * followers == 120000
    assert events * d["email_followers_per_line"] == 4000


@pytest.mark.parametrize("multiplier", [1, 3])
def test_offered_rates_distinguish_rejections_events_and_observers(multiplier):
    p = profile()
    rates = {op["id"]: Fraction(op["normal_rps"]) * multiplier for op in p["operations"]}
    assert sum(p["validation_mix"].values()) == 1
    assert sum(rates[op["id"]] for op in p["operations"] if op["kind"] == "read") == 20 * multiplier
    assert rates["validation"] == 10 * multiplier
    assert rates["purchase"] == multiplier
    assert sum(rates.values()) == Fraction("31.05") * multiplier
    accepted = rates["validation"] * p["validation_mix"]["accepted"]
    assert accepted + rates["purchase"] + rates["change"] == Fraction("9.05") * multiplier
    followers = p["dataset"]["line_subscriptions"] // p["dataset"]["lines"]
    assert rates["purchase"] + rates["change"] * followers == 6 * multiplier
    assert rates["change"] * p["dataset"]["email_followers_per_line"] == multiplier
    observer = (rates["purchase"] + rates["change"]) * p["workload"]["observer_reads_per_notification_event"]
    assert sum(rates.values()) + observer == Fraction("32.10") * multiplier


@pytest.mark.parametrize("name,minutes", [("baseline", 16), ("peak", 22)])
def test_phase_integrals_fit_fresh_ticket_pool(name, minutes):
    p = profile()
    phases = p["profiles"][name]
    assert sum(phase["seconds"] for phase in phases) == minutes * 60
    assert all(
        phase["seconds"] > 0 and 0 <= phase["from"] <= phase["to"] <= p["workload"]["peak_multiplier"]
        for phase in phases
    )
    assert phases[-1]["phase"] == "drain" and phases[-1]["from"] == phases[-1]["to"] == 0
    seconds = sum(Fraction(phase["seconds"]) * (phase["from"] + phase["to"]) / 2 for phase in phases)
    validation_rate = next(op["normal_rps"] for op in p["operations"] if op["kind"] == "validation")
    fresh_draws = seconds * validation_rate * p["validation_mix"]["accepted"]
    assert fresh_draws < p["dataset"]["fresh_single_tickets"]
    assert fresh_draws.denominator == 1
