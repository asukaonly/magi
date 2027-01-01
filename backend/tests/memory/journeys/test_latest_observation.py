"""Compare scripted and opt-in live judgments through the same chat memory tool."""

from __future__ import annotations

from _shared.memory_events import projected_event
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from _shared.memory_stores import build_memory_store
from _shared.personal_retrieval import personal_port
from _shared.capability_tools import invoke_tool
from magi.core.tool_capabilities import ToolCapabilities
from magi.memory.hybrid_retrieval.models import RetrievalConfig
from magi.memory.hybrid_retrieval.router import build_query
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.core.tool_context import ToolExecutionContext


async def link_station_names(memory):
    """Seed the catalog identity required to resolve two different station names."""
    entity_id = "place:west-bridge"
    await memory.l2_entity_catalog.upsert_entity(
        entity_id=entity_id, entity_type="place", canonical_name="西桥测站",
    )
    await memory.l2_entity_catalog.add_alias(entity_id=entity_id, alias_text="西桥站", confidence=1)
    await memory.l1.write_event_entities([(f"observation-{i}", entity_id, "place", 1.0) for i in range(3)])


OBSERVATIONS = [
    (
        "What was the latest air temperature recorded at Harbor station?",
        "station",
        "weather_station",
        [
            "Harbor station air temperature was 17 degrees.",
            "The outside thermometer at Harbor station registered 21 degrees.",
            "Harbor station water temperature was 9 degrees.",
            "Valley station air temperature was 30 degrees.",
        ],
        {0: "17 degrees", 1: "21 degrees"},
        None,
    ),
    (
        "西桥站最近一次记录的空气温度是多少？",
        "测站",
        "weather_station",
        [
            "西桥测站记录的空气温度为十七度。",
            "西桥测站的室外温度计显示二十一度。",
            "西桥测站的水温为九度。",
            "山顶测站的空气温度为三十度。",
        ],
        {0: "十七度", 1: "二十一度"},
        link_station_names,
    ),
    (
        "What was the latest air temperature recorded at Harbor station?",
        "station",
        "weather_station",
        ["Valley station air temperature was 30 degrees."],
        {},
        None,
    ),
    (
        "What was the last page count recorded for the Reed catalogue?",
        "catalogue",
        "field_notes",
        ["The Reed catalogue has a recorded page count of 64 pages."],
        {0: "64 pages"},
        None,
    ),
    (
        "What was the last recorded string length for the Lyra harp?",
        "harp",
        "field_notes",
        ["The string tension of the Lyra harp was measured at 45 newtons."],
        {},
        None,
    ),
    (
        "桦树苗最后一次记录的高度是多少？",
        "树苗",
        "field_notes",
        [
            "桦树苗的高度记录为八十厘米。",
            "桦树苗已经长到九十五厘米。",
            "桦树苗的树干直径是两厘米。",
            "枫树苗的高度是一百厘米。",
        ],
        {0: "八十厘米", 1: "九十五厘米"},
        None,
    ),
]

CONTROLS = [
    ("Find my receipt for the raincoat.", "search", False),
    ("查找标题叫《最近一次》的那篇笔记。", "search", False),
    ("Find my note about the canal; I do not need its most recent condition.", "search", False),
    ("How many invoices did I file?", "count", False),
    ("过去七天我一共记下了几笔咖啡开销？", "count", True),
    ("Find my notes about the pottery class from the past seven days.", "search", True),
]


