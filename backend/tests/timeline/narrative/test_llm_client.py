"""Serialized JSON-mode requests and short episode identity handling."""

import json
from unittest.mock import AsyncMock

import pytest

from _shared.memory_model_transport import summary_transport
from magi.memory.l2.projection.errors import ProjectionInputsChangedError
from magi.timeline.narrative.evidence import DiaryEvidence
from magi.timeline.narrative.llm_client import DiaryNarrativeLLMClient


def selection(*keys):
    return DiaryEvidence(
        episodes=[{"episode_id": key, "time_start": index * 100, "time_end": index * 100 + 10}
                  for index, key in enumerate(keys)],
        excerpts={key: [f"paper {index}"] for index, key in enumerate(keys)},
        sources={key: [f"source-{index}"] for index, key in enumerate(keys)},
    )


async def generate(client, evidence, check):
    return await client.generate(
        scale="day", period_start=0, period_end=86400, evidence=evidence, check_sources=check,
    )


@pytest.mark.asyncio
async def test_generate_returns_parsed_output_after_guarded_json_call():
    payload = {
        "essence_prose": "周日的样子。",
        "narrative_style": "diary_2p",
        "slices": [{"episode_id": "e1", "slice_narrative": "你读了文档。"}],
    }
    check = AsyncMock()
    async with summary_transport(replies=[json.dumps(payload)]) as (pool, bodies):
        client = DiaryNarrativeLLMClient(scenario_llm_pool=pool)
        with client.bind():
            out = await generate(client, selection("ep-1"), check)
    assert out.essence_prose == "周日的样子。"
    assert out.narrative_style == "diary_2p"
    assert len(out.slices) == 1
    assert out.slices[0].episode_id == "ep-1"
    assert len(bodies) == 1
    assert json.loads(bodies[0])["response_format"] == {"type": "json_object"}
    check.assert_awaited_once()


def test_missing_diary_adapter_skips_collection():
    client = DiaryNarrativeLLMClient(scenario_llm_pool=None)
    with client.bind() as policy:
        assert policy is None


@pytest.mark.asyncio
async def test_no_source_ids_or_unbound_recipient_cannot_send():
    async with summary_transport() as (pool, bodies):
        client = DiaryNarrativeLLMClient(scenario_llm_pool=pool)
        with client.bind():
            out = await generate(client, DiaryEvidence(), AsyncMock())
            assert out.essence_prose == "" and not out.slices
        with pytest.raises(ProjectionInputsChangedError):
            await generate(client, selection("ep-a"), AsyncMock())
        assert not bodies


@pytest.mark.asyncio
async def test_generate_only_exposes_short_ids_and_drops_unknown_output_ids():
    full = ["01KS1M8ZYD4YVNN706VDF9PKC4", "542a7e1b-f0ce-40df-b6ec-a6a5d11f5655"]
    payload = {
        "essence_prose": "essence",
        "slices": [
            {"episode_id": "e1", "slice_narrative": "first"},
            {"episode_id": "e2", "slice_narrative": "second"},
            {"episode_id": "unknown", "slice_narrative": "unknown"},
            {"episode_id": full[0], "slice_narrative": "not a short id"},
        ],
    }
    async with summary_transport(replies=[json.dumps(payload)]) as (pool, bodies):
        client = DiaryNarrativeLLMClient(scenario_llm_pool=pool)
        with client.bind():
            out = await generate(client, selection(*full), AsyncMock())
    prompt = json.loads(bodies[0])["messages"][-1]["content"]
    assert "id=e1" in prompt and "id=e2" in prompt
    assert "事件证据：paper 0" in prompt and "事件证据：paper 1" in prompt
    assert all(key not in prompt for key in [*full, "source-0", "source-1"])
    assert [item.episode_id for item in out.slices] == full
