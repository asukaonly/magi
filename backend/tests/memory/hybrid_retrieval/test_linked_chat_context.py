"""Linked turns reach the actual personal retrieval surface only as governed context."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.personal_retrieval import personal_port
from magi.events.events import Event, EventTypes
from magi.memory.event_contracts import normalize_runtime_event
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.recall_events import attach_linked_chat_context
from magi.memory.retrieval_projection import project_historical_recall
from magi.memory.tool_context_historical import compact_historical_recall


def _row(key, *, turn_id="before", assistant=False):
    return {
        "event_id": key, "source": "chat", "turn_id": turn_id, "session_id": "history", "user_id": "u1",
        "timestamp": 1700000000 + int(assistant), "author_type": "assistant" if assistant else "user",
        "content": "选了哪种颜色？" if assistant else "我在小镇上捏了一只茶壶。",
        "l1_retrieval_scope": "conversation_only" if assistant else "fact_authoritative",
        "evidence_class": "assistant_freeform" if assistant else "user_self_report",
        "chat_relation": "answers", "chat_direction": "earlier",
    }


def _memory():
    return SimpleNamespace(
        linked_chat_events=AsyncMock(return_value={"seed": [_row("user"), _row("assistant", assistant=True)]}),
        l2=SimpleNamespace(db_path="unused", active_correction_evidence_event_ids=AsyncMock(return_value=set())),
    )


@pytest.mark.parametrize("read", [False, True])
async def test_personal_retrieval_and_rendering_follow_one_link(historical_memory, read):
    memory = historical_memory
    await memory.l1.store(normalize_runtime_event(Event(
        type=EventTypes.USER_MESSAGE, source="chat", event_id="seed", timestamp=1700000400.0,
        data={"user_id": "u1", "session_id": "history", "turn_id": "after", "content": "我挑了孔雀蓝。"},
    )))
    memory.linked_chat_events = _memory().linked_chat_events
    service = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    personal = personal_port(SimpleNamespace(query=service.query, get_canonical_names=AsyncMock(return_value={})))
    request = RetrievalQuery(
        query="孔雀蓝", query_mode="episode_recall", user_id="u1", is_local_llm=False,
        read_event_id="seed" if read else None,
    )
    data = await personal.retrieve(request, source_scope={}, retrieval_policy="memory_only", context=None)
    recall = data["recall"]
    hit = next(item for item in recall["findings"] if item["memory_ref"] == "seed")
    related = [row for row in hit["conversation_context"] if row.get("chat_relation")]
    assert [(item["memory_ref"], item["author_type"]) for item in related] == [
        ("user", "user"), ("assistant", "assistant"),
    ]
    rendered = compact_historical_recall(recall, max_items=8, max_text_chars=300)
    assert "我在小镇上捏了一只茶壶" in rendered and "speaker=assistant" in rendered
    assert "possibly related turn" in rendered
    memory.linked_chat_events.assert_awaited_once_with(
        user_id="u1", event_ids=["seed"], limit_per_event=1, is_local_llm=False,
    )


@pytest.mark.parametrize("restriction", ["owner", "session", "deleted", "private", "time", "scope", "corrected", "error"])
async def test_linked_pair_must_be_complete_and_authorized(restriction):
    memory = _memory()
    request = RetrievalQuery(query="孔雀蓝", query_mode="episode_recall", user_id="u1", is_local_llm=False)
    anchor = {**_row("seed", turn_id="after"), "timestamp": 1700000300}
    payload = RetrievalPayload(l1_events=[anchor])
    second = memory.linked_chat_events.return_value["seed"][1]
    if restriction == "owner":
        second["user_id"] = "other"
    elif restriction == "session":
        second["session_id"] = "other"
    elif restriction == "deleted":
        second["deleted_at"] = 1700000300
    elif restriction == "private":
        second["exclude_from_llm"] = True
    elif restriction == "time":
        request.time_range = {"start": 1700000001}
    elif restriction == "corrected":
        memory.l2.active_correction_evidence_event_ids.return_value = {"assistant"}
    elif restriction == "error":
        memory.linked_chat_events.side_effect = RuntimeError("index unavailable")
    scope = RetainedSourceScope(("test",), lambda item: restriction != "scope" or item["event_id"] != "assistant")
    with bind_retained_scope(scope):
        await attach_linked_chat_context(memory, payload, request)
    assert payload.l1_events == [anchor]
    assert not payload.l1_evidence_bundles


async def test_links_are_hit_specific_and_cannot_promote_assistant_claims():
    memory = _memory()
    request = RetrievalQuery(query="颜色", query_mode="exact_fact", user_id="u1", is_local_llm=True)
    seed = {**_row("seed", turn_id="after"), "content": "我挑了孔雀蓝。"}
    other = {**_row("other", turn_id="later"), "content": "今天是个晴天。"}
    payload = RetrievalPayload(
        l1_events=[seed, other],
        l1_evidence_bundles=[{"hit_event_ids": ["seed", "other"], "answer_events": [other]}],
    )
    await attach_linked_chat_context(memory, payload, request)
    projected = project_historical_recall(payload=payload, request=request)
    contexts = {row["memory_ref"]: [item["memory_ref"] for item in row["conversation_context"]]
                for row in projected.findings}
    assert contexts["other"] == ["other"]
    assert set(contexts["seed"]) == {"other", "user"}
    assert memory.linked_chat_events.await_args.kwargs["is_local_llm"] is True
