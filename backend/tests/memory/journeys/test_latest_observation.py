"""Exercise the chat memory tool with scripted intent and evidence judgments."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_stores import build_memory_store
from _shared.personal_retrieval import personal_port
from magi.core.tool_capabilities import ToolCapabilities
from magi.events.events import Event, EventLevel
from magi.memory.event_contracts import normalize_runtime_event
from magi.memory.hybrid_retrieval.models import RetrievalConfig
from magi.memory.hybrid_retrieval.router import build_query
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.tools.schema import ToolExecutionContext


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "subject", "observations", "comparable"),
    [
        (
            "What was the latest air temperature recorded at Harbor station?",
            "station",
            [
                "Harbor station air temperature was 17 degrees.",
                "The outside thermometer at Harbor station registered 21 degrees.",
                "Harbor station water temperature was 9 degrees.",
                "Valley station air temperature was 30 degrees.",
            ],
            [0, 1],
        ),
        (
            "西桥站最近一次记录的空气温度是多少？",
            "测站",
            [
                "西桥测站记录的空气温度为十七度。",
                "西桥测站的室外温度计显示二十一度。",
                "西桥测站的水温为九度。",
                "山顶测站的空气温度为三十度。",
            ],
            [0, 1],
        ),
        (
            "What was the latest air temperature recorded at Harbor station?",
            "station",
            ["Valley station air temperature was 30 degrees."],
            [],
        ),
    ],
)
async def test_latest_visible_observation_through_memory_query(
    tmp_path, question, subject, observations, comparable
):
    memory = build_memory_store(
        persist_dir=str(tmp_path), enable_l0=False, enable_l2=True, enable_l3=False, enable_l4=False
    )
    await memory.initialize(start_workers=False)
    try:
        now = time.time()
        for position, content in enumerate(observations):
            event_id = f"observation-{position}"
            await memory.l1.store(
                normalize_runtime_event(
                    Event(
                        type="SOURCE_EVENT",
                        source="weather_station",
                        event_id=event_id,
                        timestamp=now - (4 - position) * 86400,
                        correlation_id=event_id,
                        data={"content": content, "user_id": "local_user"},
                        level=EventLevel.INFO,
                    )
                )
            )

        seen = []

        async def decide(**kwargs):
            kind = kwargs["event_context"]["request_kind"]
            seen.append(kind)
            if kind == "memory:hybrid_retrieval_intent":
                return json.dumps(
                    {
                        "query_mode": "exact_fact",
                        "content_query": subject,
                        "recall_shape": {
                            "domain_hint": "unknown",
                            "operation": "latest_observation",
                        },
                    }
                )
            assert kind == "memory:grounding_filter"
            prompt = json.loads(kwargs["messages"][0]["content"])
            assert prompt["query"] == question and prompt["operation"] == "latest_observation"
            candidates = {row["content"]: row["idx"] for row in prompt["candidates"]}
            assert set(candidates) == set(observations)
            # The judge decides comparability and deliberately returns older readings first.
            return json.dumps({"keep": [candidates[observations[index]] for index in comparable]})

        service = HybridRetrievalService(
            memory,
            config=RetrievalConfig(query_expansion_enabled=False),
            llm_provider_bridge=SimpleNamespace(chat=decide),
        )
        port = SimpleNamespace(
            build_query=build_query,
            query=service.query,
            get_canonical_names=AsyncMock(return_value={}),
        )
        context = ToolExecutionContext(
            agent_id="test",
            env_vars={"user_id": "local_user"},
            capabilities=ToolCapabilities(
                memory_query=port, personal_retrieval=personal_port(port)
            ),
        )
        result = await MemoryQueryTool().execute({"query": question, "limit": 2}, context)
        assert result.success, result.error
        recall = result.data["recall"]
        assert seen == ["memory:hybrid_retrieval_intent", "memory:grounding_filter"]
        refs = [item["memory_ref"] for item in recall["findings"]]
        if comparable:
            assert refs == ["observation-1", "observation-0"]
            assert recall["answering_hints"]["latest_observation_scope"] == "retrieved_records"
            assert not recall["insufficient_evidence"]
        else:
            assert refs == []
            assert recall["answering_hints"]["latest_observation_scope"] == "unresolved"
            assert recall["insufficient_evidence"]
        assert recall["answering_hints"]["must_not_claim_current_state"]
        assert not recall["coverage"]["can_claim_total"]
    finally:
        await memory.shutdown()
