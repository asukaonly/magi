"""Source ``output.tags`` must flow into the L1 FTS retrieval terms.

Previously only ``metadata.tags`` (the host-attached enrichment set) was
promoted into ``projection.retrieval_terms``. Plugin-emitted tags such
as the screen-time plugin's ``app_category:gaming`` were silently
dropped, so a BM25 / keyword query for ``gaming`` never matched the
underlying ``APP_USAGE_HOURLY`` event even when the tag was set
correctly. These tests lock in the corrected behavior.
"""
from __future__ import annotations

import pytest

from magi.awareness.source_base import Source
from magi.awareness.source_output import (
    SourceActivity,
    SourceNarration,
    SourceOutput,
    SourceOutputMetadata,
    TimelinePresentation,
)
from magi.awareness.source_projection import build_source_projection
from magi_plugin_sdk.sources import ActivityFacet, ContentBlock, SourceRecall


class _FakeSource(Source):
    """Minimal concrete source; build_source_projection only reads metadata."""

    source_id = "test.fake"
    source_type = "fake"
    plugin_id = "test_plugin"
    display_name = "Fake"
    memory_event_type = "FAKE_EVENT"

    async def collect_items(self, context):  # pragma: no cover - unused here
        raise NotImplementedError

    async def build_output(self, item):  # pragma: no cover - unused here
        raise NotImplementedError


def _build_output(*, tags: list[str]) -> SourceOutput:
    return SourceOutput(
        source_type="fake",
        source_item_id="fake-1",
        occurred_at=1000.0,
        captured_at=1001.0,
        activity=SourceActivity(
            source=ActivityFacet(
                code="wuthering_waves",
                i18n_key="apps.wuthering_waves",
                fallback="Wuthering Waves",
            ),
            action=ActivityFacet(
                code="usage",
                i18n_key="activity.action.usage",
                fallback="Usage",
            ),
        ),
        narration=SourceNarration(title="", body="11:00-12:00 · 30 min"),
        content_blocks=[ContentBlock(kind="text", value="Category: gaming")],
        tags=tags,
    )


def _retrieval_terms(projection_metadata: dict) -> list[str]:
    return list(
        projection_metadata.get("projection", {}).get("retrieval_terms") or []
    )


@pytest.mark.parametrize(
    "tags, expected",
    [
        (
            ["screen_time", "app_usage", "app_category:gaming"],
            ["screen_time", "app_usage", "app_category:gaming"],
        ),
        (["Gaming", "gaming", "GAMING"], ["Gaming"]),
        ([], []),
    ],
)
def test_source_tags_project_as_distinct_retrieval_terms(tags, expected):
    projection = build_source_projection(_FakeSource(), _build_output(tags=tags), metadata=None)
    terms = _retrieval_terms(projection.metadata)
    assert [term.casefold() for term in terms] == [term.casefold() for term in expected]
    if not expected:
        assert "retrieval_terms" not in projection.metadata.get("projection", {})


def test_metadata_tags_merge_with_output_tags() -> None:
    """Host-attached tags still contribute, on top of producer tags."""
    output = _build_output(tags=["app_category:gaming"])
    metadata = SourceOutputMetadata(
        entities=[],
        tags=["work_context"],
        relation_candidates=[],
        fact_hints=[],
    )

    projection = build_source_projection(_FakeSource(), output, metadata=metadata)

    terms = _retrieval_terms(projection.metadata)
    assert "app_category:gaming" in terms
    assert "work_context" in terms


def test_timeline_presentation_keeps_evidence_text_out_of_summary() -> None:
    """High-volume evidence sources can keep OCR searchable without flooding timeline."""
    full_ocr_text = (
        "Magi AI Agent Framework 通知 对话 时间线 记忆 任务 设置 后台任务 "
        "调度配置 调度记录 今天 近 24 小时 近 7 天 全部 用户自定义 0 "
        "数据来源同步 5 记忆维护 1 时间线维护 0 状态 全部"
    )
    output = SourceOutput(
        source_type="screenshot_timeline",
        source_item_id="cap-1",
        occurred_at=1000.0,
        captured_at=1001.0,
        activity=SourceActivity(
            source=ActivityFacet(
                code="screenshot_timeline",
                i18n_key="activity.source.screenshot_timeline",
                fallback="Screenshot Timeline",
            ),
            action=ActivityFacet(
                code="screen_capture",
                i18n_key="activity.action.screen_capture",
                fallback="Screen Capture",
            ),
        ),
        narration=SourceNarration(title="Magi: 调度记录", body=full_ocr_text),
        content_blocks=[ContentBlock(kind="text", value=full_ocr_text)],
        timeline_presentation=TimelinePresentation(
            mode="evidence_only",
            title="Magi: 调度记录",
        ),
    )

    projection = build_source_projection(_FakeSource(), output, metadata=None)

    assert "Magi: 调度记录" in projection.summary
    assert full_ocr_text not in projection.summary
    assert full_ocr_text in projection.content
    assert projection.metadata["projection"]["timeline_presentation"]["mode"] == "evidence_only"


