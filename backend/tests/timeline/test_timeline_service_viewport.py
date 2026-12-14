from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.timeline.viewport_clusters import TimelineClusterPresentationBuilder
from magi.memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from _shared.timeline import build_timeline_service


class _FakeL1Store:
    def __init__(self) -> None:
        self.last_query: dict | None = None

    async def query_events(self, **kwargs):  # type: ignore[no-untyped-def]
        self.last_query = kwargs
        events = [
            {
                "event_id": "evt-1",
                "timestamp": 950_000.0,
                "source": "chrome_history",
                "content": "Spent the night reading game guides while feeling low.",
                "metadata": {
                    "activity_snapshot": {
                        "title": "Game session",
                        "summary": "Played through a difficult section while feeling low.",
                        "tags": ["game", "recovery"],
                        "entities": [{"label": "game"}],
                    }
                },
            },
            {
                "event_id": "evt-2",
                "timestamp": 1_000_000.0,
                "source": "chat",
                "content": "Discussed the redesign.",
                "metadata": {
                    "activity_snapshot": {
                        "title": "Chat planning",
                        "summary": "Discussed semantic zoom.",
                        "tags": ["coding", "timeline"],
                        "entities": [{"label": "timeline"}],
                    }
                },
            },
        ]
        start_time = kwargs.get("start_time")
        end_time = kwargs.get("end_time")
        if start_time is not None:
            events = [event for event in events if float(event["timestamp"]) >= float(start_time)]
        if end_time is not None:
            events = [event for event in events if float(event["timestamp"]) <= float(end_time)]
        return events

    async def get_event(self, event_id: str):  # type: ignore[no-untyped-def]
        return {
            "event_id": event_id,
            "timestamp": 100.0,
            "source": "chat",
            "content": "Discussed the redesign.",
            "metadata": {
                "activity_snapshot": {
                    "title": "Chat planning",
                    "summary": "Discussed semantic zoom.",
                }
            },
        }


class _FakeL2Store:
    async def list_tom_assertions(self, **kwargs):  # type: ignore[no-untyped-def]
        return []

    async def list_tom_snapshots(self, **kwargs):  # type: ignore[no-untyped-def]
        return []


class _FakeL3Store:
    db_path = ":memory:"

    async def list_summaries(self, *, limit: int = 100):  # type: ignore[no-untyped-def]
        return [
            {
                "summary_id": "summary-1",
                "summary_type": "temporal",
                "summary_category": "day",
                "period_start": 949_000.0,
                "period_end": 951_000.0,
                "content": "A low evening centered on games.",
                "key_topics": ["game", "recovery"],
                "key_entities": [{"entity_id": "activity:game"}],
                "sentiment_summary": {"tone": "low"},
                "change_and_pattern": {"patterns": ["late-night gaming"]},
                "source_event_ids": ["evt-1"],
                "source_event_count": 1,
            },
            {
                "summary_id": "summary-2",
                "summary_type": "temporal",
                "summary_category": "day",
                "period_start": 99_900.0,
                "period_end": 100_100.0,
                "content": "A focused planning day.",
                "key_topics": ["timeline", "coding"],
                "key_entities": [{"entity_id": "project:magi"}],
                "sentiment_summary": {"tone": "steady"},
                "change_and_pattern": {"patterns": ["planning"]},
                "source_event_ids": ["evt-2"],
                "source_event_count": 1,
            },
        ]


class _FakeL4Store:
    async def get_all_skills(self, *, limit: int = 100):  # type: ignore[no-untyped-def]
        return []