async def query_memory(tmp_path, question, observations, bridge, *, source="field_notes", prepare=None, pages=None):
    memory = build_memory_store(
        persist_dir=str(tmp_path), enable_l0=False, enable_l2=True, enable_l3=False, enable_l4=False
    )
    await memory.initialize(start_workers=False)
    try:
        now = time.time()
        for position, content in enumerate(observations):
            event_id = f"observation-{position}"
            await memory.l1.store(
                projected_event(
                    event_type='SOURCE_EVENT', source=source, author_type="external", content=content,
                    user_id='local_user', event_id=event_id, correlation_id=event_id,
                    timestamp=now - (4 - position) * 86400,
                )
            )

        if prepare is not None:
            await prepare(memory)
        service = HybridRetrievalService(
            memory,
            config=RetrievalConfig(query_expansion_enabled=False),
            llm_provider_bridge=bridge,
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
        params = {"query": question, "limit": 2}
        result = await invoke_tool(MemoryQueryTool(), params, context)
        assert result.success, result.error
        if pages is not None:
            pages.append(result.data["recall"])
            offset = pages[0]["pagination"]["next_offset"]
            if offset is not None:
                page = await invoke_tool(MemoryQueryTool(), {**params, "page_offset": offset}, context)
                assert page.success, page.error
                pages.append(page.data["recall"])
        return result.data
    finally:
        await memory.shutdown()


def assert_latest_result(data, comparable):
    recall = data["recall"]
    refs = [finding["memory_ref"] for finding in recall["findings"]]
    assert refs == [f"observation-{index}" for index in reversed(comparable)]
    assert recall["answering_hints"]["latest_observation_scope"] == (
        "retrieved_records" if comparable else "unresolved"
    )
    assert recall["insufficient_evidence"] is (not comparable)
    assert recall["answering_hints"]["must_not_claim_current_state"]
    assert not recall["coverage"]["can_claim_total"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "subject", "source", "observations", "comparable", "prepare"), OBSERVATIONS
)
async def test_latest_visible_observation_through_memory_query(
    tmp_path, question, subject, source, observations, comparable, prepare
):
    calls = []

    async def decide(**kwargs):
        kind = kwargs["event_context"]["request_kind"]
        calls.append(kind)
        if kind == "memory:hybrid_retrieval_intent":
            return json.dumps(
                {
                    "query_mode": "exact_fact",
                    "content_query": subject,
                    "recall_shape": {"domain_hint": "unknown", "operation": "latest_observation"},
                }
            )
        prompt = json.loads(kwargs["messages"][0]["content"])
        assert prompt["query"] == question and prompt["operation"] == "latest_observation"
        candidates = prompt["candidates"]
        assert [item["content"] for item in candidates] == observations
        assert all("when" not in item for item in candidates)
        return json.dumps({
            "series": [{"subject": subject, "property": "reading", "readings": [
                {"idx": i + 1, "value": value} for i, value in comparable.items()
            ]}] if comparable else [],
            "excluded": [i + 1 for i in range(len(observations)) if i not in comparable],
        })

    data = await query_memory(
        tmp_path,
        question,
        observations,
        SimpleNamespace(chat=decide),
        source=source, prepare=prepare,
    )
    assert calls == ["memory:hybrid_retrieval_intent", "memory:grounding_filter"]
    assert_latest_result(data, comparable)


