"""Bound history to the accepted source turns, including across deferred analysis."""

from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_stores import build_memory_store
from _shared.post_turn_service import PostTurnUnderstandingService
from magi.agent.post_turn_outcomes import AcceptedConversationOutcome
from magi.chat.projector import ChatProjector
from magi.llm.window_budget import estimate_text_tokens
from magi.memory.chat_turn_links import ChatTurnLink
from magi.memory.event_translation import translate
from magi.memory.l0.attention_update_scheduler import AcceptedL0AttentionTurn
from magi.memory.post_turn_history import PostTurnHistory, load_post_turn_history
from magi.memory.unified_store import MemoryStoreTuning
from magi.personality import interaction_batch_analyzer as analyzer
from magi.personality.interaction_links import build_link_view
from magi.personality.interaction_persistence import decode_interaction_analysis, encode_interaction_analysis


@pytest.fixture
async def memory(tmp_path):
    store = build_memory_store(
        persist_dir=str(tmp_path / "memory"), memory_db_path=str(tmp_path / "memory.db"),
        l1_db_path=str(tmp_path / "l1.db"), enable_l0=True, enable_l2=False, enable_l3=False, enable_l4=False,
        tuning=MemoryStoreTuning(enable_l1_vectors=False, enable_l2_vectors=False, async_embeddings=False),
    )
    await store.initialize(start_workers=False)
    try:
        yield store
    finally:
        await store.shutdown()


async def _project(memory, index, private=False):
    bus = AsyncMock()
    projector = ChatProjector(event_bus=bus)
    ids = []
    for i, project in enumerate((projector.project_user_message, projector.project_assistant_message)):
        await project(
            user_id="owner", session_id="session", turn_id=f"chat-{index}",
            message_id=f"message-{index}-{i}", created_at_ms=(100 + index * 10 + i) * 1000,
            content=f"{'question' if i == 0 else 'reply'} {index}",
            **({"standalone_text": True} if i == 0 else {}),
        )
        event = translate(bus.publish.await_args.args[0])
        if private and i == 1:
            event = replace(event, metadata_json={"exclude_from_llm": True})
        ids.append((await memory.ingest_event(event))["event_id"])
    return ids


def _bridge(**extra):
    row = {
        "turn_id": "outcome:accepted", "engagement": "medium", "satisfaction": "neutral",
        "sentiment": 0.2, "complexity": 0.1, "outcome": "success", **extra,
    }
    return SimpleNamespace(
        llm=SimpleNamespace(base_url="https://example.org"),
        chat=AsyncMock(return_value=json.dumps({"turns": [row], "attention_actions": []})),
    )


async def test_earlier_window_is_anchored_and_privacy_checked_for_actual_model(memory, monkeypatch):
    for n in range(9):
        await _project(memory, n, private=n == 4)
    history = await load_post_turn_history(
        memory, user_id="owner", session_id="session", persona_id="q",
        verify=AsyncMock(return_value=True), current=("chat-7",), cutoff=None,
    )
    assert history is not None
    assert [u["turn_id"] for u, _ in history.earlier] == [f"chat-{n}" for n in range(2, 7)]
    bridge = _bridge(link=["H4", "answers", "question 7", "reply 2"])
    raw = json.loads(bridge.chat.return_value)
    raw["attention_actions"] = [
        {"action": "add", "kind": "focus", "summary": "historical detail",
         "source_turn_ids": ["outcome:accepted", alias]} for alias in ("H4", "B1", "foreign")
    ]
    bridge.chat.return_value = json.dumps(raw)
    monkeypatch.setattr(analyzer, "_resolve_analysis_bridge", lambda: bridge)
    batch = (AcceptedL0AttentionTurn("owner", "session", "outcome:accepted", "question 7", "reply 7", 0),)
    result = await analyzer.analyze_interaction_batch(batch, current_attention=[], history=history)
    assert result is not None
    msg = json.loads(bridge.chat.await_args.kwargs["messages"][0]["content"])
    assert msg["Earlier"] == [
        [f"H{4-j}", f"question {n}", f"reply {n}"] for j, n in enumerate((2, 3, 5, 6))
    ]
    assert result.chat_links == (ChatTurnLink("chat-7", "chat-2", "answers"),)
    assert not result.attention_actions and not result.turn_analyses["outcome:accepted"].memory_observations
    persisted = encode_interaction_analysis(result, snapshot={})
    assert "question 2" not in json.dumps(persisted) and "reply 2" not in json.dumps(persisted)
    assert decode_interaction_analysis(persisted, batch=batch).chat_links == result.chat_links
    recent = await load_post_turn_history(
        memory, user_id="owner", session_id="session", persona_id="q",
        verify=AsyncMock(return_value=True), current=("chat-7",), cutoff=150.0,
    )
    assert recent is not None and [u["turn_id"] for u, _ in recent.earlier] == ["chat-6"]


async def test_shared_batch_can_link_without_l0_seed_or_l2(memory, monkeypatch):
    ids = await _project(memory, 0)
    await _project(memory, 1)
    await _project(memory, 2)
    bridge = _bridge(link=["H2", "resumes", "question 2", "reply 0"])
    monkeypatch.setattr(analyzer, "_resolve_analysis_bridge", lambda: bridge)
    service = PostTurnUnderstandingService(unified_memory=memory, self_memory=None, verify_exchange=AsyncMock(return_value=True))
    outcome = AcceptedConversationOutcome(
        "outcome:accepted", "chat-2", "owner", "session", "question 2", "reply 2",
        memory.memory_operation_epoch(), 121.0, incoming_fact_kind="user_message",
        execution_mode="agent_run", immediate=True, persona_id="q",
    )
    try:
        assert await service.admit(outcome)
        await service.scheduler.wait_idle(timeout_seconds=5)
        bridge.chat.assert_awaited_once()
        linked = await memory.linked_chat_events(user_id="owner", event_ids=[ids[0]])
        assert [r["content"] for r in linked[ids[0]]] == ["question 2", "reply 2"]
        assert (await memory.l0.get_attention_snapshot("session"))["items"] == []
    finally:
        await service.shutdown(flush=False)