async def test_timeline_service_returns_day_viewport() -> None:
    l1_store = _FakeL1Store()
    service = build_timeline_service(
        SimpleNamespace(
            l1=l1_store,
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
        )
    )

    viewport = await service.get_viewport(
        scale="day", start=940_000.0, end=960_000.0, focus="self"
    )

    assert viewport["viewport"]["scale"] == "day"
    assert viewport["overview"]["summary"] == "A low evening centered on games."
    assert viewport["overview"]["day_summary"] == {
        "status": "available", "category": "day", "start": 949_000, "end": 951_000,
    }
    assert viewport["overview"]["key_takeaways"]
    assert viewport["overview"]["key_takeaways"][0] == "Main source: Chrome history"
    assert viewport["state_summary"]["mood_label"] == "Low"
    assert viewport["state_summary"]["stress_label"] == "Moderate stress"
    assert viewport["state_bands"][0]["source_summary_ids"] == ["summary-1"]
    assert viewport["source_mix"][0]["source_type"] == "chrome_history"
    assert viewport["source_mix"][0]["label"] == "Chrome history"
    assert viewport["source_mix"][0]["event_count"] == 1
    assert viewport["theme_cards"][0]["title"] == "Game, Recovery"
    assert viewport["theme_cards"][0]["anchor"]["anchor_id"] == "evt-1"
    # Day view includes clusters
    assert viewport["summary"]["cluster_count"] >= 1
    assert len(viewport["clusters"]) >= 1
    assert l1_store.last_query is not None
    assert l1_store.last_query["l1_retrieval_scopes"] == list(USER_VISIBLE_L1_RETRIEVAL_SCOPES)


@pytest.mark.parametrize("source_only", [False, True])
async def test_timeline_service_localizes_viewport_chrome(source_only) -> None:
    class SourceStore(_FakeL1Store):
        async def query_events(self, **kwargs):
            events = await super().query_events(**kwargs)
            if source_only:
                for event in events:
                    event["metadata"] = {}
            return events

    l1_store = SourceStore()
    service = build_timeline_service(
        SimpleNamespace(
            l1=l1_store,
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
        )
    )

    viewport = await service.get_viewport(
        scale="day",
        start=940_000.0,
        end=960_000.0,
        focus="self",
        locale="zh-CN",
    )

    assert viewport["viewport"]["locale"] == "zh-CN"
    assert viewport["overview"]["title"] == "当日概览"
    assert viewport["overview"]["key_takeaways"][0] == "主要来源：Chrome 历史"
    assert viewport["overview"]["key_takeaways"][-1] == "捕获 1 条事件"
    assert viewport["state_summary"]["mood_label"] == "低落"
    assert viewport["state_summary"]["stress_label"] == "中等压力"
    assert viewport["source_mix"][0]["label"] == "Chrome 历史"

    if source_only:
        assert [cluster["label"] for cluster in viewport["clusters"]] == ["Chrome 历史"]


@pytest.mark.parametrize(
    ("locale", "source", "custom", "expected"),
    [
        ("zh-CN", "chat_projector", None, "对话"),
        ("en", "chat_message", None, "Chat"),
        ("zh-CN", "chat", "conversation", "conversation"),
    ],
)
def test_conversation_cluster_title_uses_source_or_authored_label(locale, source, custom, expected) -> None:
    cluster = {
        "time_start": 0, "time_end": 1,
        "label": custom or "Conversation", "user_label": custom,
        "dominant_mode": "conversation", "source_types": [source],
    }
    result = TimelineClusterPresentationBuilder().prepare(
        [cluster], events=[], summaries=[], start=0, end=1, locale=locale,
    )
    assert result[0]["label"] == expected


async def test_timeline_service_localizes_state_marker_fallback() -> None:
    service = build_timeline_service(
        SimpleNamespace(
            l1=_FakeL1Store(),
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
        )
    )

    viewport = await service.get_viewport(
        scale="day",
        start=0.0,
        end=1_100_000.0,
        focus="self",
        locale="zh-CN",
    )

    assert viewport["state_markers"][0]["label"] == "状态变化"
    assert viewport["state_markers"][0]["summary"] == "压力变化为 0.55。"
    assert viewport["state_summary"]["notable_changes"][0]["label"] == "状态变化"


async def test_timeline_service_interprets_natural_language_query(monkeypatch) -> None:
    ranking = AsyncMock(return_value=([], "complete", "unavailable"))
    monkeypatch.setattr("magi.timeline.viewport_builder.ranked_originals", ranking)
    l1_store = _FakeL1Store()
    service = build_timeline_service(
        SimpleNamespace(
            l1=l1_store,
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
        )
    )

    viewport = await service.get_viewport(
        scale="day",
        start=0.0,
        end=14 * 24 * 60 * 60.0,
        query="上周 低落 游戏",
        focus="self",
    )

    assert l1_store.last_query is not None
    ranking.assert_awaited_once()
    assert ranking.await_args.kwargs["start"] == l1_store.last_query["start_time"]
    assert ranking.await_args.kwargs["end"] == l1_store.last_query["end_time"]
    assert ranking.await_args.args[0].client_id == "local-owner"
    assert l1_store.last_query["start_time"] == (14 - 7) * 24 * 60 * 60.0
    assert viewport["overview"]["title"] == "Day overview"
    assert viewport["summary"]["event_count"] == 1
    assert viewport["clusters"][0]["label"] == "Game"


