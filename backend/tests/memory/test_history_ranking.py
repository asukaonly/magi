"""Owner search needs independent rankings and calibrated display evidence."""

from unittest.mock import AsyncMock

import pytest

from magi.memory import history_discovery
from magi.memory.history_ranking import rank


def _rows(n=200):
    return [{"event_id": str(i), "source": "manual_entry", "content": "Notes"} for i in range(n)]


def _scores():
    # A broad background with two nearby items, neither an extreme outlier.
    points = {str(i): .2 + (i % 10) / 100 for i in range(200)}
    points.update({"0": .37, "1": .36})
    return points


@pytest.mark.parametrize("offset,scale", [(0, 1), (.74, .5)])
def test_same_separation_can_surface_a_clue_across_cosine_ranges(offset, scale):
    rows = _rows()
    scores = {key: offset + scale * val for key, val in _scores().items()}
    # Neither BM25 candidate contains the normalized query text. The highest
    # dense score is also eligible without a keyword or BM25 hit.
    scores.update({"outside": .99, "2": float("nan")})
    assert rank(rows, "study guide", ["outside", "1", "1", "3"], scores) == [
        ("1", ("semantic", "possible")), ("0", ("semantic", "possible")),
    ]


@pytest.mark.parametrize("level", [.28, .57, .91])
def test_flat_neighbors_and_a_single_incidental_term_do_not_supply_evidence(level):
    rows = _rows()
    rows[0]["content"] = "Coffee with a friend"
    scores = {r["event_id"]: level for r in rows}
    scores["0"] += .01
    assert rank(rows, "new coffee roasters in the neighborhood", ["0"], scores) == []
    assert rank(rows, "coffee", [], scores) == [("0", ("terms",))]
    assert rank(rows, "  ", [], scores) == []


def test_narrow_search_has_no_background_for_strong_semantic_claims():
    assert rank(_rows(2), "station", [], {"0": .9}) == [("0", ("semantic", "possible"))]
    assert rank(_rows(5), "station", [], {str(i): .9 for i in range(5)}) == []


def test_literal_match_survives_missing_vectors_and_weak_matches_come_last():
    rows = _rows()
    rows[2]["content"] = "Winter garden"
    scores = _scores()
    del scores["2"]
    assert rank(rows, "winter garden", [], scores) == [
        ("2", ("terms",)), ("0", ("semantic", "possible")), ("1", ("semantic", "possible")),
    ]


@pytest.mark.asyncio
async def test_tentative_matches_are_never_expansion_seeds(monkeypatch):
    rows = _rows()
    vectors = {key: [[val, (1 - val**2)**.5]] for key, val in _scores().items()}
    monkeypatch.setattr(history_discovery, "read_vectors",
                        AsyncMock(return_value=(vectors, [1, 0], "available")))
    memberships = AsyncMock()
    monkeypatch.setattr(history_discovery, "memberships", memberships)
    hits, _ = await history_discovery._rank_related(object(), rows, "station", None, [], set())
    assert len(hits) == 2 and all("possible" in why for _, why in hits)
    memberships.assert_not_awaited()


@pytest.mark.asyncio
async def test_independent_membership_outranks_a_tentative_match_once(monkeypatch):
    rows = _rows()
    rows[0]["content"] = "Station"
    vectors = {key: [[val, (1 - val**2)**.5]] for key, val in _scores().items()}
    monkeypatch.setattr(history_discovery, "read_vectors",
                        AsyncMock(return_value=(vectors, [1, 0], "available")))
    monkeypatch.setattr(history_discovery, "memberships", AsyncMock(return_value={}))

    def pairs(*args, anchors, **kwargs):
        assert anchors == ["0"]
        return [("0", "1", ("experience",), .98)]

    monkeypatch.setattr(history_discovery, "linked_pairs", pairs)
    hits, _ = await history_discovery._rank_related(object(), rows, "station", None, [], set())
    assert hits == [("0", ("terms", "semantic")), ("1", ("experience",))]


