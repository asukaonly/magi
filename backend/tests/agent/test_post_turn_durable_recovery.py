"""Exercise accepted chat handoff and recovery against real SQLite stores."""

from __future__ import annotations

from _shared.accepted_chat_outcome import COMMITTED_EXIT_CODE, accept_chat_outcome, commit_first_delivery, exit_after_chat_acceptance
from _shared.chat_inputs import accept_chat_input
from _shared.memory_stores import build_memory_store

import asyncio
from dataclasses import replace
from datetime import datetime
import json
import multiprocessing
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.config import get_config
import pytest_asyncio

from magi.agent.post_turn_understanding import PostTurnUnderstandingService
from magi.chat import ChatMessageRecord
from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
from magi.chat.contracts import ChatSessionRecord
from magi.chat.surface_writes import ChatSurfaceWriteService
from magi.memory.post_turn_contracts import PostTurnLeaseLost
from magi.core.sqlite import sqlite_connection_async
from magi.core.persistence_errors import PersistenceConflictError
from magi.llm import background_budget
from magi.llm.provider_bridge import LLMProviderBridge, ProviderResponse
from magi.config.memory_models import MemoryL4Settings
from magi.llm.usage_store import LLMUsageStore
from magi.memory.l0.attention import AttentionActionType, AttentionKind, AttentionUpdateAction
from magi.memory.unified_store import MemoryStoreTuning
from magi.personality.interaction_analyzer import DEFAULT_ANALYSIS, InteractionObservation
from magi.personality.interaction_batch_analyzer import BatchInteractionAnalysis
from magi.personality import interaction_batch_analyzer
from magi.personality.loader import PersonalityConfig
from magi.personality.self_memory import SelfMemory
from magi.personality.session_state import SessionStateShift


async def _sql(path, statement, params=()):
    async with sqlite_connection_async(str(path)) as db:
        rows = await db.execute_fetchall(statement, params)
        await db.commit()
        return [tuple(row) for row in rows]


async def _open_memory(paths):
    memory = build_memory_store(
        persist_dir=str(paths.memory_dir), memory_db_path=str(paths.memory_db_path),
        enable_l0=True, enable_l1=False, enable_l2=True, enable_l3=False, enable_l4=True,
        memory_config_getter=lambda: SimpleNamespace(l4=MemoryL4Settings(), l0=SimpleNamespace(
            attention_update_turn_threshold=1, attention_update_idle_seconds=30,
            attention_update_max_delay_seconds=90,
        )),
        tuning=MemoryStoreTuning(enable_l1_vectors=False, enable_l2_vectors=False,
                                enable_l3_vectors=False, enable_l4_vectors=False,
                                async_embeddings=False, enable_l3_llm_summary=False),
    )
    await memory.initialize()
    return memory


@pytest_asyncio.fixture
async def runtime(runtime_paths_with_schema, monkeypatch):
    paths = runtime_paths_with_schema
    monkeypatch.setattr("magi.personality.self_memory.get_runtime_paths", lambda: paths)
    persona = SelfMemory("test", persona_id="original", personality_config=PersonalityConfig(name="test"))
    await persona.init()
    memory = await _open_memory(paths)
    calls = []
    analysis_started = asyncio.Event()

    async def analyze(batch, **kwargs):
        analysis_started.set()
        calls.append(tuple(turn.turn_id for turn in batch))
        observations = [
            InteractionObservation("task_preference", {
                "task_scope": "reports", "dimension": "", "operation": "set",
                "evidence_text": "From now on, keep answers brief in reports.",
                "confidence": 0.9,
            }),
            InteractionObservation("profile_signal", {
                "trait_family": "preference_profile", "trait_name": "preference.length", "trait_value": "brief",
                "evidence_text": "keep answers brief", "confidence": 0.9,
            }),
        ]
        return BatchInteractionAnalysis(
            turn_analyses={
                turn.turn_id: replace(
                    DEFAULT_ANALYSIS,
                    memory_observations=observations,
                    session_state_shift=SessionStateShift(
                        state_tag="focused",
                        reason="User asked for brief answers.",
                        ttl_turns=2,
                    ),
                )
                for turn in batch
            },
            attention_actions=tuple(AttentionUpdateAction(
                action=AttentionActionType.ADD, kind=AttentionKind.CONSTRAINT,
                summary="The user prefers concise responses.", source_turn_ids=(turn.turn_id,),
            ) for turn in batch),
        )

    monkeypatch.setattr("magi.agent.post_turn_batch.analyze_interaction_batch", analyze)
    services = []

    def service(store=None, personality=None):
        result = PostTurnUnderstandingService(
            unified_memory=memory, self_memory=personality or persona,
            chat_store=store or ChatStore(db_path=str(paths.chat_db_path)),
        )
        services.append(result)
        return result

    yield SimpleNamespace(
        paths=paths, memory=memory, persona=persona, calls=calls, service=service, analysis_started=analysis_started,
    )
    for item in services:
        await item.shutdown(flush=False)
    await memory.shutdown()