@pytest.mark.parametrize(
    "snapshot_id,event_source_id,idempotency_key,expected",
    [
        ("snapshot-item", "event-item", "calendar_event:42", "snapshot-item"),
        (None, "event-item", "calendar_event:42", "event-item"),
        (None, None, "calendar_event:42", "calendar_event:42"),
        (None, None, None, ""),
    ],
)
async def test_timeline_service_reads_timeline_projection_from_metadata_json(
    snapshot_id, event_source_id, idempotency_key, expected
) -> None:
    class _MetadataJsonL1Store(_FakeL1Store):
        async def query_events(self, **kwargs):  # type: ignore[no-untyped-def]
            self.last_query = kwargs
            return [
                {
                    "event_id": "evt-3",
                    "source_item_id": event_source_id,
                    "idempotency_key": idempotency_key,
                    "timestamp": 100.0,
                    "source": "calendar",
                    "content": "Interview",
                    "metadata_json": {
                        "activity_snapshot": {
                            "title": "Interview (09:00-10:00)",
                            "source_item_id": snapshot_id,
                            "summary": "Interview",
                            "source_type": "calendar",
                            "tags": ["calendar"],
                            "entities": [{"label": "interview"}],
                        }
                    },
                }
            ]

    service = build_timeline_service(
        SimpleNamespace(
            l1=_MetadataJsonL1Store(),
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
        )
    )

    viewport = await service.get_viewport(scale="hour", start=0.0, end=200.0, focus="self")

    assert viewport["raw_events"][0]["title"] == "Interview (09:00-10:00)"
    assert viewport["raw_events"][0]["summary"] == "Interview"
    assert viewport["raw_events"][0]["source_type"] == "calendar"

    assert viewport["raw_events"][0]["source_item_id"] == expected


async def test_timeline_service_returns_cover_candidates_and_auto_asset(tmp_path) -> None:
    class _PhotoL1Store(_FakeL1Store):
        async def query_events(self, **kwargs):  # type: ignore[no-untyped-def]
            self.last_query = kwargs
            return [
                {
                    "event_id": "photo-a",
                    "timestamp": 100.0,
                    "source": "photo_library",
                    "content": "Took a photo.",
                    "asset_ref": "photo-library://asset-a",
                    "metadata": {
                        "activity_snapshot": {
                            "title": "Photo walk",
                            "summary": "A bright photo from the walk.",
                            "tags": ["photo"],
                        }
                    },
                },
                {
                    "event_id": "photo-b",
                    "timestamp": 200.0,
                    "source": "photo_library",
                    "content": "Took another photo.",
                    "asset_ref": "photo-library://asset-b",
                    "metadata": {
                        "activity_snapshot": {
                            "title": "Desk photo",
                            "summary": "A later photo at the desk.",
                            "tags": ["desk"],
                        }
                    },
                },
            ]

    service = build_timeline_service(
        SimpleNamespace(
            l1=_PhotoL1Store(),
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
            memory_db_path=str(tmp_path / "memory.db"),
        )
    )

    viewport = await service.get_viewport(scale="day", start=0.0, end=300.0, focus="self")

    assert viewport["cover"]["mode"] == "auto"
    assert viewport["cover"]["asset_ref"] == "photo-library://asset-a"
    assert [item["asset_ref"] for item in viewport["cover"]["candidates"]] == [
        "photo-library://asset-a",
        "photo-library://asset-b",
    ]


