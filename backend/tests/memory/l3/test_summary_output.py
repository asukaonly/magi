"""The retrieval update annotates a specific accepted summary."""
import pytest

from magi.memory.l3.summary_output import parse_temporal_structure, parse_topic_structure


@pytest.mark.parametrize("parse", [parse_temporal_structure, parse_topic_structure])
@pytest.mark.parametrize("accepted,returned", [
    ("", {}), ("accepted", {"content": "replacement"}), ("accepted", {"content": {"draft": "accepted"}}),
    ("accepted", {"importance_aggregate": float("nan")}),
    ("accepted", {"importance_aggregate": 1.5}), ("accepted", {"importance_aggregate": True}),
    ("accepted", {"importance_aggregate": "0.8"}),
])
def test_metadata_requires_accepted_prose_and_valid_importance(parse, accepted, returned):
    with pytest.raises(ValueError):
        parse(returned, content=accepted)
