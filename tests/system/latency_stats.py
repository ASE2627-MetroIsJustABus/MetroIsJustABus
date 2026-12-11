"""Latency statistics for the NFR-040 read benchmark (MET-108). Standard library only.

Percentiles use the nearest-rank method on the raw samples: the p-th percentile of n samples is the value at rank
ceil(p / 100 * n) in ascending order (1-based). No interpolation and no averaging, so every reported percentile is a
measured sample.
"""

import math
from collections.abc import Sequence


def nearest_rank(samples: Sequence[float], percentile: float) -> float:
    if not samples:
        raise ValueError("no samples")
    if not 0 < percentile <= 100:
        raise ValueError("percentile must be in (0, 100]")
    ordered = sorted(samples)
    return ordered[math.ceil(percentile / 100 * len(ordered)) - 1]


def summarize(samples_ms: Sequence[float], errors: int = 0) -> dict[str, float | int]:
    """n, p50, p95, p99, max (milliseconds, 3 decimals) and the error count of one endpoint."""
    if not samples_ms:
        return {"n": 0, "errors": errors}
    return {
        "n": len(samples_ms),
        "errors": errors,
        "p50_ms": round(nearest_rank(samples_ms, 50), 3),
        "p95_ms": round(nearest_rank(samples_ms, 95), 3),
        "p99_ms": round(nearest_rank(samples_ms, 99), 3),
        "max_ms": round(max(samples_ms), 3),
    }
