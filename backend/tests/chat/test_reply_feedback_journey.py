"""Exercise a real chat receipt from acceptance through withdrawal of an agreement."""

from __future__ import annotations

from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from _shared.accepted_chat_outcome import accept_chat_outcome
from _shared.memory_stores import build_memory_store
from magi.agent.post_turn_understanding import PostTurnUnderstandingService
from magi.chat.first_context_projection import extract_chat_projection_metadata
from magi.chat.projector import ChatProjector
from magi.chat.reply_feedback import resolve_feedback_target
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.previous_exchange import verified_originals
from magi.memory.event_translation import translate
from magi.memory.reflection_evidence import JournalEvidenceReader
from magi.personality.growth_memory import forget_persona_growth_sources
from magi.personality.growth_norms import effective_relationship_norms
from magi.personality.interaction_analyzer import DEFAULT_ANALYSIS, InteractionObservation
from magi.personality.interaction_batch_analyzer import BatchInteractionAnalysis
from magi.personality.loader import PersonalityConfig
from magi.personality.reflection_policy import read_policy
from magi.personality.self_memory import SelfMemory


async def _project(store, memory):
    bus = AsyncMock()
    projector = ChatProjector(event_bus=bus)
    transcripts = await store.load_completed_transcripts(
        user_id="user", session_id="session", turn_ids=("turn-prior", "turn-fb"),
    )
    events = {}
    for rows in transcripts.values():
        for row in rows:
            project = projector.project_user_message if row.role == "user" else projector.project_assistant_message
            await project(
                message_id=row.message_id, user_id=row.user_id, session_id=row.session_id, turn_id=row.turn_id,
                content=row.content_text, created_at_ms=row.created_at_ms,
                metadata=extract_chat_projection_metadata(json.loads(row.payload_json or "{}")),
            )
            event = translate(bus.publish.await_args.args[0])
            assert event is not None
            assert (await memory.ingest_event(event))["l1_written"]
            events[row.turn_id, row.role] = event
    return events


async def test_private_agreement_needs_matching_situation_persona_and_live_evidence(
    runtime_paths_with_schema, monkeypatch,
):
    paths = runtime_paths_with_schema
    monkeypatch.setattr("magi.personality.self_memory.get_runtime_paths", lambda: paths)
    persona = SelfMemory("test", persona_id="original", personality_config=PersonalityConfig(name="test"))
    await persona.init()
    store = SqliteChatRepository(db_path=str(paths.chat_db_path))
    prior = await accept_chat_outcome(store, suffix="prior", text="排错的时候你怎么帮我？")
    target = dict(user_id="user", session_id="session", message_id="assistant-prior")
    assert await resolve_feedback_target(store, persona_id="original", **target)
    assert not await resolve_feedback_target(store, persona_id="other", **target)
    text = "以后说到排错，先让我猜一个原因。"
    outcome = await accept_chat_outcome(
        store, suffix="fb", text=text, feedback_scope="relationship", execution_mode="agent_run",
    )
    norm = InteractionObservation("persona_relationship_signal", dict(
        signal_type="shared_norm", category="style", norm_text=text, evidence_text=text, confidence=0.99,
    ))
    analyze = AsyncMock(return_value=BatchInteractionAnalysis(
        turn_analyses={prior: DEFAULT_ANALYSIS, outcome: replace(DEFAULT_ANALYSIS, memory_observations=[norm])},
        attention_actions=(),
    ))
    monkeypatch.setattr("magi.agent.post_turn_batch.analyze_interaction_batch", analyze)
    memory = build_memory_store(
        l1_db_path=str(paths.l1_memory_db_path), memory_db_path=str(paths.memory_db_path),
        persist_dir=str(paths.memory_dir), enable_l0=True, enable_l1=True, enable_l2=True,
        enable_l3=False, enable_l4=False, scenario_llm_pool=None,
        memory_config_getter=lambda: SimpleNamespace(l0=SimpleNamespace(
            attention_update_turn_threshold=1, attention_update_idle_seconds=30, attention_update_max_delay_seconds=90,
        )),
    )
    await memory.initialize(start_projection_workers=False)
    memory.external_derivation_cleanup = lambda refs: forget_persona_growth_sources(paths.growth_db_path, tuple(refs))
    service = PostTurnUnderstandingService(unified_memory=memory, self_memory=persona, chat_store=store)

    async def allow_event(row, persona_id):
        return row["event_id"] in await verified_originals(store, [row], persona_id)

    async def policy(persona_id="original"):
        return await read_policy(
            str(paths.growth_db_path), JournalEvidenceReader(memory), allow_event,
            user_id="user", persona_id=persona_id, session_id="session",
        )

    try:
        assert await service.recover_ready_once() > 0
        assert await service.scheduler.wait_idle(timeout_seconds=10)
        assert not (await policy()).limits  # No projection yet.
        events = await _project(store, memory)
        current = await policy()
        assert current.chat_norms("帮我排错吧") == [{"category": "style", "content": text}]
        assert not current.chat_norms("今晚想吃什么？")
        assert not (await policy("other")).limits
        source = events["turn-fb", "user"]
        assert not await memory.l2.has_projection_job(event_id=source.event_id)
        await memory.forget_source_events([source.event_id], reason="user_request")
        assert not (await policy()).limits
        assert not await effective_relationship_norms(
            str(paths.growth_db_path), user_id="user", persona_id="original", session_id="session",
        )
        assert (await memory.ingest_event(source))["skip_reason"] == "source_event_forgotten"
        assert not (await policy()).limits
    finally:
        await service.shutdown(flush=False)
        await memory.shutdown()