async def test_timeline_service_persists_selected_and_hidden_cover(tmp_path) -> None:
    class _PhotoL1Store(_FakeL1Store):
        async def query_events(self, **kwargs):  # type: ignore[no-untyped-def]
            self.last_query = kwargs
            return [
                {
                    "event_id": "photo-a",
                    "timestamp": 100.0,
                    "source": "photo_library",
                    "content": "Took a photo.",
                    "asset_ref": "photo-library://asset-a",
                    "metadata": {
                        "activity_snapshot": {"summary": "A bright photo.", "tags": ["photo"]}
                    },
                },
                {
                    "event_id": "photo-b",
                    "timestamp": 200.0,
                    "source": "photo_library",
                    "content": "Took another photo.",
                    "asset_ref": "photo-library://asset-b",
                    "metadata": {
                        "activity_snapshot": {"summary": "A later photo.", "tags": ["desk"]}
                    },
                },
            ]

    service = build_timeline_service(
        SimpleNamespace(
            l1=_PhotoL1Store(),
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
            memory_db_path=str(tmp_path / "memory.db"),
        )
    )

    selected = await service.set_cover_preference(
        scale="day",
        start=0.0,
        end=300.0,
        mode="asset",
        asset_ref="photo-library://asset-b",
    )
    assert selected["mode"] == "asset"
    assert selected["asset_ref"] == "photo-library://asset-b"

    viewport = await service.get_viewport(scale="day", start=0.0, end=300.0, focus="self")
    assert viewport["cover"]["asset_ref"] == "photo-library://asset-b"

    hidden = await service.set_cover_preference(
        scale="day",
        start=0.0,
        end=300.0,
        mode="hidden",
    )
    assert hidden["mode"] == "hidden"
    assert hidden["asset_ref"] is None

    restored = await service.set_cover_preference(
        scale="day",
        start=0.0,
        end=300.0,
        mode="auto",
    )
    assert restored["mode"] == "auto"
    assert restored["asset_ref"] == "photo-library://asset-a"


async def test_timeline_service_keeps_custom_uploaded_cover_available(tmp_path) -> None:
    from magi.memory.manual_entries.asset_store import ManualEntryAssetStore

    asset_store = ManualEntryAssetStore(media_root=tmp_path / "media")
    asset_ref = asset_store.store_bytes(b"custom cover", content_type="image/jpeg")
    service = build_timeline_service(
        SimpleNamespace(
            l1=_FakeL1Store(),
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
            memory_db_path=str(tmp_path / "memory.db"),
        ),
        manual_entry_asset_store=asset_store,
    )

    cover = await service.set_cover_preference(
        scale="day",
        start=0.0,
        end=300.0,
        mode="asset",
        asset_ref=asset_ref,
        source="custom_upload",
    )

    assert cover["asset_ref"] == asset_ref
    assert cover["candidates"][0]["asset_ref"] == asset_ref
    assert cover["candidates"][0]["source"] == "custom_upload"

    viewport = await service.get_viewport(scale="day", start=0.0, end=300.0, focus="self")
    assert viewport["cover"]["asset_ref"] == asset_ref
    assert viewport["cover"]["candidates"][0]["asset_ref"] == asset_ref


async def test_timeline_service_rejects_forged_custom_cover_refs(tmp_path) -> None:
    from magi.memory.manual_entries.asset_store import ManualEntryAssetStore

    asset_store = ManualEntryAssetStore(media_root=tmp_path / "media")
    service = build_timeline_service(
        SimpleNamespace(
            l1=_FakeL1Store(),
            l2=_FakeL2Store(),
            l3=_FakeL3Store(),
            l4=_FakeL4Store(),
            memory_db_path=str(tmp_path / "memory.db"),
        ),
        manual_entry_asset_store=asset_store,
    )

    for asset_ref in (
        "manual-entry-asset:///tmp/private.jpg",
        f"manual-entry-asset://{'a' * 64}.jpg",
    ):
        with pytest.raises(ValueError, match="available custom upload"):
            await service.set_cover_preference(
                scale="day",
                start=0.0,
                end=300.0,
                mode="asset",
                asset_ref=asset_ref,
                source="custom_upload",
            )


# ─────────────────────────────────────────────────────────────────────
# Theme card construction
# ─────────────────────────────────────────────────────────────────────


