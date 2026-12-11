"""NFR-040 (MET-108): the read benchmark's percentiles are nearest-rank values of the raw samples."""

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from latency_stats import nearest_rank, summarize  # noqa: E402 - module lives next to the runner

pytestmark = pytest.mark.req("NFR-040")


def test_nearest_rank_on_one_to_one_hundred() -> None:
    samples = [float(v) for v in range(1, 101)]
    random.Random(163).shuffle(samples)  # order of arrival does not matter
    assert (nearest_rank(samples, 50), nearest_rank(samples, 95), nearest_rank(samples, 99)) == (50.0, 95.0, 99.0)
    assert nearest_rank(samples, 100) == 100.0


def test_nearest_rank_rounds_the_rank_up_and_never_interpolates() -> None:
    assert nearest_rank([10.0, 20.0, 30.0, 40.0], 95) == 40.0  # rank ceil(3.8) = 4
    assert nearest_rank([10.0, 20.0, 30.0, 40.0], 50) == 20.0  # rank ceil(2.0) = 2
    assert nearest_rank([5.0], 95) == 5.0
    assert nearest_rank([1.0, 1000.0], 95) == 1000.0  # a slow tail is not averaged away


def test_summary_reports_samples_not_averages() -> None:
    summary = summarize([float(v) for v in range(1, 21)] + [500.0], errors=2)
    assert summary == {"n": 21, "errors": 2, "p50_ms": 11.0, "p95_ms": 20.0, "p99_ms": 500.0, "max_ms": 500.0}
    assert summarize([], errors=3) == {"n": 0, "errors": 3}


@pytest.mark.parametrize("bad", [0, -1, 101])
def test_invalid_percentiles_and_empty_samples_are_refused(bad: float) -> None:
    with pytest.raises(ValueError):
        nearest_rank([1.0], bad)
    with pytest.raises(ValueError):
        nearest_rank([], 95)
