"""Tests for EpisodicSummaryLLMService — fallback path (no LLM)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from magi.memory.l3.episodic_service import EpisodicSummaryLLMService
from magi.memory.l3.models import EpisodicEvidenceItem, EpisodicEvidencePack


def _pack() -> EpisodicEvidencePack:
    return EpisodicEvidencePack(
        episode_id="ep-1",
        episode_type="activity",
        time_start=1700000000.0,
        time_end=1700003600.0,
        primary_entity_ids=["software:v2ex", "product:kimi"],
        primary_topic_keys=[],
        source_event_count=2,
        source_event_ids=["evt-a", "evt-b"],
        events=[
            EpisodicEvidenceItem(
                event_id="evt-a",
                event_type="SOURCE_EVENT",
                content="Chrome 浏览 v2ex 首页",
                timestamp=1700000500.0,
            ),
            EpisodicEvidenceItem(
                event_id="evt-b",
                event_type="SOURCE_EVENT",
                content="Chrome 浏览 Kimi 聊天页",
                timestamp=1700002000.0,
            ),
        ],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("availability", ["disabled", "missing_pool", "enabled"])
async def test_generation_availability_preserves_evidence_and_controls_model_calls(
    monkeypatch, availability
):
    import json
    from unittest.mock import AsyncMock, MagicMock
    from magi.memory.l3.episodic_service import LLMProviderBridge

    pool = MagicMock()
    pool.get.return_value = SimpleNamespace(provider_name="fake", model_name="fake-model")
    bridge = AsyncMock(
        side_effect=lambda **kwargs: SimpleNamespace(
            content=(
                json.dumps(
                    {
                        "label": "Generated label",
                        "content": "Generated prose",
                        "key_topics": [],
                        "key_entities": [],
                    }
                )
                if kwargs.get("json_mode")
                else "Generated prose"
            )
        )
    )
    monkeypatch.setattr(LLMProviderBridge, "chat_response", bridge)
    service = EpisodicSummaryLLMService(
        enabled=availability != "disabled",
        scenario_llm_pool=None if availability == "missing_pool" else pool,
    )
    result = await service.generate_episodic_candidate(
        _pack(), fallback_label="Fallback label", fallback_content="Fallback prose"
    )
    fallback = availability != "enabled"
    assert result.used_fallback is fallback
    assert (
        result.candidate.summary_category,
        result.candidate.summary_type,
        result.candidate.source_event_ids,
    ) == ("episodic", "thematic", ["evt-a", "evt-b"])
    assert result.candidate.content == ("Fallback prose" if fallback else "Generated prose")
    if fallback:
        assert result.candidate.insight_metadata == {
            "source_episode_id": "ep-1",
            "label": "Fallback label",
            "fallback": True,
        }
        bridge.assert_not_awaited()
        pool.get.assert_not_called()
    else:
        assert result.candidate.insight_metadata["label"] == "Generated label"
        assert result.candidate.insight_metadata.get("fallback") is not True
        assert bridge.await_count == 1
        assert bridge.await_args.kwargs["json_schema"].requested["required"] == [
            "label", "content", "key_topics", "key_entities",
        ]


@pytest.mark.asyncio
async def test_keeps_prose_when_optional_metadata_is_missing_or_invalid():
    service = EpisodicSummaryLLMService(enabled=True, scenario_llm_pool=object())

    class _FakeBridge:
        async def chat_response(self, **kwargs: object) -> SimpleNamespace:
            assert kwargs["json_mode"] is True
            return SimpleNamespace(content='{"content":"这段经历主要是在 V2EX 和 Kimi 之间切换，围绕 AI 工具做轻量探索。","key_topics":42}')

    service._get_llm_target = lambda: (SimpleNamespace(provider_name="fake", model_name="fake-model"), _FakeBridge())  # type: ignore[method-assign]

    result = await service.generate_episodic_candidate(
        _pack(),
        fallback_label="V2EX 与 Kimi",
        fallback_content="fallback content",
    )

    assert result.used_fallback is False
    assert (
        result.candidate.content
        == "这段经历主要是在 V2EX 和 Kimi 之间切换，围绕 AI 工具做轻量探索。"
    )
    assert result.candidate.insight_metadata["label"] == "V2EX 与 Kimi"
    assert result.candidate.insight_metadata.get("fallback") is not True


def test_evidence_pack_builder_caps_and_sorts():
    """build_episodic_evidence_pack caps VERBATIM at max_events and sorts by timestamp asc."""
    service = EpisodicSummaryLLMService(enabled=False, scenario_llm_pool=None)
    events = [
        {
            "event_id": "z",
            "timestamp": 30.0,
            "content": "third",
            "event_type": "T",
            "source": "chat_projector",
        },
        {
            "event_id": "a",
            "timestamp": 10.0,
            "content": "first",
            "event_type": "T",
            "source": "chat_projector",
        },
        {
            "event_id": "m",
            "timestamp": 20.0,
            "content": "second",
            "event_type": "T",
            "source": "chat_projector",
        },
    ]
    episode = {
        "episode_id": "ep",
        "episode_type": "activity",
        "time_start": 0.0,
        "time_end": 100.0,
        "primary_entity_ids": [],
        "primary_topic_keys": [],
    }
    pack = service.build_episodic_evidence_pack(episode=episode, events=events, max_events=2)
    # Verbatim list capped at 2, sorted ascending by timestamp:
    assert [e.event_id for e in pack.events] == ["a", "m"]
    # source_event_ids covers all events, not just verbatim:
    assert pack.source_event_ids == ["a", "m", "z"]
    assert pack.source_event_count == 3


def test_evidence_pack_builder_skips_missing_event_id():
    """Events without an event_id are skipped from verbatim list."""
    service = EpisodicSummaryLLMService(enabled=False, scenario_llm_pool=None)
    events = [
        {
            "event_id": "",
            "timestamp": 1.0,
            "content": "no id",
            "event_type": "T",
            "source": "chat_projector",
        },
        {
            "event_id": "good",
            "timestamp": 2.0,
            "content": "has id",
            "event_type": "T",
            "source": "chat_projector",
        },
    ]
    episode = {
        "episode_id": "ep2",
        "episode_type": "activity",
        "time_start": 0.0,
        "time_end": 10.0,
        "primary_entity_ids": [],
        "primary_topic_keys": [],
    }
    pack = service.build_episodic_evidence_pack(episode=episode, events=events)
    assert len(pack.events) == 1
    assert pack.events[0].event_id == "good"


@pytest.mark.parametrize("length", [199, 200, 201])
def test_evidence_pack_preserves_exact_prefix_at_content_limit(length):
    service = EpisodicSummaryLLMService(enabled=False)
    content = ("abcdefghijklmnopqrstuvwxyz0123456789" * 6)[:length]
    pack = service.build_episodic_evidence_pack(
        episode={"episode_id": "ep-content"},
        events=[
            {
                "event_id": "e1",
                "timestamp": 1.0,
                "content": content,
                "event_type": "T",
                "source": "chat_projector",
            }
        ],
    )
    assert [(event.event_id, event.content) for event in pack.events] == [
        ("e1", content if length <= 200 else content[:200] + "...")
    ]
    assert pack.source_event_ids == ["e1"]


def test_parse_output_valid():
    """_parse_output returns EpisodicSummaryLLMOutput for valid JSON."""
    import json

    service = EpisodicSummaryLLMService(enabled=False, scenario_llm_pool=None)
    raw = json.dumps(
        {
            "label": "技术探索",
            "content": "用户在 v2ex 和 Kimi 之间穿梭，探索 AI 工具。",
            "key_topics": ["AI", "社区"],
            "key_entities": [{"id": "software:v2ex", "label": "V2EX"}],
        }
    )
    parsed = service._parse_output(raw)
    assert parsed is not None
    assert parsed.label == "技术探索"
    assert len(parsed.key_topics) == 2
    assert parsed.key_entities[0]["id"] == "software:v2ex"


def test_parse_output_missing_label_returns_none():
    """_parse_output returns None when label is missing."""
    import json

    service = EpisodicSummaryLLMService(enabled=False, scenario_llm_pool=None)
    raw = json.dumps({"content": "some content"})
    assert service._parse_output(raw) is None


def test_parse_output_invalid_json_returns_none():
    """_parse_output returns None for malformed JSON."""
    service = EpisodicSummaryLLMService(enabled=False, scenario_llm_pool=None)
    assert service._parse_output("not json {{{") is None


# ---------------------------------------------------------------------------
# New tests for folding, derived topics, prompt rendering
# ---------------------------------------------------------------------------


def test_chrome_history_folded_into_summary_line():
    """chrome_history events collapse into one folded group line."""
    service = EpisodicSummaryLLMService(enabled=False, scenario_llm_pool=None)
    events = [
        {
            "event_id": "c1",
            "timestamp": 10.0,
            "content": "Chrome 浏览 v2ex 首页",
            "event_type": "SOURCE_EVENT",
            "source": "chrome_history",
        },
        {
            "event_id": "c2",
            "timestamp": 20.0,
            "content": "Chrome 浏览 Kimi 聊天页",
            "event_type": "SOURCE_EVENT",
            "source": "chrome_history",
        },
        {
            "event_id": "c3",
            "timestamp": 30.0,
            "content": "Chrome 浏览 v2ex 热门帖子（访问 2 次）",
            "event_type": "SOURCE_EVENT",
            "source": "chrome_history",
        },
    ]
    for row, title in zip(events, ("v2ex 首页", "Kimi 聊天页", "v2ex 热门帖子"), strict=True):
        row["metadata_json"] = {"projection": {"recall": {"fold": {"label": "浏览", "value": title}}}}
    episode = {
        "episode_id": "ep",
        "episode_type": "activity",
        "time_start": 0.0,
        "time_end": 100.0,
        "primary_entity_ids": [],
        "primary_topic_keys": [],
    }
    pack = service.build_episodic_evidence_pack(episode=episode, events=events)
    # All chrome_history collapsed:
    assert pack.events == []
    assert len(pack.folded_groups) == 1
    line = pack.folded_groups[0]
    assert "浏览" in line
    assert "v2ex 首页" in line
    assert "Kimi 聊天页" in line
    assert "共 3 次" in line


def test_chat_events_stay_verbatim_with_role():
    """chat_projector events stay verbatim, with role label derived from author_type."""
    service = EpisodicSummaryLLMService(enabled=False, scenario_llm_pool=None)
    events = [
        {
            "event_id": "m1",
            "timestamp": 10.0,
            "content": "我在调记忆系统",
            "event_type": "user_message",
            "source": "chat_projector",
            "author_type": 1,
        },
        {
            "event_id": "m2",
            "timestamp": 20.0,
            "content": "你想看 L3 字段吗？",
            "event_type": "assistant_message",
            "source": "chat_projector",
            "author_type": 2,
        },
    ]
    episode = {
        "episode_id": "ep",
        "episode_type": "conversation",
        "time_start": 0.0,
        "time_end": 100.0,
        "primary_entity_ids": [],
        "primary_topic_keys": [],
    }
    pack = service.build_episodic_evidence_pack(episode=episode, events=events)
    assert len(pack.events) == 2
    assert pack.events[0].role == "user"
    assert pack.events[1].role == "assistant"
    assert pack.folded_groups == []


def test_derived_topics_rank_frequency_ahead_of_first_encounter():
    import json

    service = EpisodicSummaryLLMService(enabled=False)
    events = [
        {
            "event_id": f"e{i}",
            "timestamp": float(i),
            "content": "听歌",
            "source": "netease_music",
            "metadata_json": json.dumps({"structured_entity_hints": hints}),
        }
        for i, hints in enumerate(
            [
                [{"mention_text": "塞壬唱片", "entity_type": "organization"}],
                [{"canonical_name_hint": "Summer Fizz Pop", "entity_type": "media"}],
                [{"canonical_name_hint": "Summer Fizz Pop", "entity_type": "media"}],
            ]
        )
    ]
    pack = service.build_episodic_evidence_pack(
        episode={"episode_id": "ep", "primary_topic_keys": []}, events=events
    )
    assert pack.derived_topics == ["Summer Fizz Pop", "塞壬唱片"]


@pytest.mark.asyncio
@pytest.mark.parametrize("has_folded", [False, True])
async def test_generation_delivers_verbatim_and_optional_folded_evidence_to_provider(
    monkeypatch, has_folded
):
    from unittest.mock import AsyncMock, MagicMock
    from magi.memory.l3.episodic_service import LLMProviderBridge

    bridge = AsyncMock(
        return_value=SimpleNamespace(content='{"content":"A grounded summary."}')
    )
    monkeypatch.setattr(LLMProviderBridge, "chat_response", bridge)
    pool = MagicMock()
    pool.get.return_value = SimpleNamespace(provider_name="fake", model_name="fake-model")
    service = EpisodicSummaryLLMService(scenario_llm_pool=pool)
    events = [
        {
            "event_id": "m1",
            "timestamp": 20.0,
            "content": "我在调记忆系统",
            "event_type": "user_message",
            "source": "chat_projector",
            "author_type": 1,
        }
    ]
    if has_folded:
        events.append(
            {
                "event_id": "c1",
                "timestamp": 10.0,
                "content": "Chrome 浏览 v2ex",
                "metadata_json": {"projection": {"recall": {"fold": {"label": "浏览", "value": "v2ex"}}}},
                "event_type": "SOURCE_EVENT",
                "source": "chrome_history",
            }
        )
    pack = service.build_episodic_evidence_pack(
        episode={"episode_id": "ep", "primary_entity_ids": ["software:v2ex", "user:local_user"]},
        events=events,
    )
    result = await service.generate_episodic_candidate(
        pack, fallback_label="Review", fallback_content="Fallback"
    )
    assert result.used_fallback is False
    assert result.candidate.source_event_ids == (["c1", "m1"] if has_folded else ["m1"])
    assert bridge.await_count == 1
    rendered = bridge.await_args_list[0].kwargs["messages"][0]["content"]
    assert ("Activity summary" in rendered) is has_folded
    assert ("浏览：v2ex（共 1 次）" in rendered) is has_folded
    assert "Notable events" in rendered
    assert "v2ex (software)" in rendered
    assert "user: 我在调记忆系统" in rendered


def test_arbitrary_timed_source_sums_structured_seconds_and_preserves_unmarked_rows():
    service = EpisodicSummaryLLMService(enabled=False, scenario_llm_pool=None)
    events = [
        {
            "event_id": str(i), "source": "focus_timer", "content": "Display text · 999 min",
            "metadata_json": {"projection": {"recall": {
                "fold": {"label": "练习", "value": "钢琴", "seconds": seconds},
            }}},
        } for i, seconds in enumerate([70, 110])
    ]
    events.extend([
        {"event_id": "original", "source": "chrome_history", "content": "Original only"},
        {**events[0], "event_id": "changed", "correction_status": "later_corrected", "content": "Changed"},
    ])
    pack = service.build_episodic_evidence_pack(episode={}, events=events)
    assert pack.folded_groups == ["练习：钢琴 3分钟"]
    assert [row.content for row in pack.events] == ["Original only", "Changed"]
    assert pack.source_event_ids == ["0", "1", "original", "changed"]


@pytest.mark.asyncio
async def test_plan_only_core_cannot_receive_episodic_evidence():
    from unittest.mock import Mock

    from magi.config.models import AppConfig
    from magi.llm.scenario_pool import ScenarioLLMPool

    config = AppConfig(llm={
        "providers": {"team": {"provider_type": "glm", "provider_plan": "codeplan", "api_key": "fake"}},
        "selections": {"core": {"provider_id": "team", "model": "glm-5.3"}},
    })
    factory = Mock()
    service = EpisodicSummaryLLMService(
        scenario_llm_pool=ScenarioLLMPool(config=config, adapter_factory=factory)
    )
    assert service.recipient.target() is None
    result = await service.generate_episodic_candidate(
        _pack(), fallback_label="Local", fallback_content="Local prose"
    )
    assert result.used_fallback
    assert result.candidate.content == "Local prose"
    factory.assert_not_called()


@pytest.mark.parametrize("answer,expected", [
    ('{"content":"A public reading group met.","key_topics":42}', "A public reading group met."),
    ('{"label":"No body"}', "Fallback prose"),
    ('{"content":["private"]}', "Fallback prose"),
    ("not-json", "Fallback prose"),
])
async def test_episodic_contract_accepts_only_repairable_replies_over_http(answer, expected):
    from _shared.memory_model_transport import summary_transport

    async with summary_transport(replies=[answer]) as (pool, bodies):
        service = EpisodicSummaryLLMService(enabled=True, scenario_llm_pool=pool)
        result = await service.generate_episodic_candidate(
            _pack(), fallback_label="Fallback label", fallback_content="Fallback prose",
        )
    assert len(bodies) == 1 and "json_object" in bodies[0]
    assert result.used_fallback is (expected == "Fallback prose")
    assert result.candidate.content == expected
    assert result.candidate.insight_metadata["label"] == "Fallback label"