class _FakeEntityCatalog:
    """Resolves entity_id → canonical_name from an in-memory dict."""

    def __init__(self, names: dict[str, str]) -> None:
        self._names = names
        self.calls: list[list[str]] = []

    async def list_entities(
        self,
        *,
        entity_ids: list[str],
        limit: int = 100,
    ) -> list[dict]:
        self.calls.append(list(entity_ids))
        return [
            {"entity_id": eid, "canonical_name": self._names[eid], "entity_type": "concept"}
            for eid in entity_ids
            if eid in self._names
        ][:limit]


def _episode_cluster(*, block_id: str, entity_ids: list[str], event_count: int = 5) -> dict:
    """Build a minimal cluster dict matching what TimelineClusterBuilder emits."""
    return {
        "block_id": block_id,
        "time_start": 100.0,
        "time_end": 200.0,
        "label": "screen_time",
        "summary": "",
        "dominant_mode": "screen_time",
        "source_types": ["chrome_history"],
        "event_count": event_count,
        "representative_event_ids": [],
        # Episode clusters carry entity_ids here (see _episode_to_cluster).
        "keywords": entity_ids,
        "media_refs": [],
        "state_snapshot": {},
        "episode_id": block_id.removeprefix("episode:"),
    }


async def test_theme_cards_prefer_entity_canonical_names_over_reflections() -> None:
    """When entities are available, themes should be entity canonical_names —
    not the L3 reflection insight_keys that tend to leak ("Day反思").

    Each entity must appear in ≥2 clusters to pass the recurring-mention
    threshold (single-mention names are usually incidental, not "what you
    cared about").
    """
    from magi.timeline.viewport_builder import TimelineViewportBuilder

    catalog = _FakeEntityCatalog(
        {
            "ent:anthropic": "Anthropic",
            "ent:sleep_agency": "sleep agency",
            "ent:cursor": "Cursor",
        }
    )
    builder = TimelineViewportBuilder(l1_store=None, entity_catalog=catalog)
    clusters = [
        _episode_cluster(
            block_id="episode:a", entity_ids=["ent:anthropic", "ent:sleep_agency"], event_count=10
        ),
        _episode_cluster(
            block_id="episode:b", entity_ids=["ent:anthropic", "ent:cursor"], event_count=5
        ),
        _episode_cluster(
            block_id="episode:c",
            entity_ids=["ent:anthropic", "ent:sleep_agency", "ent:cursor"],
            event_count=3,
        ),
    ]
    reflections = [
        {"reflection_id": "r1", "title": "Day反思", "summary": "...", "source_event_ids": []},
    ]

    cards = await builder._theme_card_builder.build(
        reflections=reflections, clusters=clusters, locale="zh"
    )

    titles = [c["title"] for c in cards]
    # Entity names appear, sorted by aggregated frequency (anthropic has highest weight)
    assert titles[0] == "Anthropic"
    assert "sleep agency" in titles
    assert "Cursor" in titles
    # Internal insight_key is filtered out
    assert "Day反思" not in titles


async def test_theme_cards_drop_single_mention_entities() -> None:
    """Entities mentioned in just one cluster don't qualify as 'themes'."""
    from magi.timeline.viewport_builder import TimelineViewportBuilder

    catalog = _FakeEntityCatalog(
        {
            "ent:one_off": "One-off Mention",
            "ent:recurring": "Recurring Project",
        }
    )
    builder = TimelineViewportBuilder(l1_store=None, entity_catalog=catalog)
    clusters = [
        _episode_cluster(block_id="episode:a", entity_ids=["ent:one_off", "ent:recurring"]),
        _episode_cluster(block_id="episode:b", entity_ids=["ent:recurring"]),
    ]
    cards = await builder._theme_card_builder.build(reflections=[], clusters=clusters, locale="en")
    titles = [c["title"] for c in cards]
    assert "Recurring Project" in titles
    assert "One-off Mention" not in titles


async def test_theme_cards_blacklist_source_bucket_names() -> None:
    """Source-created bucket entities like "Chrome 历史" / "应用使用情况"
    must not surface as themes even if they pass the count threshold."""
    from magi.timeline.viewport_builder import TimelineViewportBuilder

    catalog = _FakeEntityCatalog(
        {
            "ent:chrome_bucket": "Chrome 历史",
            "ent:app_usage": "应用使用情况",
            "ent:project": "Magi",
        }
    )
    builder = TimelineViewportBuilder(l1_store=None, entity_catalog=catalog)
    clusters = [
        _episode_cluster(
            block_id="episode:a",
            entity_ids=["ent:chrome_bucket", "ent:app_usage", "ent:project"],
        ),
        _episode_cluster(
            block_id="episode:b",
            entity_ids=["ent:chrome_bucket", "ent:app_usage", "ent:project"],
        ),
    ]
    cards = await builder._theme_card_builder.build(reflections=[], clusters=clusters, locale="zh")
    titles = [c["title"] for c in cards]
    assert "Chrome 历史" not in titles
    assert "应用使用情况" not in titles
    assert "Magi" in titles


