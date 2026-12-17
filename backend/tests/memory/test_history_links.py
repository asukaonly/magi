"""Compare prepared postings with the unindexed pair oracle."""

import pytest

from magi.memory.history_blocks import StoredBlock
from magi.memory.history_links import LinkBlock, PackedTerms, score_candidates
from magi.memory.history_signals import LinkInput, Similarities, describe, linked_pairs
from magi.memory.l1.embeddings.history_children import HistoryChildren
from .test_history_signals import _page


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("indexed", [False, True])
def test_union_preserves_exact_admission_reasons_and_order(packed, indexed):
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
    block = LinkBlock.project(rows, children)
    if packed:
        block = StoredBlock.pack(rows, block, index_terms=indexed).expand(True)
    elif indexed:
        block = block.indexed()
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
    block = LinkBlock([b], PackedTerms.pack([b.term_count], {"記錄京都旅行計畫": [0]}), HistoryChildren(b"", False))
    assert block.candidates(origin, words, {}) == [(b, 0, True)]
    block = LinkBlock([origin], PackedTerms.pack([origin.term_count], {"京都旅行計畫": [0]}), HistoryChildren(b"", False))
    assert block.candidates(b, set(), {}) == [(origin, 0, True)]


def test_projected_titles_retain_reverse_phrases_stems_and_independent_links(monkeypatch):
    origin, _ = describe(_page("origin", "京都旅行計畫書 | Site", at=0))
    rows = [
        _page("phrase", "京都旅行計畫", at=1000),
        _page("stem", "services", at=1000),
        _page("far", "xy", at=1000),
        _page("near", "xy", at=300),
        _page("link", "xy", at=1000),
    ]
    seen = []
    tokenize = LinkInput.tokenize

    def record(self, segments):
        seen.append(self.key)
        return tokenize(self, segments)

    monkeypatch.setattr(LinkInput, "tokenize", record)
    projected = LinkBlock.project(rows, HistoryChildren(b"", False))
    assert seen == []
    params = origin, {"service"}, {"link": {("episode", "e")}}
    candidates = projected.candidates(*params)
    assert seen == ["phrase", "stem", "near", "link"]
    assert [(row.key, count, phrase) for row, count, phrase in candidates] == [
        ("phrase", 0, True), ("stem", 1, False), ("near", 0, False), ("link", 0, False),
    ]
    indexed = projected.indexed()
    assert indexed.coverage is projected.coverage
    assert indexed.indexed() is indexed
    assert projected.postings is None
    assert indexed.candidates(*params) == candidates


def test_score_floor_precedes_posting_expansion_and_preserves_positions(monkeypatch):
    origin, words = describe(_page("origin", "京都旅行計畫書", at=0))
    rows = [_page(str(i), title, at=900) for i, title in enumerate(["海辺", "無関係", origin.title])]
    block = LinkBlock.project(rows, HistoryChildren(b"", False))
    indexed = block.indexed()
    args = origin, words, {}, {"2": .94}, .90
    expected = block.contenders(*args)
    assert [hit[0].key for hit in expected] == ["2"]
    assert indexed.contenders(*args) == expected

    def unexpected_read(*args):
        pytest.fail("A dominated block should not expand its postings")

    monkeypatch.setattr(PackedTerms, "select", unexpected_read)
    assert not indexed.contenders(origin, words, {}, {}, .90)


@pytest.mark.parametrize("title", [
    "flying", "tried", "placed", "stopped", "freed", "running", "services", "京都旅遊", "手記メモ",
])
def test_shared_normalized_terms_keep_their_surface_prefix(title):
    row = _page("other", title, at=500)
    origin, words = describe(_page("origin", title))
    projected = LinkBlock.project([row], HistoryChildren(b"", False))
    assert words
    assert projected.candidates(origin, words, {}) == projected.indexed().candidates(origin, words, {})


@pytest.mark.parametrize("title", [
    " ".join(f"token{i}" for i in range(90)) + " 紅葉狩り",
    "紀行 " * 150 + "紅葉狩り",
])
def test_long_origins_fall_back_to_full_tokenization_instead_of_truncating(title):
    from magi.memory.history_links import _fragments

    origin, words = describe(_page("origin", title))
    rows = [_page("late", "紅葉狩り", at=500), _page("unrelated", "xy", at=500)]
    projected = LinkBlock.project(rows, HistoryChildren(b"", False))
    assert _fragments(origin.title, words) is None
    candidates = projected.candidates(origin, words, {})
    assert candidates == projected.indexed().candidates(origin, words, {})
    assert [row.key for row, _, _ in candidates] == ["late"]
