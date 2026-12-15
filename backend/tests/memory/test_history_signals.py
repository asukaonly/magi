"""History similarities must not query a remote recipient or infer membership from time."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.embedding.embedding_service import EmbeddingResult, MemoryEmbeddingService
from magi.memory.history_signals import Similarities, linked_pairs, related_pairs
from magi.memory.l1.embeddings.search import L1EventEmbeddingSearchMixin
from magi.memory.personal_history import PersonalHistory
from memory.test_durable_forgetting import _build_memory, _event


@pytest.mark.asyncio
async def test_only_local_profile_and_authorized_chunks(monkeypatch):
    service = MemoryEmbeddingService(None)
    remote = AsyncMock()
    monkeypatch.setattr(service, "_embed_text_remote", remote)
    monkeypatch.setattr(service, "_is_local_mode", lambda: False)
    assert await service.embed_local_query("my note") is None
    remote.assert_not_awaited()
    profile = SimpleNamespace(profile_id="p", identity_kind="local", dimension=2)
    index = SimpleNamespace(local_vector_reads=False, get_local_vectors=AsyncMock(return_value={
        "x:0": [0, 1], "x:1": [1, 0], "y:0": [1, 0],
    }))
    host = SimpleNamespace(
        _embedding_service=service, _vector_index=index, _vectors_enabled=lambda: True,
        event_repository=SimpleNamespace(visible_embedding_chunk_ids=AsyncMock(return_value={"x:0", "x:1"})),
        _chunk_id_for_event=lambda key, n: f"{key}:{n}",
    )
    monkeypatch.setattr(service, "get_active_profile", AsyncMock(return_value=profile))
    monkeypatch.setattr(service, "embed_local_query", AsyncMock(return_value=EmbeddingResult("model", 2, [1, 0])))
    monkeypatch.setattr(service, "result_for_index", lambda *args, **kwargs: SimpleNamespace(index_identity="p"))
    rows = [{"event_id": "x", "embedding_chunk_count": 2}, {"event_id": "y", "embedding_chunk_count": 1}]
    read = L1EventEmbeddingSearchMixin.history_vectors
    assert await read(host, rows, query="test") == ({}, None)
    service.embed_local_query.assert_not_awaited()
    index.local_vector_reads = True
    data, encoded = await read(host, rows, query="test")
    assert Similarities.build(data).scores(query=encoded) == {"x": 1.0}
    index.get_local_vectors.assert_awaited_once_with(entity_ids=["x:0", "x:1"], model_key="p", dimension=2)
    profile.identity_kind = "remote"
    assert await read(host, rows, query="test") == ({}, None)
    service.embed_local_query.assert_awaited_once()


@pytest.mark.asyncio
async def test_pairs_require_actual_evidence_and_device_access(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        history = PersonalHistory(memory, user_id="u1", client_id="local-owner")
        for key, text in (("1", "Japanese Grammar Guide"), ("2", "Learn Japanese Grammar"),
                          ("3", "Breakfast"), ("4", "Japanese Grammar Examples")):
            await memory.l1.store(replace(
                _event(key, content=text), metadata_json={"local_only": key == "4"},
            ))
        rows = await history.originals(["1", "2", "3", "4"])
        paired = PersonalHistory(memory, user_id="u1", client_id="paired")
        monkeypatch.setattr(memory.l1, "history_vectors", AsyncMock(return_value=(
            {"1": [[0, 1]], "2": [[0, 1]], "3": [[1, 0]]}, None,
        )))
        result = await related_pairs(paired, rows)
        assert len(result) == 1 and result[0][:2] == ("1", "2")
        assert set(result[0][2]) == {"semantic", "terms", "nearby"}
        assert {item["event_id"] for item in memory.l1.history_vectors.await_args.args[0]} == {"1", "2", "3"}
        assert not await related_pairs(paired, [dict(item, correction_status="unknown") for item in rows])
    finally:
        await memory.shutdown()


def test_unrelated_tracks_and_browser_suffix_do_not_create_topics():
    def row(key, title, source):
        return dict(event_id=key, content=title, source=source, timestamp=1, correction_status="uncorrected",
                    metadata_json={"projection": {"recall": {"relation": "page"}}})
    rows = [row("1", "sandwich - Google Search", "chrome_history"),
            row("2", "pottery - Google Search", "chrome_history")]
    assert linked_pairs(rows, {}, Similarities.build({})) == []


def _page(key, title, *, url=None, profile="main", connection="c1", at=0):
    return {
        "event_id": key, "content": title, "timestamp": at,
        "source": "chrome_history", "correction_status": "uncorrected",
        "metadata_json": {
            "source_connection_id": connection,
            "projection": {"recall": {
                "scope": profile, "key": key, "kind": "url",
                "relation": "page" if url else "reading",
            }},
            "activity_snapshot": {
                "title": title, "provenance": {
                    "canonical_url": url or f"https://example.org/docs/{key}",
                    "profile": profile, "visit_id": key,
                },
            },
        },
    }


def test_one_browser_term_or_shared_site_is_not_enough_at_high_cosine():
    rows = [
        _page("chat", "A coffee chat with designers"),
        _page("shop", "Style Coffee - Example Maps", at=90000),
        _page("other", "别的内容 ｜ Example Maps", at=120000),
    ]
    memberships = {r["event_id"]: {("entity", "site:example.org")} for r in rows}
    vectors = Similarities.build({r["event_id"]: [[1, 0]] for r in rows})
    assert linked_pairs(rows, memberships, vectors, anchors=["chat"], explicit_anchor=True) == []
    assert linked_pairs(rows, memberships, vectors) == []


@pytest.mark.parametrize("change", [
    {"profile": "personal"}, {"connection": "c2"},
    {"url": "https://example.org/"}, {"url": "https://example.org/search?q=design"},
    {"url": "https://example.org/en/"},
])
def test_an_explicit_cross_script_neighbor_needs_a_comparable_page(change):
    left = _page("a", "设计传统和技术")
    right = _page("b", "Traditional Design Techniques", at=90000, **change)
    rows = [left, right] + [_page(str(i), "Something unrelated") for i in range(50)]
    vectors = Similarities.build({
        r["event_id"]: [[1, 0]] if r in (left, right) else [[0, 1]] for r in rows
    })
    assert linked_pairs(rows, {}, vectors, anchors=["a"], explicit_anchor=True) == []


def test_cross_script_neighbors_require_a_reciprocal_and_discriminative_match():
    rows = [
        _page("a", "设计传统与技术 | 学习设计"),
        _page("b", "Traditional Design Techniques", at=90000),
        *[_page(str(i), "Something unrelated") for i in range(60)],
    ]

    def match(first, second, background, *, explicit=True):
        vectors = Similarities.build({
            **{str(i): [background] for i in range(60)}, "a": [first], "b": [second],
        })
        return linked_pairs(rows, {}, vectors, anchors=["a"], explicit_anchor=explicit)

    # The target is the best neighbor in one direction but has many closer alternatives.
    assert match([1, 0], [.96, .28], [.85, .53]) == []
    # The leading pair barely exceeds a nearly uniform high background.
    assert match([1, 0], [1, 0], [1, .01]) == []
    assert match([1, 0], [.82, .57], [0, 1], explicit=False) == []
    assert match([1, 0], [.82, .57], [0, 1])[0][:3] == ("a", "b", ("possible", "semantic"))
    rows[0] = _page("a", "京都旅游攻略指南 PDF")
    rows[1] = _page("b", "Internal expenses PDF", at=90000)
    assert match([1, 0, 0], [.41, .91, 0], [0, 0, 1])[0][2] == ("possible", "semantic", "terms")


def test_archive_placement_does_not_exclude_readable_cross_script_pairs():
    rows = [
        _page("a", "设计传统与技术 | 学习设计"),
        _page("b", "Traditional Design Techniques", at=90000),
        *[_page(str(i), "Something unrelated") for i in range(60)],
    ]
    vectors = Similarities.build({
        **{str(i): [[0, 1]] for i in range(60)}, "a": [[1, 0]], "b": [[.82, .57]],
    })
    for row in rows[:2]:
        row["archived"] = True
        result = linked_pairs(rows, {}, vectors, anchors=["a"], explicit_anchor=True)
        assert result[0][:3] == ("a", "b", ("possible", "semantic"))


def test_anchor_stream_keeps_only_leading_ids_and_the_exact_background():
    from magi.memory.history_anchor import _Neighbors
    from magi.memory.history_signals import NEIGHBOR_LIMIT, _leading_neighbors

    neighbors = _Neighbors()
    scores = {}
    for index in range(80):
        batch = {str(index * 100 + key): [[key / 100, 1]] for key in range(100)}
        vectors = Similarities.build({**batch, "a": [[1, 0]], f"peer-{index}": [[1, index / 200]]})
        scores.update(vectors.scores("a"))
        neighbors.add(vectors, "a")
    assert len(neighbors.top) == NEIGHBOR_LIMIT
    assert len(neighbors.population) == len(scores) - 1
    assert set(neighbors.leaders()) == _leading_neighbors(scores, "a")