@pytest.mark.parametrize("source,provenance,needle", [
    ("git_activity", {"repo_name": "paper", "representative_messages": ["adjust yellow chart\ndiff --git secret"]}, "adjust yellow chart"),
    ("system_media", {"artist": "Qing", "album": "blue hill"}, "blue hill"),
    ("netease_music", {"track_alias": ["Tidal Arrow"]}, "Tidal Arrow"),
    ("calendar", {"location": "Ferry Terminal"}, "Ferry Terminal"),
])
async def test_short_source_narration_preserves_authorized_facts_on_disk(tmp_path, source, provenance, needle):
    from _shared.memory_stores import build_l1_store
    from magi.events.domain_payloads import SourceEventEmitted, TaskContext
    from magi.memory.source_event_projection import build_source_memory_event
    from magi.memory.embedding.embedding_text_builders import build_l1_embedding_text

    output = _build_output(tags=["news"] * 100)
    output.source_type = source
    output.recall = SourceRecall(detail_fields=tuple(provenance))
    output.provenance = {**provenance, "private_path": "/home/ignoredneedle"}
    output.content_blocks = [ContentBlock(kind="text", value="privateblockneedle")]
    projection = build_source_projection(_FakeSource(), output)
    assert needle in _retrieval_terms(projection.metadata)
    assert needle not in projection.summary
    event = build_source_memory_event(SourceEventEmitted(
        source_name=source, source_id=source, output_dict=output.to_dict(), payload={},
        context=TaskContext(session_id=None, turn_id=None, task_id=None, user_id="user:u1"),
        policy_dict={"memory_domain": "external_activity", "ingest_target": "l1_only"},
        projection_dict=projection.to_dict(), owner_user_id="user:u1", idempotency_key="stable",
        memory_event_type="SOURCE_EVENT",
    ), event_id="source-evidence")
    index_text = build_l1_embedding_text(event)
    assert needle in index_text
    assert "ignoredneedle" not in index_text and "privateblockneedle" not in index_text
    assert "diff --git" not in index_text
    db = str(tmp_path / "records.db")
    store = build_l1_store(db_path=db, vector_enabled=False)
    try:
        await store.store(event)
    finally:
        await store.shutdown()
    store = build_l1_store(db_path=db, vector_enabled=False)
    try:
        assert [row[0] for row in await store.bm25_search(needle)] == ["source-evidence"]
        assert not await store.bm25_search("privateblockneedle")
        assert not await store.bm25_search("ignoredneedle")
    finally:
        await store.shutdown()


def test_clues_bound_noisy_labels_and_never_expand_arbitrary_blocks():
    output = _build_output(tags=["https://example.org/?q=secretmarker", "/home/u/private", "news"])
    output.source_type = "git_activity"
    output.recall = SourceRecall(detail_fields=("representative_messages",))
    output.provenance = {"representative_messages": ["fix", "update", "x" * 1000, "x" * 1000, "build graph"] * 100}
    output.content_blocks = [
        ContentBlock(kind="retrieval_term", value="specific detail"),
        ContentBlock(kind="retrieval_term", value="token=secretmarker"),
        ContentBlock(kind="text", value="a full diff with secretmarker"),
    ]
    terms = _retrieval_terms(build_source_projection(_FakeSource(), output).metadata)
    assert terms == ["x" * 160, "build graph", "specific detail", "news"]
    output.provenance["sensitive_redacted"] = True
    assert "build graph" not in _retrieval_terms(build_source_projection(_FakeSource(), output).metadata)


def test_unregistered_source_can_declare_scoped_lexical_clues_through_ipc():
    import json

    from magi_plugin_sdk.storage_models.event_text import build_l1_projection_text
    from magi_plugin_sdk.transport import decode, encode

    output = _build_output(tags=["tag"])
    output.provenance = {
        "edition": "Eastern winter", "isbn": "555-666-777", "branch": "home",
        "private": "should stay hidden", "path": "/secret/diary",
    }
    output.recall = SourceRecall(
        detail_fields=("edition", "path"), index="lexical",
        object_fields=("isbn",), scope_field="branch", label_zh="借书",
    )
    parsed = SourceOutput.from_dict(json.loads(json.dumps(output.to_dict())))
    assert parsed == decode(encode(output)) == output
    projected = build_source_projection(_FakeSource(), parsed).metadata["projection"]
    assert projected["retrieval_terms"] == ["Eastern winter", "tag"]
    assert "Eastern winter" not in build_l1_projection_text("Borrowed", projected)
    assert projected["recall"]["kind"] == "object"
    for forbidden in ("555-666-777", "home", "hidden", "secret"):
        assert forbidden not in str(projected)
    output.recall = None
    output.source_type = "git_activity"
    output.provenance = {"repo_name": "not declared"}
    assert _retrieval_terms(build_source_projection(_FakeSource(), output).metadata) == ["tag"]


@pytest.mark.parametrize("values", [
    {"detail_fields": ("data.secret",)}, {"scope_field": "a/b"},
    {"object_fields": ("one",) * 5}, {"index": "raw"}, {"relation": "always_match"},
    {"object_kind": "continuation"}, {"duration_field": "seconds"},
])
def test_source_recall_rejects_invalid_contracts(values):
    with pytest.raises(ValueError):
        SourceRecall(**values)