@pytest.mark.asyncio
async def test_turning_point_depends_on_the_person_and_not_the_installed_language(runtime):
    from magi.personality.persona_seed import load_preset

    expected = load_preset("qihao", "zh").closeness_growth.turning_point
    for first in ("en", "zh"):
        memory = SelfMemory("qihao", persona_id="original", personality_config=load_preset("qihao", first))
        batch = runtime.service(personality=memory)._batches
        assert await batch._load_milestone_conditions(
            SimpleNamespace(state_memory_enabled=True), persona_id="original",
        ) == {"closeness_turning_point": expected}


@pytest.mark.asyncio
async def test_pasted_dialogue_cannot_unlock_a_persona_condition(runtime, monkeypatch):
    config = PersonalityConfig(name="test")
    config.closeness_growth.turning_point = "Resolved our disagreement"
    persona = SelfMemory("test", persona_id="original", personality_config=config)
    await persona.init()
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    service = runtime.service(store, personality=persona)
    key = "closeness_turning_point"

    async def propose(batch, *, milestone_conditions, **kwargs):
        assert milestone_conditions == {key: config.closeness_growth.turning_point}
        return BatchInteractionAnalysis(
            turn_analyses={t.turn_id: replace(DEFAULT_ANALYSIS, milestone_keys=[key]) for t in batch},
            attention_actions=(),
        )

    monkeypatch.setattr("magi.agent.post_turn_batch.analyze_interaction_batch", propose)
    text = "We have settled our disagreement."
    for quoted, message in [(True, "> " + text), (False, text)]:
        await accept_chat_outcome(store, suffix=str(quoted), text=message)
        await _drain(service)
        milestones = await persona.get_milestones(user_id="user")
        assert [m["title"] for m in milestones if m["title"] == key] == ([] if quoted else [key])


async def _drain(service):
    assert await service.recover_ready_once() > 0
    assert await service.scheduler.wait_idle(timeout_seconds=5)


@pytest.mark.asyncio
async def test_chat_wording_cannot_force_an_early_analysis_batch(runtime, monkeypatch):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    config = runtime.memory._memory_config_getter()
    config.l0.attention_update_turn_threshold = 2
    monkeypatch.setattr(runtime.memory, "_memory_config_getter", lambda: config)
    first = await accept_chat_outcome(store, suffix="example", text="Translate 'I meant the desktop app'.")
    service = runtime.service(store)
    assert await service.recover_ready_once() == 1
    assert service.scheduler.has_pending_work("session")
    second = await accept_chat_outcome(store, suffix="change", text="The venue is now Bremen.")
    await _drain(service)
    assert runtime.calls == [(first, second)]


@pytest.mark.asyncio
async def test_exhausted_background_budget_keeps_last_attempt_for_the_next_day(runtime, monkeypatch):
    now = datetime(2026, 4, 1, 12).timestamp()
    clock = SimpleNamespace(time=lambda: now)
    monkeypatch.setattr("magi_chat_storage.post_turn_outbox.time", clock)
    monkeypatch.setattr(background_budget, "time", clock)
    monkeypatch.setattr(
        "magi.agent.post_turn_batch.analyze_interaction_batch",
        interaction_batch_analyzer.analyze_interaction_batch,
    )
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    outcome_id = await accept_chat_outcome(store)
    service = runtime.service(store)
    monkeypatch.setattr(interaction_batch_analyzer, "_resolve_analysis_bridge", lambda: None)
    for _ in range(4):
        await _drain(service)
        now += 301

    usage = LLMUsageStore(runtime.paths.llm_usage_db_path)
    kind = "memory:shared_post_turn_understanding"
    foreground_usage = [("chat:response", 100), ("memory:hybrid_retrieval_intent", 50)]
    for request_kind, tokens in [(kind, 35), *foreground_usage]:
        await usage.record_call({
            "request_id": request_kind, "request_kind": request_kind, "created_at": now,
            "usage_available": True, "total_tokens": tokens,
        })
    guard = background_budget.BackgroundLLMBudgetGuard(usage_store=usage)
    monkeypatch.setattr(get_config().agent.memory, "background_llm_daily_token_budget", 35)
    monkeypatch.setattr(background_budget, "_budget_guard", guard)
    decision = await guard.check(kind)
    assert not decision.allowed and decision.used_tokens == 35

    invoke = AsyncMock(return_value=ProviderResponse(content="ok"))
    bridge = LLMProviderBridge(SimpleNamespace(
        is_plugin_provider=True, model_name="test", invoke_response=invoke,
    ))
    monkeypatch.setattr(interaction_batch_analyzer, "_resolve_analysis_bridge", lambda: bridge)
    for foreground, _ in foreground_usage:
        assert await bridge.chat("sys", [], event_context={"request_kind": foreground}) == "ok"
    assert invoke.await_count == 2
    invoke.reset_mock()

    await _drain(service)
    invoke.assert_not_awaited()
    assert await _sql(
        store.db_path, "SELECT state, attempt_count, next_attempt_at_ms, analysis_json FROM chat_post_turn_batches",
    ) == [("pending", 4, int(decision.reset_at * 1000), None)]
    assert await _sql(store.db_path, "SELECT outcome_id FROM chat_post_turn_outcomes") == [(outcome_id,)]
    assert await _sql(runtime.paths.growth_db_path, "SELECT total_interactions FROM relationships") == []
    await service.shutdown(flush=False)
    restarted = runtime.service()
    now = decision.reset_at - 0.001
    assert await restarted.recover_ready_once() == 0
    now = decision.reset_at
    invoke.return_value = ProviderResponse(content=json.dumps({
        "turns": [{
            "turn_id": outcome_id, "outcome": "success", "sentiment": 0.0,
            "engagement": "medium", "complexity": 0.3, "satisfaction": "neutral",
        }],
    }))
    await _drain(restarted)
    invoke.assert_awaited_once()
    assert invoke.await_args.kwargs["event_context"]["request_kind"] == kind
    assert await _sql(store.db_path, "SELECT outcome_id FROM chat_post_turn_outcomes") == []
    assert await _sql(runtime.paths.growth_db_path, "SELECT total_interactions FROM relationships") == [(1,)]