@pytest_asyncio.fixture
async def live_bridge():
    if os.environ.get("MAGI_LIVE_OBSERVATION_EVAL") != "1":
        pytest.skip("Explicit live observation evaluation required")
    from magi.llm.openai import OpenAIAdapter
    from magi.llm.provider_bridge import LLMProviderBridge

    base_url = os.environ.get("MAGI_EVAL_BASE_URL")
    model = os.environ.get("MAGI_EVAL_MODEL")
    assert base_url and model, "Set MAGI_EVAL_BASE_URL and MAGI_EVAL_MODEL for the live evaluation"
    adapter = OpenAIAdapter(
        api_key=os.environ.get("MAGI_EVAL_API_KEY", ""), model=model, base_url=base_url
    )
    try:
        yield LLMProviderBridge(adapter)
    finally:
        await adapter._client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "subject", "source", "observations", "comparable", "prepare"), OBSERVATIONS
)
async def test_live_latest_observation(
    tmp_path, live_bridge, question, subject, source, observations, comparable, prepare
):
    data = await query_memory(
        tmp_path,
        question,
        observations,
        live_bridge,
        source=source, prepare=prepare,
    )
    trace = data["debug"]["retrieval_trace"]
    recall = data["recall"]
    print(
        "LATEST_OBSERVATION",
        json.dumps(
            {
                "query": question,
                "operation": trace.get("recall_shape", {}).get("operation"),
                "grounding": trace.get("grounding_filter"),
                "answerability": recall["answerability"],
                "refs": [item["memory_ref"] for item in recall["findings"]],
            },
            ensure_ascii=False,
        ),
    )
    assert_latest_result(data, comparable)


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "operation", "rolling_week"), CONTROLS)
async def test_live_observation_controls(tmp_path, live_bridge, question, operation, rolling_week):
    data = await query_memory(
        tmp_path, question, ["I filed an invoice for the coffee shop."], live_bridge
    )
    trace = data["debug"]["retrieval_trace"]
    actual = trace.get("recall_shape", {}).get("operation")
    dates = trace.get("resolved_time_range") or {}
    print(
        "OBSERVATION_CONTROL",
        json.dumps({"query": question, "operation": actual, "range": dates}, ensure_ascii=False),
    )
    assert actual == operation
    if rolling_week:
        assert dates.get("start") is not None and dates.get("end") is not None
        assert dates["end"] - dates["start"] == pytest.approx(7 * 86400, abs=1)
    else:
        assert not dates


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["search", "latest_observation"])
@pytest.mark.parametrize(
    ("observations", "linked_alias", "partial"),
    [
        (["Valley station air temperature was 30 degrees."], False, True),
        (["Valley station air temperature was 30 degrees."] * 2, False, True),
        (["Harbor station air temperature was 17 degrees."], False, False),
        (["Old Pier air temperature was 17 degrees."], True, False),
        (["Old Pier air temperature was 17 degrees."], False, True),
    ],
)
async def test_named_fact_needs_subject_evidence_on_the_selected_original(
    tmp_path, observations, linked_alias, partial, operation,
):
    question = "What was the latest air temperature recorded at Harbor station?"
    # Hold the captured plan constant across the two operations.
    intent = json.loads((Path(__file__).parent / "fixtures/harbor_named_fact_intent.json").read_text())
    intent["recall_shape"]["operation"] = operation
    calls = []

    async def decide(**kwargs):
        calls.append(kwargs["event_context"]["request_kind"])
        if calls[-1] == "memory:grounding_filter":
            # Deliberately endorse the first reading even for a different subject.
            first = json.loads(kwargs["messages"][0]["content"])["candidates"][0]
            assert bool(first.get("subject_link")) is linked_alias
            if operation == "search":
                assert ("subject_link" in kwargs["system_prompt"]) is linked_alias
            value = "30 degrees" if "Valley" in first["content"] else "17 degrees"
            if operation == "latest_observation":
                return json.dumps({
                    "series": [{"subject": "Harbor", "property": "air", "readings": [{"idx": 1, "value": value}]}],
                    "excluded": list(range(2, len(observations) + 1)),
                })
            return json.dumps({"complete": True, "usable": True, "support": [
                {"idx": 1, "value": value, "format": "text", "slot": 1, "relation": "direct"},
            ]})
        return json.dumps(intent)

    async def add_published_alias(memory):
        entity_id = "place:harbor"
        await memory.l2_entity_catalog.upsert_entity(
            entity_id=entity_id, entity_type="place", canonical_name="Old Pier",
        )
        await memory.l2_entity_catalog.add_alias(entity_id=entity_id, alias_text="Harbor station", confidence=1)
        await memory.l1.write_event_entities([("observation-0", entity_id, "place", 1.0)])

    data = await query_memory(
        tmp_path, question, observations, SimpleNamespace(chat=decide),
        prepare=add_published_alias if linked_alias else None,
    )
    recall = data["recall"]
    assert calls == ["memory:hybrid_retrieval_intent", "memory:grounding_filter"]
    assert recall["findings"]
    assert recall["insufficient_evidence"] is partial
    assert recall["answerability"] == ("partial" if partial else "sufficient")
    if partial:
        assert recall["answering_hints"]["subject_evidence_unconfirmed"]
        assert not recall["answering_hints"]["prefer_direct_findings"]
        assert "30 degrees" not in recall["summary"]


