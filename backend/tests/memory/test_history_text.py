"""Equivalence of segmented history ranking and the authorized direct scan."""
from __future__ import annotations

from random import Random

import numpy as np
import pytest

from magi.memory import history_lexical, history_text
from magi.memory.history_ranking import HistoryRanking
from magi.memory.history_text import TextSegment


def _row(i: int, body: str) -> dict:
    return {"event_id": str(i), "source": "manual_entry", "content": body}


def _results(ranking: HistoryRanking) -> tuple:
    ranked = ranking.finish()
    return (
        ranked, ranking.background, list(ranking.neighbors.items()), ranking.pool.frequency,
        ranking.count, ranking.pool.length, {key: ranking.matches[key] for key, _ in ranked},
    )


@pytest.mark.parametrize("query", [
    "京都 音楽", "山", "23", "ßtraße", "🍣🎵", "ミュージック", "KYOTO  cafe", "the", "𐐀Z", "Kyoto",
    "absent from all text", "京都 café", "2026.11.06", "yellow+jacket", "a_bc", " ",
])
@pytest.mark.parametrize("provider", [None, ["99999", "29", "32", "221", "81"]])
def test_mixed_direct_and_indexed_batches_keep_evidence_order_and_scores(monkeypatch, query, provider):
    monkeypatch.setattr(history_lexical, "_WINDOW", 13)
    rng = Random(93)
    samples = [
        "山の音楽 京都 café", "Kyoto 🌸 京都 🍣🎵", "KYOTO  CAFE", "山", "the", "KYOTOkyoto",
        "ßtraße 𐐨z", "ミュージック", "A_BC", "2026.11.06 yellow+jacket", "", "kyoto-cafe",
    ]
    rows = [_row(i, rng.choice(samples) + (str(i) if i % 2 else "")) for i in range(283)]
    for i in range(0, len(rows), 7):
        rows[i].update(
            source="browser", correction_status="uncorrected",
            metadata_json={
                "title": "京都" if i % 3 else "Music",
                "source_connection_id": "laptop",
                "projection": {"recall": {
                    "scope": "one", "relation": "reading", "kind": "url", "key": f"page-{i % 5}",
                }},
            },
        )
    scores = np.array([.2 + rng.randrange(7) / 100 for _ in rows], dtype=np.float32)
    scores[::8] = np.nan
    scores[::19] = np.inf
    scores[[230, 277]] = [.97, .98]
    by_key = {row["event_id"]: float(score) for row, score in zip(rows, scores, strict=True)}
    reference = HistoryRanking(query, provider)
    reference.add(rows, by_key)
    actual = HistoryRanking(query, provider)
    for i in range(0, len(rows), 43):
        batch = rows[i:i + 43]
        if i == 43:
            actual.add(batch, by_key)
        else:
            segment = TextSegment.build(batch)
            actual.add_segment(segment, by_key if i == 0 else scores[i:i + 43])
    assert _results(actual) == _results(reference)


def test_subset_recomputes_statistics_and_keeps_distinct_repeat_identities():
    rows = [_row(i, "Kyoto" if i % 3 else "Tokyo") for i in range(120)]
    for i, row in enumerate(rows):
        row.update(
            source="browser", correction_status="uncorrected",
            metadata_json={
                "title": "Japan", "source_connection_id": "laptop",
                "projection": {"recall": {
                    "scope": "one", "relation": "reading", "kind": "url", "key": f"page-{i % 7}",
                }},
            },
        )
    segment = TextSegment.build(rows)
    assert len(segment.documents) == 2
    assert segment.identities[1] != segment.identities[2]
    assert "Kyoto" not in repr(segment)
    selection = list(range(103, 0, -5))
    subset = segment.subset(selection)
    selected = [rows[i] for i in selection]
    assert subset == TextSegment.build(selected)
    actual, expected = HistoryRanking("kyoto", None), HistoryRanking("kyoto", None)
    actual.add_segment(subset, {})
    expected.add(selected, {})
    assert _results(actual) == _results(expected)
    assert sum(subset.frequency) == len(selected)
    assert subset.size_bytes < segment.size_bytes


def test_postings_have_no_false_negatives_and_single_character_queries_fall_back(monkeypatch):
    rows = [_row(i, f"song {i}") for i in range(50)]
    rows.append(_row(50, "別の曲 𐐀z"))
    segment = TextSegment.build(rows)
    assert list(segment.candidates(["𐐨z"])) == [50]
    assert list(segment.candidates(["曲"])) == list(range(51))
    # A record too large for the posting work budget stays eligible in full.
    monkeypatch.setattr(history_text, "_MAX_INDEX_CHARS", 16)
    direct = TextSegment.build(rows)
    assert list(direct.candidates(["𐐨z"])) == list(range(51))
    ranking = HistoryRanking("𐐀z", None)
    ranking.add_segment(direct, {})
    assert ranking.finish() == [("50", ("terms",))]


def test_late_tied_documents_still_count_and_can_enter_other_rankings(monkeypatch):
    monkeypatch.setattr(history_lexical, "_WINDOW", 4)
    rows = [_row(i, "notes here" if i % 2 else "notes more") for i in range(240)]
    rows.append(_row(240, "notes notes"))
    scores = {str(i): .2 + (i % 7) / 100 for i in range(len(rows))}
    scores["205"] = .98
    for provider in (None, ["210", "202"]):
        reference = HistoryRanking("notes", provider)
        reference.add(rows, scores)
        actual = HistoryRanking("notes", provider)
        for i in range(0, len(rows), 4):
            actual.add_segment(TextSegment.build(rows[i:i + 4]), scores)
        assert actual.pool.frequency == {"notes": 241}
        assert _results(actual) == _results(reference)
        assert "205" in actual.matches


def test_frequent_equal_documents_count_once_per_occurrence_and_bound_spill(monkeypatch):
    monkeypatch.setattr(history_lexical, "_WINDOW", 16)
    ranking = HistoryRanking("notes", None)
    for start in range(0, 4096, 16):
        segment = TextSegment.build([_row(i, "notes") for i in range(start, start + 16)])
        ranking.add_segment(segment, {})
    assert ranking.pool._file is None
    assert ranking.pool.frequency == {"notes": 4096}
    assert [key for key, _ in ranking.finish()] == [str(i) for i in range(16)]


def test_dense_scores_must_be_aligned_before_changing_statistics():
    segment = TextSegment.build([_row(0, "yes"), _row(1, "no")])
    ranking = HistoryRanking("yes", None)
    with pytest.raises(ValueError, match="per original"):
        ranking.add_segment(segment, [.7])
    assert ranking.count == 0 and not ranking.background
    ranking.add_segment(segment.subset([]), [])
    ranking.add_segment(segment, [float("nan"), .9])
    assert list(ranking.background) == [.9]
    assert [key for key, _ in ranking.finish()] == ["0", "1"]


def test_packed_features_restore_postings_lengths_and_repeat_identities():
    rows = [_row(i, f"京都・音楽 🎵 {i} \x00 café\n\t𐐀") for i in range(1000)]
    for row in rows[::3]:
        row.update(
            source="browser", correction_status="uncorrected",
            metadata_json={
                "title": "Music",
                "source_connection_id": "laptop",
                "projection": {"recall": {
                    "scope": "one", "relation": "reading", "kind": "url", "key": "page",
                }},
            },
        )
    text = TextSegment.build(rows)
    packed = history_text.PackedText.pack(text)
    assert packed.size_bytes < text.size_bytes
    assert packed.expand() == text
    assert text._postings and any(text.identities)
