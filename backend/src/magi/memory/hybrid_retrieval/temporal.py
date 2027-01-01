"""Rank candidates already admitted by the governed temporal view."""

from __future__ import annotations

import time

from .models import TemporalContext


def compute_temporal_score(
    tc: TemporalContext | None,
    *,
    first_observed: float | None = None,
    last_observed: float | None = None,
) -> float:
    """Score how well an item matches the temporal context. Returns 0.0-1.0."""
    if tc is None or tc.mode == "none":
        return 1.0

    if tc.mode == "current":
        if last_observed is None:
            return 0.5
        now = time.time()
        age_days = (now - last_observed) / 86400
        if age_days <= 7:
            return 1.0
        if age_days <= 30:
            return 0.8
        if age_days <= 90:
            return 0.6
        return 0.3

    if tc.mode == "as_of" and tc.anchor is not None:
        if first_observed is None:
            return 0.5
        if first_observed > tc.anchor:
            return 0.0
        return 1.0

    if tc.mode == "during" and tc.start is not None and tc.end is not None:
        if first_observed is None or last_observed is None:
            return 0.5
        if first_observed > tc.end or last_observed < tc.start:
            return 0.0
        overlap_start = max(first_observed, tc.start)
        overlap_end = min(last_observed, tc.end)
        window = tc.end - tc.start
        if window <= 0:
            return 1.0
        return min(1.0, (overlap_end - overlap_start) / window)

    return 1.0


__all__ = ["compute_temporal_score"]
