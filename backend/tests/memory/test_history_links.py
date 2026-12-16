"""Compare prepared postings with the unindexed pair oracle."""

import pytest

from magi.memory.history_links import LinkBlock, score_candidates
from magi.memory.history_signals import Similarities, describe, linked_pairs
from magi.memory.l1.embeddings.history_children import HistoryChildren
from .test_history_signals import _page


@pytest.mark.parametrize("packed", [False, True])
def test_union_preserves_exact_admission_reasons_and_order(packed):
    rows = [
        _page("anchor", "京都紅葉旅行 | title", at=0),
        _page("alias", "Something else", url="https://site.test/other", at=320),
        _page("embedded", "旅遊京都紅葉旅行計劃", at=1000),
        _page("negative", "京都紅葉旅行", at=2),
        _page("confirmed", "Other", at=900),
        _page("busy", "Different", at=100),
        _page("entity", "Pottery", at=500),
        _page("segment", "Fall", at=501),
        _page("distinct", "Another", at=1000),
    ]
    rows[1]["metadata_json"] = rows[0]["metadata_json"]
    rows.extend(dict(row, event_id="chat"+row["event_id"], source="chat", metadata_json={}) for row in list(rows))
    links = {
        "anchor": {("entity", "e"), ("episode", "s"), ("experience", "x")},
        "entity": {("entity", "e")}, "confirmed": {("experience", "x")}, "segment": {("episode", "s")},
    }
    rejected = {("anchor", "negative"), ("anchor", "confirmed")}
    vectors = Similarities.build({row["event_id"]: [[1, 0]] for row in rows})
    children = HistoryChildren(b"", False)
    block = LinkBlock.build(rows, children)
    if packed:
        block = block.pack().expand()
    for row in rows:
        origin, words = describe(row)
        selected = block.candidates(origin, words, links)
        scores = vectors.scores(origin.key)
        actual = score_candidates(origin, selected, links, rejected, scores)
        expected = linked_pairs(rows, links, vectors, anchors=[origin.key], unrelated=rejected)
        assert sorted(actual, key=lambda pair: -pair[3]) == expected


def test_title_contains_phrase_with_different_token_boundaries():
    row = _page("x", "京都旅行計畫", at=1000)
    origin, words = describe(row)
    b = origin._replace(key="y", title="記錄京都旅行計畫", timestamp=3000)
    block = LinkBlock([b], {"記錄京都旅行計畫": [0]}, HistoryChildren(b"", False))
    assert block.candidates(origin, words, {}) == [(b, 0, True)]
    block = LinkBlock([origin], {"京都旅行計畫": [0]}, HistoryChildren(b"", False))
    assert block.candidates(b, set(), {}) == [(origin, 0, True)]