@pytest.mark.asyncio
async def test_acceptance_transaction_rolls_back_when_handoff_cannot_persist(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await _sql(store.db_path, """CREATE TRIGGER fail_intent BEFORE INSERT ON chat_post_turn_outcomes
        BEGIN SELECT RAISE(ABORT, 'synthetic intent failure'); END""")
    with pytest.raises(PersistenceConflictError, match="Chat storage constraint"):
        await accept_chat_outcome(store)
    assert await _sql(store.db_path, "SELECT message_id FROM chat_messages WHERE role='assistant'") == []
    assert await _sql(store.db_path, "SELECT * FROM chat_post_turn_outcomes") == []
    assert await _sql(store.db_path, "SELECT delivery_state FROM chat_user_turn_delivery") == [("admitted",)]


@pytest.mark.asyncio
async def test_restart_without_live_admission_uses_original_persona_and_checkpoints(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    outcome_id = await accept_chat_outcome(store)
    switched = SelfMemory("new", persona_id="switched", personality_config=PersonalityConfig(name="new"))
    await switched.init()
    service = runtime.service(personality=switched)
    await _drain(service)
    assert await service.get_status() == {"pending": 0, "claimed": 0, "failed": 0, "error_kinds": []}
    assert await _sql(runtime.paths.growth_db_path, "SELECT persona_id, total_interactions FROM relationships") == [("original", 1)]
    assert await _sql(runtime.paths.emotional_db_path, "SELECT persona_id, state_tag, ttl_turns FROM session_micro_states") == [("original", "focused", 2)]
    assert await _sql(runtime.paths.emotional_db_path, "SELECT persona_id, COUNT(*) FROM persona_outcome_receipts WHERE effect_kind='session_state' GROUP BY persona_id") == [("original", 1)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT outcome_id FROM l0_outcome_receipts") == [(outcome_id,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM l0_attention_items") == [(1,)]
    assert len(runtime.calls) == 1


@pytest.mark.asyncio
async def test_bootstrap_surface_write_is_not_an_interaction_but_real_reply_recovers(runtime, monkeypatch):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    now = int(time.time() * 1000)
    await store.upsert_session(ChatSessionRecord(
        session_id="session", user_id="user", title="", title_overridden=False, summary="",
        created_at_ms=now, updated_at_ms=now, last_message_at_ms=None, last_user_message_at_ms=None,
        last_message_preview="", last_user_message_preview="", message_count=0,
        archived_at_ms=None, deleted_at_ms=None,
    ))
    surface = ChatSurfaceWriteService()
    monkeypatch.setattr("magi.chat.surface_writes.get_chat_store", lambda: store)
    monkeypatch.setattr(surface, "_broadcast_upsert", AsyncMock())
    monkeypatch.setattr(surface, "_emit_bootstrap_notification", AsyncMock())
    message_id = await surface.persist_bootstrap_assistant_message(
        session_id="session", user_id="user", turn_id="bootstrap-opening",
        content="Hello, tell me how I can help.",
    )
    persisted = await store.get_message(message_id)
    assert persisted is not None and persisted.content_text == "Hello, tell me how I can help."
    assert await _sql(store.db_path, "SELECT * FROM chat_post_turn_outcomes") == []

    restarted_store = ChatStore(db_path=store.db_path)
    service = runtime.service(restarted_store)
    assert await service.recover_ready_once() == 0
    assert runtime.calls == []
    for path, table in (
        (runtime.paths.growth_db_path, "relationships"),
        (runtime.paths.emotional_db_path, "session_micro_states"),
        (runtime.paths.memory_db_path, "l0_outcome_receipts"),
        (runtime.paths.memory_db_path, "post_turn_effect_receipts"),
    ):
        assert await _sql(path, f"SELECT COUNT(*) FROM {table}") == [(0,)]

    outcome_id = await accept_chat_outcome(restarted_store)
    await _drain(service)
    assert runtime.calls == [(outcome_id,)]
    assert await _sql(runtime.paths.growth_db_path, "SELECT persona_id, total_interactions FROM relationships") == [("original", 1)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT outcome_id FROM l0_outcome_receipts") == [(outcome_id,)]


@pytest.mark.asyncio
async def test_accepted_background_handoff_retains_original_persona_and_recovers(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await accept_chat_outcome(store)
    service = runtime.service(store)
    await _drain(service)
    now = int(time.time() * 1000)
    await accept_chat_input(
        store, session_id="session", user_id="user", turn_id="background-turn",
        message_text="Continue this task in the background", created_at_ms=now, persona_id="original",
    )
    message = ChatMessageRecord(
        message_id="background-message", session_id="session", turn_id="background-turn", user_id="user",
        role="assistant", message_kind="assistant_final", content_text="Your task will continue in the background.",
        payload_json=json.dumps({"background_task_id": "task-one", "background_task_attempt": 2}),
        is_final=True, is_visible=True, created_at_ms=now, sequence_no=0,
        replaces_message_id=None, replaced_by_message_id=None, persona_id="original",
    )
    assert await commit_first_delivery(
        store,
        post_turn_source="conversation", turn_id="background-turn", messages=[message],
        attachment_payloads_by_message_id={}, trace_id=None, execution_mode="agent_run",
        ux_plan={}, response_mode="final_only", started_at_ms=now, completed_at_ms=now + 1,
    )
    await service.shutdown(flush=False)
    switched = SelfMemory("new", persona_id="switched", personality_config=PersonalityConfig(name="new"))
    await switched.init()
    restarted_store = ChatStore(db_path=store.db_path)
    pending = await restarted_store.list_ready_post_turn_outcomes()
    assert len(pending) == 1
    assert (pending[0]["persona_id"], pending[0]["task_id"], pending[0]["task_attempt"]) == ("original", "task-one", 2)
    await _drain(runtime.service(restarted_store, switched))
    assert len(runtime.calls) == 2
    assert await _sql(runtime.paths.growth_db_path, "SELECT persona_id, total_interactions FROM relationships") == [("original", 2)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT outcome_id FROM l0_outcome_receipts ORDER BY outcome_id") == [
        ("chat-message:assistant-one:accepted",), ("chat-message:background-message:accepted",),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_effect", ["l0", "personality", "observations"])
async def test_crash_after_effect_before_ack_reuses_frozen_analysis_exactly_once(runtime, monkeypatch, failed_effect):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await accept_chat_outcome(store, text="From now on, keep answers brief in reports.")
    original = store.settle_post_turn_effect

    async def crash(lease, effect):
        if effect.split(":")[0] == failed_effect:
            raise RuntimeError("synthetic sensitive detail must not reach status")
        await original(lease, effect)

    monkeypatch.setattr(store, "settle_post_turn_effect", crash)
    service = runtime.service(store)
    await _drain(service)
    assert (await service.get_status())["pending"] == 1
    assert await _sql(store.db_path, "SELECT last_error FROM chat_post_turn_batches") == [("RuntimeError",)]
    await service.shutdown(flush=False)
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET next_attempt_at_ms=0")
    await runtime.memory.shutdown()
    reopened_memory = await _open_memory(runtime.paths)
    reopened_persona = SelfMemory("test", persona_id="original", personality_config=PersonalityConfig(name="test"))
    await reopened_persona.init()
    restarted = PostTurnUnderstandingService(
        unified_memory=reopened_memory, self_memory=reopened_persona,
        chat_store=ChatStore(db_path=store.db_path),
    )
    try:
        await _drain(restarted)
    finally:
        await restarted.shutdown(flush=False)
        await reopened_memory.shutdown()
    assert (await restarted.get_status())["pending"] == 0
    assert len(runtime.calls) == 1
    assert await _sql(runtime.paths.growth_db_path, "SELECT total_interactions FROM relationships") == [(1,)]
    assert await _sql(runtime.paths.emotional_db_path, "SELECT persona_id, state_tag, ttl_turns FROM session_micro_states") == [("original", "focused", 2)]
    assert await _sql(runtime.paths.emotional_db_path, "SELECT COUNT(*) FROM persona_outcome_receipts WHERE effect_kind='session_state'") == [(1,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM l0_attention_items") == [(1,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT total_attempts FROM procedural_skills WHERE skill_category='task_preference'") == [(1,)]
    assert await _sql(runtime.paths.memory_db_path, """
        SELECT json_extract(effect_key, '$[2]'), json_extract(result_json, '$.skill_id') = skill_id
        FROM post_turn_effect_receipts CROSS JOIN procedural_skills
        WHERE skill_category = 'task_preference'
    """) == [("task_preference", 1)]
    assert not await _sql(runtime.paths.memory_db_path, "SELECT * FROM tom_trait_assertions")


@pytest.mark.asyncio
async def test_lease_exclusivity_expiry_and_retry_budget_survive_reopen(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    key = await accept_chat_outcome(store)
    second = ChatStore(db_path=store.db_path)
    leases = await asyncio.gather(store.claim_post_turn_batch((key,)), second.claim_post_turn_batch((key,)))
    assert sum(item is not None for item in leases) == 1
    first = next(item for item in leases if item)
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET lease_expires_at_ms=0")
    with pytest.raises(PostTurnLeaseLost):
        await store.ensure_post_turn_lease(first)
    assert not await store.finish_post_turn_batch(first)
    recovered = await second.claim_post_turn_batch((key,))
    assert recovered.attempt_count == 2
    assert not await store.finish_post_turn_batch(first)
    await second.finish_post_turn_batch(recovered, error="ModelUnavailable")
    assert not await store.list_ready_post_turn_outcomes()
    for expected_attempt in (3, 4, 5):
        await _sql(store.db_path, "UPDATE chat_post_turn_batches SET next_attempt_at_ms=0")
        reopened = ChatStore(db_path=store.db_path)
        lease = await reopened.claim_post_turn_batch((key,))
        assert lease.attempt_count == expected_attempt
        await reopened.finish_post_turn_batch(lease, error="ModelUnavailable")
    service = runtime.service()
    assert await service.get_status() == {"pending": 0, "claimed": 0, "failed": 1, "error_kinds": ["ModelUnavailable"]}
    assert not await store.list_ready_post_turn_outcomes()
    assert await service.retry_failed() == 1
    await _drain(service)
    assert (await service.get_status())["failed"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["hide", "delete", "clear"])
async def test_source_revocation_during_analysis_cannot_restore_effects(runtime, monkeypatch, mutation):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await accept_chat_outcome(store)
    entered, release = asyncio.Event(), asyncio.Event()
    original = __import__("magi.agent.post_turn_batch", fromlist=["analyze_interaction_batch"]).analyze_interaction_batch

    async def pause(*args, **kwargs):
        entered.set()
        await release.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr("magi.agent.post_turn_batch.analyze_interaction_batch", pause)
    service = runtime.service(store)
    await service.recover_ready_once()
    await asyncio.wait_for(entered.wait(), 5)
    if mutation == "hide":
        await _sql(store.db_path, "UPDATE chat_messages SET is_visible=0 WHERE role='assistant'")
    elif mutation == "delete":
        await _sql(store.db_path, "DELETE FROM chat_messages WHERE role='user'")
    else:
        await _sql(store.db_path, "DELETE FROM chat_sessions")
    release.set()
    assert await service.scheduler.wait_idle(timeout_seconds=5)
    assert await _sql(store.db_path, "SELECT * FROM chat_post_turn_outcomes") == []
    assert await _sql(store.db_path, "SELECT * FROM chat_post_turn_batches") == []
    assert await _sql(runtime.paths.growth_db_path, "SELECT * FROM relationships") == []
    assert await _sql(runtime.paths.memory_db_path, "SELECT * FROM l0_outcome_receipts") == []
    assert await runtime.service().recover_ready_once() == 0


@pytest.mark.asyncio
async def test_checkpoint_receipt_failure_rolls_back_memory_and_database(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await accept_chat_outcome(store)
    await _sql(runtime.paths.memory_db_path, """CREATE TRIGGER reject_checkpoint_receipt
        BEFORE INSERT ON l0_outcome_receipts BEGIN SELECT RAISE(ABORT, 'synthetic checkpoint failure'); END""")
    service = runtime.service(store)
    await _drain(service)
    assert await _sql(runtime.paths.memory_db_path, "SELECT * FROM l0_attention_items") == []
    assert await _sql(runtime.paths.memory_db_path, "SELECT * FROM l0_outcome_receipts") == []
    assert (await runtime.memory.l0.get_attention_snapshot("session"))["items"] == []
    assert await _sql(runtime.paths.growth_db_path, "SELECT * FROM relationships") == []
    assert await _sql(store.db_path, "SELECT settled_json FROM chat_post_turn_batches") == [("[]",)]
    await _sql(runtime.paths.memory_db_path, "DROP TRIGGER reject_checkpoint_receipt")
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET next_attempt_at_ms=0")
    await _drain(service)
    assert len(runtime.calls) == 1
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM l0_attention_items") == [(1,)]


@pytest.mark.asyncio
async def test_frozen_batch_membership_precedes_new_work_on_recovery(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    keys = (await accept_chat_outcome(store, suffix="one"), await accept_chat_outcome(store, suffix="two"))
    first = await store.claim_post_turn_batch(keys)
    await store.finish_post_turn_batch(first, error="ProcessingInterrupted")
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET next_attempt_at_ms=0")
    third = await accept_chat_outcome(store, suffix="three")
    assert await store.claim_post_turn_batch((keys[0], third)) is None
    await _drain(runtime.service())
    assert runtime.calls == [keys, (third,)]
    assert await _sql(runtime.paths.growth_db_path, "SELECT total_interactions FROM relationships") == [(3,)]


@pytest.mark.asyncio
async def test_crash_on_last_lease_becomes_visible_and_manual_retry_preserves_analysis(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    key = await accept_chat_outcome(store)
    lease = await store.claim_post_turn_batch((key,))
    frozen = {"synthetic": "analysis payload"}
    await store.save_post_turn_analysis(lease, frozen)
    await store.settle_post_turn_effect(lease, "l0")
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET attempt_count=5, lease_expires_at_ms=0")
    assert await ChatStore(db_path=store.db_path).list_ready_post_turn_outcomes() == []
    assert (await store.post_turn_status())["error_kinds"] == ["LeaseExpired"]
    assert await store.retry_failed_post_turn_batches() == 1
    restarted = await store.claim_post_turn_batch((key,))
    assert restarted.analysis == frozen
    assert restarted.settled == {"l0"}
    assert restarted.attempt_count == 1


@pytest.mark.asyncio
async def test_retry_reports_outcomes_while_preserving_whole_batches(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    keys = (await accept_chat_outcome(store, suffix="one"), await accept_chat_outcome(store, suffix="two"))
    lease = await store.claim_post_turn_batch(keys)
    await store.finish_post_turn_batch(lease, error="ModelUnavailable")
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET state='failed'")
    assert (await runtime.service(store).get_status())["failed"] == 2
    assert await runtime.service(store).retry_failed(limit=1) == 2
    assert (await store.post_turn_status())["pending"] == 2
    assert await store.claim_post_turn_batch((keys[0],)) is None


@pytest.mark.asyncio
async def test_renewal_failure_cancels_analysis_before_any_effect(runtime, monkeypatch):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await accept_chat_outcome(store)
    service = runtime.service(store)
    entered, cancelled = asyncio.Event(), asyncio.Event()

    async def suspended(*args, **kwargs):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def fail_renewal(lease):
        await entered.wait()
        raise sqlite3.OperationalError("synthetic renewal failure")

    monkeypatch.setattr("magi.agent.post_turn_batch.analyze_interaction_batch", suspended)
    monkeypatch.setattr(service._batches, "_renew_batch_lease", fail_renewal)
    await _drain(service)
    assert cancelled.is_set()
    assert await _sql(runtime.paths.growth_db_path, "SELECT * FROM relationships") == []
    assert await _sql(runtime.paths.memory_db_path, "SELECT * FROM l0_outcome_receipts") == []
    assert await _sql(store.db_path, "SELECT last_error FROM chat_post_turn_batches") == [("OperationalError",)]


@pytest.mark.asyncio
async def test_partial_observation_receipt_failure_rolls_back_only_uncommitted_target(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await accept_chat_outcome(store, text="From now on, keep answers brief in reports.")
    await _sql(runtime.paths.memory_db_path, """CREATE TRIGGER reject_task_receipt
        BEFORE INSERT ON post_turn_effect_receipts WHEN NEW.effect_key LIKE '%task_preference%'
        BEGIN SELECT RAISE(ABORT, 'synthetic task receipt failure'); END""")
    service = runtime.service(store)
    await _drain(service)
    assert await _sql(runtime.paths.memory_db_path, "SELECT total_attempts FROM procedural_skills WHERE skill_category='task_preference'") == []
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM tom_trait_assertions") == [(0,)]
    settled = json.loads((await _sql(store.db_path, "SELECT settled_json FROM chat_post_turn_batches"))[0][0])
    assert "l0" in settled and len(settled) == 2
    await _sql(runtime.paths.memory_db_path, "DROP TRIGGER reject_task_receipt")
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET next_attempt_at_ms=0")
    await _drain(service)
    assert len(runtime.calls) == 1
    assert await _sql(runtime.paths.memory_db_path, "SELECT total_attempts FROM procedural_skills WHERE skill_category='task_preference'") == [(1,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM tom_trait_assertions") == [(0,)]


def test_production_service_requires_durable_handoff():
    with pytest.raises(TypeError, match="chat_store"):
        PostTurnUnderstandingService(unified_memory=None, self_memory=None)
    with pytest.raises(ValueError, match="durable chat store"):
        PostTurnUnderstandingService(unified_memory=None, self_memory=None, chat_store=None)


@pytest.mark.asyncio
async def test_process_exit_after_acceptance_is_recovered_by_background_loop(runtime):
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    child = context.Process(target=exit_after_chat_acceptance, args=(str(runtime.paths.chat_db_path), writer))
    with reader, writer:
        child.start()
        writer.close()
        try:
            assert await asyncio.to_thread(reader.poll, 60), "Chat acceptance process did not initialize"
            assert reader.recv() == "ready"
            await asyncio.to_thread(child.join, 15)
            assert child.exitcode is not None, "Chat acceptance did not commit and exit within 15 seconds"
            assert child.exitcode == COMMITTED_EXIT_CODE, f"Unexpected chat acceptance exit: {child.exitcode}"
        finally:
            if child.is_alive():
                child.kill()
            await asyncio.to_thread(child.join)
            child.close()
    service = runtime.service()
    assert (await service.get_status())["pending"] == 1
    await service.start()

    await asyncio.wait_for(runtime.analysis_started.wait(), 5)
    assert await service.scheduler.wait_idle(timeout_seconds=5)
    status = await service.get_status()
    assert status["pending"] == status["claimed"] == 0
    assert await _sql(runtime.paths.growth_db_path, "SELECT total_interactions FROM relationships") == [(1,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM l0_attention_items") == [(1,)]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["global", "session", "assistant_message", "user_message"])
async def test_clear_marker_fences_before_physical_source_deletion(runtime, scope):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    key = await accept_chat_outcome(store)
    lease = await store.claim_post_turn_batch((key,))
    await store.save_post_turn_analysis(lease, {"synthetic": "frozen analysis"})
    if scope == "global":
        await _sql(store.db_path, "INSERT INTO chat_global_clear_intent VALUES ('global', 1, 1)")
    elif scope == "session":
        await _sql(store.db_path, "INSERT INTO chat_cleared_session_scopes VALUES ('session', 1)")
    else:
        role = "assistant" if scope == "assistant_message" else "user"
        await _sql(store.db_path, """INSERT INTO chat_cleared_message_scopes
            SELECT session_id, message_id, 1 FROM chat_messages WHERE role=?""", (role,))
    assert await _sql(store.db_path, "SELECT COUNT(*) FROM chat_messages") == [(2,)]
    assert await store.list_ready_post_turn_outcomes() == []
    assert await store.claim_post_turn_batch((key,)) is None
    with pytest.raises(PostTurnLeaseLost):
        await store.ensure_post_turn_lease(lease)
    assert not await store.finish_post_turn_batch(lease)
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET lease_expires_at_ms=0")
    reopened = ChatStore(db_path=store.db_path)
    assert await reopened.list_ready_post_turn_outcomes() == []
    assert await reopened.claim_post_turn_batch((key,)) is None
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET state='failed'")
    assert await reopened.retry_failed_post_turn_batches() == 0


@pytest.mark.asyncio
async def test_link_retry_preserves_settled_primary_effects_and_frozen_targets(runtime, monkeypatch):
    from magi.agent import post_turn_batch
    from magi.memory.chat_turn_links import ChatTurnLink

    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await accept_chat_outcome(store, execution_mode="agent_run")
    original = post_turn_batch.analyze_interaction_batch
    link = ChatTurnLink("turn-one", "turn-prior", "answers")

    async def analyze(batch, **kwargs):
        return replace(await original(batch, **kwargs), chat_links=(link,))

    write = AsyncMock(side_effect=[RuntimeError("Unavailable index"), 1])
    monkeypatch.setattr(post_turn_batch, "analyze_interaction_batch", analyze)
    monkeypatch.setattr(runtime.memory, "store_chat_turn_links", write)
    service = runtime.service(store)
    await _drain(service)
    assert (await service.get_status())["pending"] == 1
    assert await _sql(runtime.paths.growth_db_path, "SELECT total_interactions FROM relationships") == [(1,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM l0_attention_items") == [(1,)]
    await service.shutdown(flush=False)
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET next_attempt_at_ms=0")
    restarted = runtime.service()
    await _drain(restarted)
    assert (await restarted.get_status())["pending"] == 0
    assert write.await_count == 2 and write.await_args_list[0] == write.await_args_list[1]
    write.assert_awaited_with(user_id="user", session_id="session", links=[link])
    assert len(runtime.calls) == 1
    assert await _sql(runtime.paths.growth_db_path, "SELECT total_interactions FROM relationships") == [(1,)]


@pytest.mark.asyncio
async def test_claim_reads_scopes_from_committed_user_messages_on_retry(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    ordinary = await accept_chat_outcome(store, suffix="prior")
    local = await accept_chat_outcome(store, suffix="critic", feedback_scope="turn")
    private = await accept_chat_outcome(store, suffix="private", feedback_scope="relationship")
    ids = (ordinary, local, private)
    first = await store.claim_post_turn_batch(ids)
    assert {x.outcome_id: x.scope for x in first.reply_feedback} == {local: "turn", private: "relationship"}
    assert all(x.message_id and not x.message_id.startswith("assistant") for x in first.reply_feedback)
    await store.finish_post_turn_batch(first, error="Retry")
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET next_attempt_at_ms=0")
    second = await store.claim_post_turn_batch(ids)
    assert second.reply_feedback == first.reply_feedback
    await store.finish_post_turn_batch(second)


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["turn", "user", "unrecognized"])
async def test_local_and_global_feedback_cannot_teach_the_post_turn_observer(runtime, scope):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    text = "我不喜欢你刚才这句。我平时最爱喝乌龙茶。"
    await accept_chat_outcome(store, suffix="feedback", text=text, feedback_scope=scope)
    await _drain(runtime.service(store))
    assert not runtime.calls
    assert await _sql(store.db_path, "SELECT COUNT(*) FROM chat_post_turn_outcomes") == [(0,)]
    assert await _sql(runtime.paths.growth_db_path, "SELECT COUNT(*) FROM relationships") == [(0,)]
    assert await _sql(runtime.paths.growth_db_path, "SELECT COUNT(*) FROM relationship_norms") == [(0,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM tom_trait_assertions") == [(0,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM procedural_skills") == [(0,)]


@pytest.mark.asyncio
async def test_ordinary_critique_does_not_hide_independent_statements_from_review(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    key = await accept_chat_outcome(store, text="我不喜欢你刚才这句。我平时最爱喝乌龙茶。")
    await _drain(runtime.service(store))
    assert runtime.calls == [(key,)]
    assert not await _sql(runtime.paths.memory_db_path, "SELECT * FROM tom_trait_assertions")


@pytest.mark.asyncio
async def test_declining_learning_excludes_the_entire_exchange_before_analysis(runtime):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    await accept_chat_outcome(store, text="Don't record or save this. I like jazz.")
    await _drain(runtime.service(store))
    assert not runtime.calls
    assert not await _sql(store.db_path, "SELECT * FROM chat_post_turn_outcomes")
    assert not await _sql(runtime.paths.memory_db_path, "SELECT * FROM l0_outcome_receipts")
    assert not await _sql(runtime.paths.growth_db_path, "SELECT * FROM relationships")


@pytest.mark.asyncio
async def test_scoped_norm_replay_rejects_other_effects_and_honors_source_forgetting(runtime, monkeypatch):
    store = ChatStore(db_path=str(runtime.paths.chat_db_path))
    text = "以后别学我口音。"
    outcome = await accept_chat_outcome(store, text=text, feedback_scope="relationship", execution_mode="agent_run")
    user = await store.get_latest_message_for_turn("turn-one", message_kind="user_text")
    norm = InteractionObservation("persona_relationship_signal", dict(
        signal_type="shared_norm", category="boundary", duration="ongoing", evidence_text=text, confidence=0.99,
    ))
    observations = [
        InteractionObservation("task_preference", {"preference": "imitate", "confidence": 1, "evidence_text": text}),
        InteractionObservation("profile_signal", dict(
            trait_family="preference_profile", trait_name="preference.length", trait_value="brief",
            evidence_text=text, confidence=1,
        )), norm,
        InteractionObservation("persona_relationship_signal", {
            "signal_type": "trust_delta", "trust_delta": 0.2, "evidence_text": text, "confidence": 1,
        }),
    ]
    analysis = BatchInteractionAnalysis(
        turn_analyses={outcome: replace(DEFAULT_ANALYSIS, memory_observations=observations)},
        attention_actions=(AttentionUpdateAction(
            action=AttentionActionType.ADD, kind=AttentionKind.CONSTRAINT,
            summary="Always keep answers brief", source_turn_ids=(outcome,),
        ),),
    )
    run = AsyncMock(return_value=analysis)
    monkeypatch.setattr("magi.agent.post_turn_batch.analyze_interaction_batch", run)
    original = runtime.persona.record_observer_relationship_signal
    with monkeypatch.context() as patch:
        patch.setattr(runtime.persona, "record_observer_relationship_signal", AsyncMock(side_effect=RuntimeError("retry")))
        await _drain(runtime.service(store))
    assert run.await_count == 1
    assert run.await_args.args[0][0].relationship_feedback
    await _sql(store.db_path, "UPDATE chat_post_turn_batches SET next_attempt_at_ms=0")
    called = AsyncMock(wraps=original)
    monkeypatch.setattr(runtime.persona, "record_observer_relationship_signal", called)
    await _drain(runtime.service())
    assert run.await_count == 1
    called.assert_awaited_once()
    assert called.await_args.kwargs["private_only"] is True
    assert user.message_id in called.await_args.kwargs["source_event_ids"]
    assert await _sql(runtime.paths.growth_db_path, "SELECT content, shared_limit FROM relationship_norms") == [(text, "")]
    assert await _sql(runtime.paths.growth_db_path, "SELECT COUNT(*) FROM relationships") == [(0,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM tom_trait_assertions") == [(0,)]
    assert await _sql(runtime.paths.memory_db_path, "SELECT COUNT(*) FROM procedural_skills") == [(0,)]
    assert not (await runtime.memory.l0.get_attention_snapshot("session"))["items"]
    assert await runtime.persona._growth_engine.forget_norm_sources([user.message_id]) == 1
    assert not await original(**{**called.await_args.kwargs, "outcome_id": "retry-again"})
    assert await _sql(runtime.paths.growth_db_path, "SELECT COUNT(*) FROM relationship_norms") == [(0,)]