async def test_theme_cards_filter_rejects_long_titles_and_internal_keys() -> None:
    """Sentence-shaped strings and *反思 suffixes are dropped from fallbacks."""
    from magi.timeline.viewport_builder import TimelineViewportBuilder

    builder = TimelineViewportBuilder(l1_store=None)  # no entity catalog
    reflections = [
        {"reflection_id": "r1", "title": "Day反思", "summary": "", "source_event_ids": []},
        {
            "reflection_id": "r2",
            "title": "这一小时的记忆主要围绕浏览记录展开。浏览活动主要集中在 zhihu",
            "summary": "",
            "source_event_ids": [],
        },
        {"reflection_id": "r3", "title": "Magi", "summary": "", "source_event_ids": []},
        {
            "reflection_id": "r5",
            "title": "morning planning",
            "summary": "x",
            "source_event_ids": ["evt-1"],
        },
        # Duplicate of r3 — should be deduped
        {"reflection_id": "r4", "title": "magi", "summary": "", "source_event_ids": []},
    ]

    cards = await builder._theme_card_builder.build(
        reflections=reflections, clusters=[], locale="zh"
    )

    titles = [c["title"] for c in cards]
    assert set(titles) == {"Magi", "morning planning"}
    assert len(cards) == 2


async def test_theme_cards_exclude_repeated_resolvable_tags_from_transient_clusters():
    from magi.timeline.viewport_builder import TimelineViewportBuilder

    catalog = _FakeEntityCatalog({"ent:magi": "Magi", "coding": "Coding", "thinking": "Thinking"})
    builder = TimelineViewportBuilder(l1_store=None, entity_catalog=catalog)
    clusters = [
        _episode_cluster(block_id="episode:e1", entity_ids=["ent:magi"], event_count=3),
        _episode_cluster(block_id="episode:e2", entity_ids=["ent:magi"], event_count=2),
        *[
            {
                **_episode_cluster(block_id=f"cluster:{index}", entity_ids=["coding", "thinking"]),
                "episode_id": "",
            }
            for index in range(2)
        ],
    ]
    cards = await builder._theme_card_builder.build(reflections=[], clusters=clusters, locale="en")
    assert [card["title"] for card in cards] == ["Magi"]
    assert catalog.calls == [["ent:magi"]]


async def test_theme_cards_skip_non_themeable_cluster_labels() -> None:
    """Cluster labels synthesized from a source id ("Chat Projector") or a
    placeholder must not leak into the "你那时关心的" row; tag-derived
    labels still surface."""
    from magi.timeline.viewport_builder import TimelineViewportBuilder

    builder = TimelineViewportBuilder(l1_store=None)  # no catalog → cluster-label fallback
    clusters = [
        {
            **_episode_cluster(block_id="cluster:0", entity_ids=[]),
            "label": "Chat Projector",
            "label_is_themeable": False,
            "episode_id": "",
        },
        {
            **_episode_cluster(block_id="cluster:1", entity_ids=[]),
            "label": "Zhihu",
            "label_is_themeable": True,
            "episode_id": "",
        },
    ]
    cards = await builder._theme_card_builder.build(reflections=[], clusters=clusters, locale="zh")
    titles = [c["title"] for c in cards]
    assert "Chat Projector" not in titles
    assert "Zhihu" in titles


