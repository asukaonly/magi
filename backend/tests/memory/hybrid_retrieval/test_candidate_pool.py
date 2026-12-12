"""Channel admission and scale-independent relevance regressions."""

import pytest

from magi.memory.hybrid_retrieval.candidate_pool import protected_head, review_candidates
from magi.memory.hybrid_retrieval.heuristic_reranker import HeuristicRetrievalReranker
from magi.memory.hybrid_retrieval.models import RetrievalConfig


def test_reserve_both_primary_channels_without_reinstating_an_ineligible_event():
    ids = list("abcdefghi")
    paths = {"bm25": ["g"], "vector": ["filtered", "h", "i"]}
    weights = {"bm25": 1.0, "vector": 1.0}
    assert protected_head(ids, paths, weights, 4) == list("abghcdefi")
    rows = review_candidates(
        [{"event_id": key} for key in ids], {"paths": paths, "weights": weights}, 4,
    )
    assert rows[3]["_path_ranks"] == {"vector": 1}
    assert all("_path_ranks" not in row for row in rows[4:])
    assert protected_head(ids, paths, {"vector": 0.0}, 4) == ids


@pytest.mark.asyncio
async def test_semantic_lead_beats_generic_token_and_distant_tail_does_not_rescale_it():
    rows = [
        {"event_id": "token", "content": "Appliance samples in the shop"},
        {"event_id": "target", "content": "The fridge repair is booked for Friday."},
        *[{"event_id": str(i), "content": "Background"} for i in range(18)],
    ]
    distances = {"target": .85, "token": .9, **{str(i): .91 + i / 1000 for i in range(18)}}
    path = sorted(distances, key=distances.__getitem__)
    debug = {"paths": {"vector": path, "bm25": ["token"]}, "weights": {"vector": 1, "bm25": 1}}
    scores = []
    for expanded in (False, True):
        if expanded:
            rows.append({"event_id": "far", "content": "Distant"})
            distances["far"] = 2
            path.append("far")
        ranked = await HeuristicRetrievalReranker(RetrievalConfig(reranker_top_k=len(rows))).rerank(
            layer="L1", query="When should the broken appliance technician arrive?",
            results=review_candidates(rows, debug, len(rows)), l1_vector_distances=distances,
            fused_scores={"target": 1 / 61, "token": 1 / 61 + 1 / 62},
        )
        assert ranked[0]["event_id"] == "target"
        assert ranked[0]["retrieval_trace"]["vector_rank"] == 1
        assert "_path_ranks" not in ranked[0]
        scores.append(ranked[0]["retrieval_score"])
    assert scores[0] == pytest.approx(scores[1])


@pytest.mark.asyncio
async def test_latest_equal_wording_and_close_vectors_prefer_new_observation():
    import time

    now = time.time()
    rows = [
        {"event_id": "old", "content": "Parcel pickup at North", "timestamp": now - 40 * 86400},
        {"event_id": "new", "content": "Parcel pickup at South", "timestamp": now - 86400},
        {"event_id": "noise", "content": "Distant", "timestamp": now},
    ]
    debug = {"paths": {"vector": ["old", "new", "noise"]}, "weights": {"vector": 1}}
    ranked = await HeuristicRetrievalReranker(RetrievalConfig()).rerank(
        layer="L1", query="Where is the latest delivery collection location?",
        results=review_candidates(rows, debug, 3), l1_vector_distances={"old": .8, "new": .801, "noise": .95},
        fused_scores={"old": 1 / 61, "new": 1 / 62},
    )
    assert ranked[0]["event_id"] == "new"