def test_distinct_objects_and_uncovered_terms_precede_repeated_results():
    rows = _rows(1200)
    for i in range(12):
        rows[i].update(source="chrome_history", content="Ceramics exhibition",
                       metadata_json={"source_connection_id": "c1", "title": "Ceramics exhibition"})
    rows[12]["content"] = "Ceramics workshop"
    rows[13]["content"] = "Watercolor sketches"
    scores = {str(i): .2 + (i % 10) / 100 for i in range(1200)}
    scores.update({str(i): .365 - .001 * i for i in range(14)})
    hits = rank(rows, "ceramics and watercolor", [str(i) for i in range(14)], scores)
    assert [key for key, _ in hits[:3]] == ["0", "13", "12"]
    assert len(hits) <= 8 and all("possible" in why for _, why in hits)


def test_repeat_deferral_retains_all_direct_originals():
    rows = _rows(4)
    for r, title in zip(rows, ["Blue lake", "Blue lake", "Blue lake", "Blue lake kayak"], strict=True):
        r.update(source="chrome_history", content=title, metadata_json={"title": title})
    assert [key for key, _ in rank(rows, "blue lake", [], {})] == ["0", "3", "1", "2"]


def test_a_single_cosine_spike_is_tentative_without_enough_absolute_separation():
    rows = _rows(1000)
    scores = {str(i): .2 + (i % 10) / 100 for i in range(1000)}
    scores["0"] = .53
    assert rank(rows, "warranty invoice", [], scores) == [("0", ("semantic", "possible"))]


def test_cross_script_recurring_page_and_distinct_terms_share_the_first_results():
    rows = _rows(500)
    for i, title in enumerate(["Pottery workshop", "Pottery in a novel", "Clay pottery",
                               "水彩画教室", "水彩画教室"]):
        rows[i].update(source="chrome_history", content=title, metadata_json={"title": title})
    scores = {str(i): .2 + (i % 10) / 100 for i in range(500)}
    scores.update({str(i): .38 - i / 200 for i in range(5)})
    hits = rank(rows, "pottery and watercolor", ["0", "1", "2"], scores)
    assert [i for i, _ in hits[:2]] == ["0", "3"]
    assert all("possible" in why for _, why in hits)


def test_explicit_anchor_does_not_fill_the_page_with_one_activity_window():
    pairs = [("a", str(i), ("episode", "nearby", "semantic"), .86) for i in range(32)]
    pairs.extend([("a", "kept", ("episode", "experience"), .98),
                  ("a", "title", ("terms", "episode"), .86)])
    pairs.extend(("a", f"hint{i}", ("semantic", "possible"), .8) for i in range(8))
    result = history_discovery._anchor_matches(pairs)
    assert [key for key, _ in result] == ["kept", "title", "0", "1", "2", *[f"hint{i}" for i in range(5)]]


def test_streaming_fusion_preserves_background_and_global_repeat_order():
    from magi.memory.history_ranking import HistoryRanking

    rows = _rows(4250)
    for i in (1, 54, 4200):
        rows[i].update(source="chrome_history", content="Blue lake", metadata_json={"title": "Blue lake"})
    scores = {str(i): .2 + i % 9 / 100 for i in range(len(rows))}
    scores.update({"4001": .96, "54": .92, "4200": .92})
    ranking = HistoryRanking("blue lake", ["4200", "4100", "unknown"])
    for offset in range(0, len(rows), 100):
        ranking.add(rows[offset:offset + 100], scores)
    hits = ranking.finish()
    assert hits == rank(rows, "blue lake", ["4200", "4100", "unknown"], scores)
    assert ("4001", ("semantic",)) in hits
    assert len(ranking.background) == len(rows)
    assert len(ranking.matches) <= 44


def test_scoped_background_is_not_replaced_by_the_top_forty():
    from magi.memory.history_ranking import HistoryRanking

    rows = _rows(1000)
    scores = {str(i): .27 for i in range(1000)}
    scores.update({str(i): .35 for i in range(39)})
    scores.update({str(i): .386 for i in range(4)})
    scores["999"] = .392
    ranking = HistoryRanking("railway", [])
    for offset in range(0, len(rows), 47):
        ranking.add(rows[offset:offset + 47], scores)
    assert ranking.finish()[0] == ("999", ("semantic", "possible"))
    assert not rank(rows, "railway", [], ranking.neighbors)
