"""Owner search needs independent rankings and calibrated display evidence."""

import pytest

from magi.memory import history_anchor
from magi.memory.history_ranking import rank


def _page_metadata(title: str) -> dict:
    return {
        "title": title, "source_connection_id": "c1",
        "projection": {"recall": {"scope": "main", "relation": "reading"}},
    }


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


def test_distinct_objects_and_uncovered_terms_precede_repeated_results():
    rows = _rows(1200)
    for i in range(12):
        rows[i].update(source="chrome_history", content="Ceramics exhibition",
                       metadata_json=_page_metadata("Ceramics exhibition"))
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
        r.update(source="chrome_history", content=title, metadata_json=_page_metadata(title))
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
        rows[i].update(source="chrome_history", content=title, metadata_json=_page_metadata(title))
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
    result = history_anchor._matches(pairs)
    assert [key for key, _ in result] == ["kept", "title", "0", "1", "2", *[f"hint{i}" for i in range(5)]]


def test_streaming_fusion_preserves_background_and_global_repeat_order():
    from magi.memory.history_ranking import HistoryRanking

    rows = _rows(4250)
    for i in (1, 54, 4200):
        rows[i].update(source="chrome_history", content="Blue lake", metadata_json=_page_metadata("Blue lake"))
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


def test_common_words_spill_numeric_evidence_and_late_originals_can_still_win(monkeypatch):
    from magi.memory import history_lexical
    from magi.memory.history_ranking import HistoryRanking

    monkeypatch.setattr(history_lexical, "_WINDOW", 64)
    ranking = HistoryRanking("privateword", None)
    for start in range(0, 2000, 100):
        rows = [{"event_id": str(i), "source": "manual_entry", "content": "privateword " + "padding " * 5}
                for i in range(start, start + 100)]
        ranking.add(rows, {})
    ranking.add([{"event_id": "old", "source": "manual_entry", "content": "privateword privateword"}], {})
    file = ranking.pool._file
    assert file is not None
    file.seek(0)
    saved = file.read()
    assert "privateword" not in saved and "padding" not in saved
    ranked = ranking.finish()
    assert file.closed
    assert ("old", ("terms",)) in ranked
    assert len(ranking.matches) <= 3 * 64


@pytest.mark.parametrize("step", ["add", "finish"])
async def test_cancelled_search_waits_for_spill_user_before_closing(monkeypatch, step):
    import asyncio
    import threading
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from magi.memory import history_discovery, history_lexical
    from magi.memory.history_ranking import HistoryRanking

    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    observed = []
    ranking = HistoryRanking("notes", None)
    monkeypatch.setattr(history_lexical, "_WINDOW", 2)
    monkeypatch.setattr(history_discovery, "HistoryRanking", lambda *args: ranking)
    monkeypatch.setattr(history_discovery, "read_vectors", AsyncMock(return_value=({}, None, "unavailable")))

    async def pages():
        yield _rows(10)
        pytest.fail("Cancellation should stop the search before the next batch")

    async def single_page():
        yield _rows(10)

    def pause():
        spill = ranking.pool._file
        assert spill is not None
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        observed.append(spill.closed)

    if step == "add":
        add = ranking.add

        def paused_add(rows, semantic):
            add(rows, semantic)
            pause()

        monkeypatch.setattr(ranking, "add", paused_add)
    else:
        monkeypatch.setattr(ranking, "finish", pause)
    scan = SimpleNamespace(archived=True, history=None, batches=pages if step == "add" else single_page)
    task = asyncio.create_task(history_discovery._query(scan, SimpleNamespace(query="notes"), 5, False))
    try:
        await asyncio.wait_for(started.wait(), 5)
        spill = ranking.pool._file
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert observed == [False]
    assert spill.closed