@pytest.mark.asyncio
async def test_ordinary_document_search_can_return_a_related_original(tmp_path):
    question = "Find my notes from the pottery class."
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({
        "query_mode": "exact_fact", "recall_shape": {"domain_hint": "unknown", "operation": "search"},
        "content_query": "pottery class notes",
        "semantic_frame": {"query_family": "lookup", "subject_scope": "none", "subject_mentions": []},
    })))
    data = await query_memory(tmp_path, question, ["Pottery class notes: finish the glaze tomorrow."], bridge)
    # A second intent-shaped response does not review any fact.
    assert data["recall"]["answerability"] == "unreviewed"
    assert data["recall"]["findings"][0]["statement"] == "Pottery class notes: finish the glaze tomorrow."
    assert not data["recall"]["answering_hints"].get("subject_evidence_unconfirmed")


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "records", "new_value"), [
    ("枫林社区还书柜的取件密码是什么？",
     ["枫林社区还书柜的取件密码是 8210。", "枫林社区归还书籍的取件码改为 6142。",
      "石桥社区还书柜的取件密码是 8020。"], "6142"),
    ("What was the latest electricity meter reading at North Workshop?",
     ["The electricity meter reading at North Workshop was 118 units.",
      "At North Workshop the power gauge showed 128 kWh.",
      "The electricity meter reading at South Workshop was 130 units."], "128"),
    ("上次记录的工作室电表读数是多少？",
     ["工作室电表读数是 412。", "工作室电表显示 500。", "办公室电表读数是 550。"], "500"),
    ("上次记录的工作室电表读数是多少？",
     ["工作室电表读数是 412。", "Maintenance entry. " * 230 + "工作室电表读数是 766。"], "766"),
    ("上次记录的工作室电表读数是多少？",
     ["工作室电表读数是 412。", "工作室电表读数" + " " * 30 + "是 76543。"], "76543"),
    ("上次记录的工作室电表读数是多少？",
     ["工作室电表读数是 412。工作室电表读数是 413。", "工作室电表读数是 550。工作室电表读数是 550。"], "550"),
])
async def test_no_model_retrieves_observations_without_certifying_recency(tmp_path, question, records, new_value):
    pages = []
    await query_memory(tmp_path, question, records, None, pages=pages)
    for recall in pages:
        assert recall["answerability"] == "unreviewed" and recall["insufficient_evidence"]
        assert not recall["answering_hints"].get("prefer_direct_findings")
        assert "latest_observation_scope" not in recall["answering_hints"]
        assert 0 < len(recall["findings"]) <= 2
    originals = [row["statement"] for page in pages for row in page["findings"]]
    assert all(text in records for text in originals)
    assert any(new_value in text for text in originals)


@pytest.mark.asyncio
async def test_newest_readings_cannot_fall_back_to_a_confident_older_answer(tmp_path):
    records = ["工作室电表读数是 412。", "工作室电表读数是 834。工作室电表读数是 835。"]
    data = await query_memory(tmp_path, "上次记录的工作室电表读数是多少？", records, None)
    assert data["recall"]["insufficient_evidence"]
    assert data["recall"]["findings"][0]["memory_ref"] == "observation-1"


@pytest.mark.asyncio
async def test_newest_reading_exceeding_the_answer_window_stays_unresolved(tmp_path):
    records = ["工作室电表读数是 412。", "风" * 4300 + "。工作室电表读数是 76543。"]
    data = await query_memory(tmp_path, "上次记录的工作室电表读数是多少？", records, None)
    assert data["recall"]["coverage"]["reason"] == "answer_anchor_exceeds_window"
    assert data["recall"]["insufficient_evidence"]
    assert not data["recall"]["findings"]
