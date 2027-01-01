"""Check time relevance independent of evidence admissibility."""

from types import SimpleNamespace

import pytest

from magi.memory.hybrid_retrieval import temporal
from magi.memory.hybrid_retrieval.models import TemporalContext


@pytest.mark.parametrize(
    "context,first,last,expected",
    [
        (None, None, None, 1.0),
        (TemporalContext(mode="none"), 600, 700, 1.0),
        (TemporalContext(mode="current"), None, None, 0.5),
        (TemporalContext(mode="current"), None, 10000000 - 3600, 1.0),
        (TemporalContext(mode="current"), None, 10000000 - 10 * 86400, 0.8),
        (TemporalContext(mode="current"), None, 10000000 - 60 * 86400, 0.6),
        (TemporalContext(mode="current"), None, 10000000 - 200 * 86400, 0.3),
        (TemporalContext(mode="as_of", anchor=150), None, None, 0.5),
        (TemporalContext(mode="as_of", anchor=150), 150, 200, 1.0),
        (TemporalContext(mode="as_of", anchor=150), 151, 200, 0.0),
        (TemporalContext(mode="during", start=100, end=200), 100, 200, 1.0),
        (TemporalContext(mode="during", start=100, end=200), 150, 250, 0.5),
        (TemporalContext(mode="during", start=100, end=200), 125, 175, 0.5),
        (TemporalContext(mode="during", start=100, end=200), 10, 99, 0.0),
        (TemporalContext(mode="during", start=100, end=200), 201, 300, 0.0),
        (TemporalContext(mode="during", start=100, end=200), 10, 100, 0.0),
        (TemporalContext(mode="during", start=100, end=200), 200, 300, 0.0),
        (TemporalContext(mode="during", start=100, end=200), None, 150, 0.5),
        (TemporalContext(mode="during", start=100, end=100), 50, 150, 1.0),
    ],
)
def test_temporal_scores_distinguish_recency_overlap_and_missing_time(
    monkeypatch, context, first, last, expected
):
    monkeypatch.setattr(temporal, "time", SimpleNamespace(time=lambda: 10000000.0))
    assert temporal.compute_temporal_score(
        context, first_observed=first, last_observed=last
    ) == pytest.approx(expected)
