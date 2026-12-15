"""Channel admission and scale-independent relevance regressions."""

from array import array

import pytest

from magi.memory.hybrid_retrieval.vector_window import L1VectorWindow
from magi.memory.hybrid_retrieval.candidate_pool import prefer_qualified_lead, protected_head, review_candidates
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
            results=review_candidates(rows, debug, len(rows)), l1_vectors=L1VectorWindow(distances),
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
        results=review_candidates(rows, debug, 3), l1_vectors=L1VectorWindow({"old": .8, "new": .801, "noise": .95}),
        fused_scores={"old": 1 / 61, "new": 1 / 62},
    )
    assert ranked[0]["event_id"] == "new"


def test_singleton_has_no_invented_gap_and_far_tail_does_not_change_the_reference():
    rows = [{"event_id": "hit"}]
    match = {"hit": .875}
    population = array("d", match.values())
    assert not L1VectorWindow.from_cosines(match, population).relevance(rows)
    population.extend([.5] * 19)
    for _ in range(2):
        signals = L1VectorWindow.from_cosines(match, population)
        assert signals.relevance(rows) == {"hit": pytest.approx(.5)}
        assert not signals.relevance([{"event_id": "unrelated"}])
        population.extend([-1.] * 100)


def test_singleton_lead_passes_only_an_undifferentiated_vector_tail():
    lead = {"reranker_backend": "heuristic", "retrieval_score": .35, "retrieval_source": "archive_lead"}
    neighbor = {"reranker_backend": "heuristic", "retrieval_trace": {"unseparated_neighbor": True}}
    for hit in ({"reranker_backend": "heuristic"}, {**neighbor, "reranker_backend": "cross_encoder"}):
        rows = [neighbor, hit, neighbor, neighbor, lead]
        assert prefer_qualified_lead(rows) == [neighbor, hit, lead, neighbor, neighbor]
        assert rows[-1] is lead
        rows[-1] = {**lead, "retrieval_score": 0.}
        assert prefer_qualified_lead(rows) is rows