def test_aliases_require_an_earlier_visible_target_and_bounded_json():
    pairs = tuple(
        ({"turn_id": str(i), "content": 'start' + '对话\\\n"' * 2000 + 'end'},
         {"turn_id": str(i), "content": f"reply-{i}"}) for i in range(5)
    )
    view = build_link_view(PostTurnHistory(("a", "b", "c"), pairs), local=True)
    assert view is not None
    assert estimate_text_tokens(json.dumps({"Earlier": view.earlier}, ensure_ascii=False)) <= 1024
    refs = view.earlier
    assert len(refs) == 5
    for ref in refs:
        assert estimate_text_tokens(json.dumps(ref, ensure_ascii=False)) <= 128
        assert ref[1].startswith("start") and ref[1].endswith("end") and ref[2].startswith("reply-")
    batch = tuple(
        AcceptedL0AttentionTurn("owner", "s", key, f"question {key}", "answer", 0)
        for key in ("a", "b", "c")
    )
    assert view.resolve([
        {"link": ["B1", "answers", "question a", "question a"]},
        {"link": ["B1", "continues", "question b", "question a"]},
        {"link": ["H5", "resumes", "question c", "reply-0"]},
    ], batch, analyzer._batch_excerpts(batch)) == (
        ChatTurnLink("b", "a", "continues"), ChatTurnLink("c", "0", "resumes"),
    )
    for bad in (
        ["B2", "answers", "question a", "question b"], ["H6", "answers", "question a", "reply-0"],
        ["H1", "unsure", "question a", "reply-4"], ["H1", "answers", "invented", "reply-4"],
        ["H1", "answers", "question a", "reply-3"], ["H1", "answers", "question a", "reply"],
        ["a", "resumes"], [], {}, None,
    ):
        assert view.resolve([{"link": bad}, {}, {}], batch, analyzer._batch_excerpts(batch)) == ()
    assert build_link_view(PostTurnHistory(("only",), ()), local=False) is None


async def test_withdrawal_while_waiting_for_model_budget_blocks_dispatch(memory, monkeypatch):
    from magi.llm import background_budget
    from magi.llm.provider_bridge import LLMProviderBridge

    old = await _project(memory, 0)
    await _project(memory, 1)
    history = await load_post_turn_history(
        memory, user_id="owner", session_id="session", persona_id="q",
        verify=AsyncMock(return_value=True), current=("chat-1",), cutoff=None,
    )
    assert history and history.earlier
    invoke = AsyncMock()
    bridge = LLMProviderBridge(SimpleNamespace(
        is_plugin_provider=True, model_name="test", invoke_response=invoke,
    ))
    monkeypatch.setattr(analyzer, "_resolve_analysis_bridge", lambda: bridge)

    async def check(_kind):
        await memory.forget_source_event(old[1])
        return SimpleNamespace(allowed=True)

    guard = SimpleNamespace(check=AsyncMock(side_effect=check))
    monkeypatch.setattr(background_budget, "get_background_llm_budget_guard", lambda: guard)
    batch = (AcceptedL0AttentionTurn("owner", "session", "outcome:accepted", "question 1", "reply 1", 0),)
    assert await analyzer.analyze_interaction_batch(batch, current_attention=[], history=history) is None
    guard.check.assert_awaited_once()
    assert not await memory.l1.get_active_event(old[1])
    invoke.assert_not_awaited()

def test_link_quotes_must_exist_in_both_the_original_and_the_visible_excerpt():
    pair = ({"turn_id": "old", "content": "left" + "x" * 800 + "right"}, {"content": "reply"})
    view = build_link_view(PostTurnHistory(("new",), (pair,)), local=True)
    assert view is not None
    batch = (AcceptedL0AttentionTurn("owner", "s", "new", "start" + "x" * 900 + "hidden" + "y" * 900, "ok", 0),)
    shown = analyzer._batch_excerpts(batch)
    assert "hidden" not in shown[0]["user_message"]
    assert "xx…xx" in view.earlier[0][1]
    for source, target in [("hidden", "left"), ("start", "xx…xx")]:
        assert not view.resolve([{"link": ["H1", "continues", source, target]}], batch, shown)
    assert view.resolve([{"link": ["H1", "continues", "start", "right"]}], batch, shown)


async def test_prior_history_cannot_cross_personas_or_outlive_authorship(memory):
    for n in range(3):
        await _project(memory, n)
    allowed = {"chat-0": "other", "chat-1": "seven"}

    async def verify(persona, pairs):
        ((user, reply),) = pairs
        return user["turn_id"] == reply["turn_id"] and allowed[user["turn_id"]] == persona

    async def read(persona, check):
        return await load_post_turn_history(
            memory, user_id="owner", session_id="session", current=("chat-2",), cutoff=None,
            persona_id=persona, verify=check,
        )

    assert not (await read("seven", None)).earlier
    assert not (await read(None, verify)).earlier
    assert not (await read("same-name", verify)).earlier
    view = await read("seven", verify)
    assert [u["turn_id"] for u, _ in view.earlier] == ["chat-1"]
    await view.recheck(False, frozenset({"chat-1"}))
    allowed["chat-1"] = "other"
    with pytest.raises(RuntimeError, match="transcript authorization"):
        await view.recheck(False, frozenset({"chat-1"}))
