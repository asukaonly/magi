"""A cold anchor must produce the exhaustive ranking across arbitrary page cuts."""
from random import Random
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from magi.memory import history_anchor
from magi.memory.history_link_vectors import AnchorVectors
from magi.memory.history_blocks import StoredBlock
from magi.memory.history_links import LinkBlock
from magi.memory.history_signals import LinkInput, Similarities, linked_pairs
from magi.memory.l1.embeddings.history_children import HistoryChildren
from .test_history_signals import _page


def _chat(key, title, at=0):
    return dict(event_id=key, content=title, source="chat", timestamp=at, metadata_json={})


async def _stream(
    monkeypatch, origin, rows, links, rejected, scores, limit, *, width=1, retained=False, mix=False,
):
    async def blocks(scan):
        for i in range(0, len(rows), width):
            page = rows[i:i + width]
            batch = LinkBlock.project(page, HistoryChildren(b"", False))
            yield StoredBlock.pack(page, batch, index_terms=mix and i // width % 3 == 1).expand(True)

    async def score(scan, session, block, candidates):
        keys = [row.key for row in block.records] if candidates is None else candidates
        return {k: scores[k] for k in keys if k in scores}, "available"

    vectors = SimpleNamespace(score=score, verify=AsyncMock())
    relations = SimpleNamespace(links=AsyncMock(return_value=links), rejected=rejected, verify=AsyncMock())
    reverse = AsyncMock(return_value=[])
    monkeypatch.setattr(history_anchor, "link_blocks", blocks)
    monkeypatch.setattr(history_anchor.AnchorRelations, "load", AsyncMock(return_value=relations))
    monkeypatch.setattr(AnchorVectors, "load", AsyncMock(return_value=vectors))
    monkeypatch.setattr(history_anchor, "_reciprocal", reverse)
    scan = SimpleNamespace(partial=False, retained=retained)
    ranked, states = await history_anchor.related_to(scan, object(), origin, limit)
    relations.verify.assert_awaited_once()
    vectors.verify.assert_awaited_once()
    assert states == {"available"}
    return ranked, reverse


@pytest.mark.parametrize("width", [1, 8, 23, 100])
@pytest.mark.parametrize("limit", [1, 3, 21])
async def test_stream_matches_whole_scope_with_ties_and_late_winners(monkeypatch, width, limit):
    rng = Random(1812)
    titles = [
        "京都旅行計畫", "京都旅行計畫 | tour", "services changed", "service changing", "travel",
        "workshop bookshop", "旅遊メモ", "coffee☕", "暮らしの記録", "hiking trails", "",
    ]
    for title in ("京都旅行計畫", "services changed", "hiking trails", "旅遊メモ"):
        origin = _chat("origin", title)
        rows = [_chat(str(i), rng.choice(titles), i * 100) for i in range(77, -1, -1)]
        links = {"origin": {("episode", "1"), ("experience", "2"), ("entity", "3")}}
        for i, row in enumerate(rows):
            if i % 5 == 0:
                links[row["event_id"]] = {rng.choice(sorted(links["origin"]))}
        links["0"] = {("experience", "2")}
        rejected = {("origin", str(i)) for i in range(0, 78, 7)}
        vectors = Similarities.build({
            row["event_id"]: [rng.choice([[1., 0.], [0., 1.], [1., 1.]])] for row in [origin, *rows]
        })
        exhaustive = linked_pairs([origin, *rows], links, vectors, anchors=["origin"], unrelated=rejected)
        ranked, _ = await _stream(
            monkeypatch, origin, rows, links, rejected, vectors.scores("origin"), limit, width=width, mix=True,
        )
        assert ranked == history_anchor._matches(exhaustive)[:limit]


async def test_floor_skips_tied_terms_but_preserves_every_stronger_signal(monkeypatch):
    title = "京都旅行計畫"
    origin = _page("a", title)
    rows = [_page(k, title, at=900) for k in ("first", "tie", "episode", "semantic", "group", "object")]
    rows[-1]["metadata_json"] = origin["metadata_json"]
    links = {
        "a": {("episode", "1"), ("experience", "2")},
        "episode": {("episode", "1")}, "group": {("experience", "2")},
    }
    seen = []
    tokenize = LinkInput.tokenize

    def record(self, segments=None):
        seen.append(self.key)
        return tokenize(self, segments)

    monkeypatch.setattr(LinkInput, "tokenize", record)
    ranked, reverse = await _stream(monkeypatch, origin, rows, links, set(), {"semantic": .94}, 1)
    assert seen == ["a", "first", "episode", "semantic", "group", "object"]
    assert ranked == [("object", ("object", "terms"))]
    reverse.assert_not_awaited()


async def test_context_only_hit_cannot_disqualify_a_weaker_direct_match(monkeypatch):
    origin = _chat("anchor", "blue river")
    rows = [_chat("context", "unrelated", 1000), _chat("direct", "blue river", 500)]
    links = {key: {("episode", "one")} for key in ("anchor", "context")}
    ranked, _ = await _stream(monkeypatch, origin, rows, links, set(), {}, 1)
    assert ranked == [("direct", ("terms",))]


@pytest.mark.parametrize("width", [1, 2, 4, 10, 32])
async def test_exact_ties_across_direct_and_context_batches_keep_first_scanned(monkeypatch, width):
    origin = _chat("anchor", "blue river")
    rows = [_chat(str(i), "blue river" if i % 2 else "other", 900) for i in range(29, -1, -1)]
    links = {k: {("episode", "one")} for k in ["anchor", *map(str, range(30))]}
    ranked, _ = await _stream(monkeypatch, origin, rows, links, set(), {}, 3, width=width, mix=True)
    assert ranked == [(k, ("episode", "terms")) for k in ("29", "27", "25")]


@pytest.mark.parametrize("limit,retained,run_reverse", [(4, False, False), (5, False, True), (4, True, True)])
async def test_reverse_work_depends_on_remaining_tiers_and_archive_coverage(monkeypatch, limit, retained, run_reverse):
    origin = _page("a", "京都旅行計畫")
    rows = [_page("hit", "京都旅行計畫", at=500)] + [_page(str(i), "unrelated", at=500) for i in range(6)]
    links = {k: {("episode", "e")} for k in ["a", *map(str, range(6))]}
    ranked, reverse = await _stream(
        monkeypatch, origin, rows, links, set(), {"hit": .8}, limit, retained=retained,
    )
    assert [k for k, _ in ranked] == ["hit", "0", "1", "2"]
    assert reverse.await_count == int(run_reverse)


@pytest.mark.parametrize("values", [[1.], [1., np.nan]])
async def test_invalid_dense_pass_does_not_grant_sparse_coverage(values):
    block = LinkBlock.project([_chat("1", "blue"), _chat("2", "red")], HistoryChildren(b"\x01\x00" * 2, True))
    vectors = AnchorVectors("a", {}, "available", object(), ("rev",))
    l1 = SimpleNamespace(
        score_visible_history_singles=AsyncMock(return_value=(np.asarray(values), "available")),
    )
    assert await vectors._compact(l1, block, ("1", "2"), ["1"]) is None
    assert block.coverage.complete_at is None