async def test_day_overview_uses_only_same_day_text() -> None:
    class Summaries:
        async def list_summaries(self, **kwargs):
            return [
                {"period_start": 940000, "period_end": 959999, "summary_category": "week", "content": "Week"},
                {"period_start": 940000, "period_end": 960001, "summary_category": "day", "content": "Another day"},
                {"period_start": 940000, "period_end": 960000, "summary_category": "day",
                 "content": "这个时间窗口里已有活动记录，但还没有足够的摘要上下文。"},
            ]

    service = build_timeline_service(
        SimpleNamespace(l1=_FakeL1Store(), l2=_FakeL2Store(), l3=Summaries(), l4=_FakeL4Store())
    )
    view = await service.get_viewport(scale="day", start=940000, end=960000)
    assert view["clusters"]
    assert not view["overview"]["summary"] and not view["overview"]["essence_prose"]
    assert view["overview"]["day_summary"] == {"status": "unavailable"}


async def test_empty_day_suggests_only_the_latest_readable_time():
    from unittest.mock import AsyncMock
    from magi.timeline.viewport_builder import TimelineViewportBuilder

    lookup = AsyncMock(return_value=([{"timestamp": 7200, "content": "Private content"}], None, False))
    history = SimpleNamespace(client_id="local-owner", memory=SimpleNamespace(l2=None), page=lookup)
    builder = TimelineViewportBuilder(l1_store=None)
    empty = await builder.build_viewport(scale="day", start=86400, end=172800, history=history)
    assert empty["latest_record_at"] == 7200
    assert "Private content" not in str(empty)
    assert lookup.await_args.kwargs["limit"] == 1 and lookup.await_args.kwargs["end"] > 0
    lookup.return_value = ([{"timestamp": 7200}], None, True)
    assert "latest_record_at" not in await builder.build_viewport(scale="day", start=86400, end=172800, history=history)
    await builder.build_viewport(scale="hour", start=86400, end=90000, history=history)
    assert lookup.await_count == 2


async def test_hour_uses_readable_source_titles_instead_of_machine_keys():
    from magi.timeline.viewport_builder import TimelineViewportBuilder
    builder = TimelineViewportBuilder(l1_store=None)
    view = builder._to_raw_event({
        "event_id": "one", "source": "chrome_history", "metadata_json": {"activity_snapshot": {
            "title": "Chrome 浏览 · 当地小吃", "summary": "Chrome 浏览 当地小吃（访问 2 次）",
        }},
    }, locale="zh-CN")
    assert view["title"] == "当地小吃"
    assert view["summary"] == "当地小吃（访问 2 次）"
    missing = builder._to_raw_event({"source": "chrome_history", "event_id": "not-a-title"}, locale="en")
    assert missing["title"] == "Chrome history"


async def test_empty_day_preview_uses_one_permitted_record_and_respects_omissions(monkeypatch):
    from unittest.mock import AsyncMock
    from magi.timeline.period_moments import OrganizationStore
    from magi.timeline.viewport_builder import TimelineViewportBuilder

    omitted = AsyncMock(return_value=set())
    monkeypatch.setattr(OrganizationStore, "omitted_previews", omitted)
    page = AsyncMock()
    history = SimpleNamespace(
        client_id="local-owner", user_id="owner", memory=SimpleNamespace(l2=SimpleNamespace(db_path=":memory:")), page=page,
    )
    builder = TimelineViewportBuilder(l1_store=None)
    record = {"timestamp": 7200, "source": "chrome_history", "event_id": "visit",
              "correction_status": "uncorrected", "content": "Private raw content",
              "metadata_json": {"activity_snapshot": {"title": "Chrome 浏览 · 京都旅行笔记"}}}

    async def read(**changes):
        page.return_value = ([{**record, **changes}], None, False)
        result = await builder.build_viewport(scale="day", start=86400, end=172800, history=history)
        assert result["latest_record_at"] == 7200 and "Private raw content" not in str(result)
        return result.get("latest_record_preview")

    assert await read() == "京都旅行笔记"
    assert page.await_count == 1
    assert not await read(author_type="assistant")
    assert not await read(correction_status="later_corrected")
    assert not await read(metadata_json={"privacy_level":"private"})
    assert not await read(metadata_json={"activity_snapshot":{"privacy_labels":["sensitive"]}})
    assert not await read(metadata_json={})
    assert not await read(metadata_json={"activity_snapshot":{"title":"邮箱 xyz@example.com"}})
    omitted.return_value = {"visit"}
    assert not await read()
    omitted.side_effect = RuntimeError("Unavailable")
    assert not await read()
