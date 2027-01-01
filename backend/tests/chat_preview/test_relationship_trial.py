"""Exercise the public trial route with real, isolated registry, chat, memory and growth stores."""

from __future__ import annotations

from _shared.stored_chat_turns import seed_historical_turn
from contextlib import closing
from copy import deepcopy
from functools import partial
from hashlib import sha256
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from _shared.memory_stores import build_memory_store
from magi.api.routers.chat_preview_routes import build_default_chat_preview_router, _default_relationship_dep
from magi.api.routes import _build_public_router, _PUBLIC_ROUTE_METHODS
from magi.chat.projector import ChatProjector
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.previous_exchange import verified_originals
from magi.api.runtime_dependencies import ApiRuntimeDependencies
from magi.bootstrap.api_dependencies import build_relationship_trial
from magi.config import get_config
from magi.config.models import LLMScenario
from magi.identity.defaults import CANONICAL_LOCAL_USER as OWNER
from magi.memory.embedding.embedding_service import EmbeddingResult, MemoryEmbeddingService
from magi.memory.event_translation import translate
from magi.memory.l1.embeddings.common import EMBEDDING_TEXT_BUILDER_VERSION
from magi.memory.reflection_evidence import JournalEvidenceReader
from magi.memory.unified_store import MemoryStoreTuning
from magi.personality.growth_memory import GrowthMemoryEngine, InteractionType
from magi.personality.persona_journal_service import PersonaJournalService
from magi.personality.persona_repository import PersonaRepository
from magi.personality.persona_seed import load_preset, seed_builtin_personas
from magi.personality.reflection_store import ReflectionStore
from magi_plugin_sdk.storage_models.chat import ChatMessageRecord, ChatSessionRecord, ChatTurnRecord

pytestmark = pytest.mark.asyncio
QUESTION = "刚路过北门那家修相机的店。"
ORIGINAL = "我周六去北门修相机。"
REPLY = "别忘了带上旧镜头。"
NORM = "请叫我小麦。"


async def _seed_chat(chat, memory, pid):
    await chat.upsert_session(ChatSessionRecord(
        session_id="old", user_id=OWNER, title="Old", title_overridden=False, summary="",
        created_at_ms=1, updated_at_ms=1, last_message_at_ms=None, last_user_message_at_ms=None,
        last_message_preview="", last_user_message_preview="", message_count=0, archived_at_ms=None,
        deleted_at_ms=None,
    ))
    bus = AsyncMock()
    projector = ChatProjector(event_bus=bus)
    for index, (question, answer) in enumerate([(ORIGINAL, REPLY), (NORM, "好。")], start=1):
        turn = f"turn-{index}"
        await seed_historical_turn(chat, ChatTurnRecord(
            turn_id=turn, session_id="old", user_id=OWNER, status="completed", trace_id=None,
            response_mode="final_only", execution_mode="agent_run", ux_plan_json="{}",
            created_at_ms=index, updated_at_ms=index, completed_at_ms=index, error_text=None,
        ))
        for i, (role, kind, text, project) in enumerate([
            ("user", "user_text", question, projector.project_user_message),
            ("assistant", "assistant_final", answer, projector.project_assistant_message),
        ]):
            message_id = f"m-{index}-{i}"
            await chat.append_message(ChatMessageRecord(
                message_id=message_id, turn_id=turn, user_id=OWNER, session_id="old", message_kind=kind, role=role,
                content_text=text, payload_json="{}", is_final=True, is_visible=True, sequence_no=i + 1,
                replaces_message_id=None, replaced_by_message_id=None, persona_id=pid, created_at_ms=index * 10 + i,
            ))
            await project(user_id=OWNER, session_id="old", turn_id=turn, message_id=message_id,
                          created_at_ms=1000 * (index * 10 + i), content=text,
                          **({"standalone_text": True} if role == "user" else {}))
            await memory.ingest_event(translate(bus.publish.await_args.args[0]))


def _embedding(monkeypatch):
    service = MemoryEmbeddingService(None)
    manager = SimpleNamespace(
        model_name="test", model_identity="local-test", is_loaded=True,
        embed_history_query=AsyncMock(return_value=[1.0, 0.0]),
        embed_batch=AsyncMock(side_effect=lambda texts: [[1., 0.] if t == ORIGINAL else [0., 1.] for t in texts]),
    )
    monkeypatch.setattr(service, "_is_local_mode", lambda: True)
    monkeypatch.setattr(service, "_get_local_manager", lambda: manager)
    profile = service.profile_from_result(
        EmbeddingResult("test", 2, [1.0, 0.0], model_identity="local-test"),
        text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
    )
    monkeypatch.setattr(service, "get_active_profile", AsyncMock(return_value=profile))
    monkeypatch.setattr(service, "embed_text", AsyncMock(side_effect=AssertionError("Unexpected cloud embedding")))
    return service


def _snapshot(path):
    # Include backing tables, avoiding a dependency on optional vector extensions.
    digest = sha256()
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        tables = db.execute("SELECT name, sql FROM sqlite_schema WHERE type='table' ORDER BY name")
        for name, sql in tables:
            digest.update(str(sql).encode())
            if sql and not sql.upper().startswith("CREATE VIRTUAL TABLE"):
                escaped = name.replace('"', '""')
                for row in db.execute(f'SELECT * FROM "{escaped}"'):
                    digest.update(repr(row).encode())
    return digest.hexdigest()


def _body(persona):
    return {
        "persona_override": persona.config.to_dict(),
        "message": {"role": "user", "content": QUESTION},
        "trial": {
            "mode": "current", "persona_id": persona.persona_id, "expected_updated_at": persona.updated_at,
            "presentation_locale": persona.locale,
        },
    }


@pytest.fixture
async def editing(tmp_path, monkeypatch, ensure_db_schema):
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: "zh")
    monkeypatch.setattr(get_config().agent.personality, "enable_state_memory", True)
    paths = {name: tmp_path / f"{name}.db" for name in ["personas", "growth_memory", "chat", "memory", "l1"]}
    for name in ("growth_memory", "chat"):
        ensure_db_schema(name, paths[name])
    repo = PersonaRepository(str(paths["personas"]))
    await repo.init()
    await seed_builtin_personas(repo, "zh")
    active, seven, *_ = [await repo.get(p.persona_id) for p in await repo.list_all()]
    await repo.set_active(active.persona_id)
    growth = GrowthMemoryEngine(str(paths["growth_memory"]), persona_id=seven.persona_id)
    await growth.record_interaction(OWNER, InteractionType.CHAT)
    with sqlite3.connect(paths["growth_memory"]) as db:
        db.execute("UPDATE relationships SET total_interactions=35, trust_level=0.7")
    await growth.upsert_norm(user_id=OWNER, category="style", content=NORM, evidence_text=NORM,
                             source_session_id="old", source_turn_id="turn-2", source_event_ids=["m-2-1"])
    chat = SqliteChatRepository(db_path=str(paths["chat"]))
    embeddings = _embedding(monkeypatch)
    memory = build_memory_store(
        persist_dir=str(tmp_path / "data"), l1_db_path=str(paths["l1"]), memory_db_path=str(paths["memory"]),
        enable_l0=True, enable_l2=True, enable_l3=False, enable_l4=False, tuning=MemoryStoreTuning(async_embeddings=False),
        embedding_service=embeddings,
    )
    await memory.initialize(start_workers=False)
    try:
        await _seed_chat(chat, memory, seven.persona_id)
        journal = PersonaJournalService(
            store=ReflectionStore(str(paths["growth_memory"])), evidence=JournalEvidenceReader(memory),
            personas=repo, allow_events=partial(verified_originals, chat), embedding_service=embeddings,
        )
        context = SimpleNamespace(chat=SimpleNamespace(store=chat),
                                  runtime_commands=SimpleNamespace(full_clear_recovery_pending=False))
        monkeypatch.setattr("magi.personality.persona_journal_service.get_persona_journal_service", lambda: journal)
        dependencies = ApiRuntimeDependencies(relationship_trial=partial(build_relationship_trial, context))
        monkeypatch.setattr("magi.api.runtime_dependencies.get_api_runtime_dependencies", lambda: dependencies)
        h = SimpleNamespace(
            repo=repo, growth=growth, memory=memory, journal=journal, chat=chat, paths=paths, seven=seven,
            active=active, context=context, calls=[], body=_body(seven), reply="想好了。", queue=None, during=None,
            snapshot=lambda: {key: _snapshot(path) for key, path in paths.items()},
        )

        async def invoke(*, before_dispatch=None, **kwargs):
            if h.queue:
                h.queue()
            if before_dispatch:
                await before_dispatch()
            h.calls.append(kwargs)
            yield h.reply
            if h.during:
                h.during()

        router = build_default_chat_preview_router(
            persona_loader_dep=lambda: load_preset, llm_call_dep=lambda _: invoke, core_model_dep=lambda _: "model",
            relationship_dep=_default_relationship_dep,
        )
        app = FastAPI()
        app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["chat_preview"]), prefix="/api")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            h.post = lambda body=None: client.post("/api/chat/preview", json=body or h.body)
            yield h
    finally:
        await memory.shutdown()


async def test_current_relationship_is_not_activation_or_learning(editing):
    h = editing
    before = h.snapshot()
    h.body["persona_override"]["name"] = "小七"
    response = await h.post()
    assert response.status_code == 200, response.text
    receipt = response.json()["trial"]
    assert receipt["stage"] == "familiar" and len(receipt["history_key"]) == 64
    wire = str(h.calls[-1])
    assert "小七" in wire and NORM in wire
    assert ORIGINAL in wire and REPLY in wire
    assert "tools" not in h.calls[-1]
    assert await h.repo.get_active_id() == h.active.persona_id
    assert h.snapshot() == before


def _continue(h, response, answer, question="嗯？"):
    prior = h.body.pop("message")
    history = h.body.setdefault("history", [])
    history.append(prior)
    if answer:
        history.append({"role": "assistant", "content": answer})
    h.body["message"] = {"role": "user", "content": question}
    h.body["trial"]["history_key"] = response["trial"]["history_key"]


async def test_same_question_multi_turn_comparison_and_reaction_keep_all_stores_unchanged(editing):
    h = editing
    before = h.snapshot()
    h.reply = "[[REACT:😂]]"
    response = (await h.post()).json()
    assert response["reaction_emoji"] == "😂"
    _continue(h, response, "😂")
    h.reply = "[[SILENT]]"
    silent = (await h.post()).json()
    assert not silent["segments"]
    assert h.calls[-1]["messages"][1] == {"role": "assistant", "content": "😂"}
    _continue(h, silent, "", "这件事我们聊过。")
    h.reply = "嗯。‖想起来了。"
    original = (await h.post()).json()
    assert [s["content"] for s in original["segments"]] == ["嗯。", "想起来了。"]
    h.body["trial"]["compare_with"] = {k: original["trial"][k] for k in ("context_key", "input_key")}
    assert (await h.post()).json()["trial"]["unchanged"]
    assert len(h.calls) == 3
    h.body["persona_override"]["identity_core"]["identity_statement"] = "我喜欢简单明了。"
    h.reply = "后来怎样？"
    changed = (await h.post()).json()
    assert changed["trial"]["context_key"] == original["trial"]["context_key"]
    assert changed["trial"]["input_key"] != original["trial"]["input_key"]
    assert changed["trial"]["history_key"] != original["trial"]["history_key"]
    assert "我喜欢简单明了" in str(h.calls[-1]) and NORM in str(h.calls[-1])
    del h.body["trial"]["compare_with"]
    _continue(h, original, "嗯。\n想起来了。")
    assert (await h.post()).status_code == 200
    assert "后来怎样" not in str(h.calls[-1])
    assert h.snapshot() == before


async def test_other_persona_and_simulated_stage_cannot_see_shared_experience(editing):
    h = editing
    before = h.snapshot()
    other = _body(h.active)
    assert (await h.post(other)).json()["trial"]["stage"] == "initial"
    for mode in ("initial", "familiar", "close"):
        body = {**h.body, "trial": {"mode": mode}}
        response = await h.post(body)
        assert "history_key" not in response.json()["trial"]
    for call in h.calls:
        assert NORM not in str(call) and ORIGINAL not in str(call) and REPLY not in str(call)
    assert h.snapshot() == before


async def test_trial_refuses_cross_identity_stale_inputs_and_tampered_history(editing):
    h = editing
    first = (await h.post()).json()
    _continue(h, first, h.reply)
    for fields in ({"persona_id": h.active.persona_id}, {"persona_id": "absent"}, {"expected_updated_at": 0},
                   {"presentation_locale": "en"}, {"category": "task"}, {"history_key": "0" * 64}):
        body = deepcopy(h.body)
        body["trial"].update(fields)
        assert (await h.post(body)).status_code == 409
    forged = deepcopy(h.body)
    forged["history"][0]["content"] = "Unexpected formal history"
    assert (await h.post(forged)).status_code == 409
    for key in ("persona_id", "history_key", "expected_updated_at", "presentation_locale"):
        body = deepcopy(h.body)
        del body["trial"][key]
        assert (await h.post(body)).status_code == 422
    for extra in ({"llm_override": {}}, {"seed_slug": "xiaoman"}, {"history": []}, {"user_id": "stranger"}):
        assert (await h.post({**h.body, **extra})).status_code == 422
    for fields in ({"mode": "initial"}, {"sender_ref": "stranger"}, {"session_id": "old"}):
        assert (await h.post({**h.body, "trial": {**h.body["trial"], **fields}})).status_code == 422
    assert len(h.calls) == 1


@pytest.mark.parametrize("change", ["correction", "withdrawal", "hidden_original", "relationship", "policy", "model"])
async def test_previous_answer_cannot_resurface_after_revocation(editing, change, monkeypatch):
    h = editing
    first = (await h.post()).json()
    _continue(h, first, h.reply)
    if change in {"withdrawal", "correction"}:
        with sqlite3.connect(h.paths["l1"]) as db:
            event_id = db.execute("SELECT event_id FROM fact_events WHERE source_item_id='m-1-0'").fetchone()[0]
        if change == "withdrawal":
            from magi.core.sqlite import sqlite_connection_async
            from magi.memory.source_event_governance import tombstone_source_event_ids
            async with sqlite_connection_async(h.memory.memory_db_path) as db:
                await tombstone_source_event_ids(db, event_ids=[event_id], reason="test", created_at=30)
                await db.commit()
        else:
            with sqlite3.connect(h.memory.memory_db_path) as db:
                db.execute("""INSERT INTO memory_corrections(
                    correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
                    correction_kind,before_json,source_event_id,created_at
                ) VALUES('fix','req',?,'assertion','target','slot','fp','record_error','{}','new',1)""", (OWNER,))
                db.execute("""INSERT INTO memory_correction_evidence_events(
                    correction_id,event_id,target_kind,created_at) VALUES('fix',?,'assertion',1)""", (event_id,))
    elif change == "hidden_original":
        assert await h.chat.hide_message(session_id="old", message_id="m-1-0")
    elif change == "relationship":
        with sqlite3.connect(h.paths["growth_memory"]) as db:
            db.execute("UPDATE relationships SET trust_level=0.2")
    elif change == "policy":
        monkeypatch.setattr(get_config().agent.personality, "enable_state_memory", False)
    else:
        selection = get_config().llm.selections[LLMScenario.CORE.value]
        monkeypatch.setattr(selection, "model", selection.model + "-changed")
    after_change = h.snapshot()
    denied = await h.post()
    assert denied.status_code == 409
    assert h.reply not in denied.text and len(h.calls) == 1
    assert h.snapshot() == after_change


@pytest.mark.parametrize("timing", ["queue", "during"])
async def test_no_dispatch_or_delivery_after_permission_loss(editing, timing):
    h = editing
    def revoke():
        with sqlite3.connect(h.paths["growth_memory"]) as db:
            db.execute("DELETE FROM relationship_norms")

    setattr(h, timing, revoke)
    result = await h.post()
    assert result.status_code == 409
    assert len(h.calls) == (1 if timing == "during" else 0)
    assert h.reply not in result.text and NORM not in result.text


async def test_failed_authority_never_falls_back_to_an_isolated_trial(editing, monkeypatch):
    h = editing
    h.context.runtime_commands.full_clear_recovery_pending = True
    assert (await h.post()).status_code == 503
    h.context.runtime_commands.full_clear_recovery_pending = False
    h.context.chat.store = None
    assert (await h.post()).status_code == 503
    h.context.chat.store = h.chat
    monkeypatch.setattr(h.journal, "chat_state", AsyncMock(side_effect=RuntimeError("Private evidence")))
    denied = await h.post()
    assert denied.status_code == 503 and "Private evidence" not in denied.text
    assert not h.calls


async def test_settings_profile_is_read_only_and_does_not_survive_a_correction(editing):
    from magi.user_profile.command_service import UserProfileCommandService
    from magi.user_profile.models import ProfileUpdatePatch
    from magi.user_profile.projection_builder import UserProfileProjectionBuilder
    from magi.user_profile.projection_repository import UserProfileProjectionRepository
    from magi.user_profile.query_service import UserProfileQueryService

    h = editing
    query = UserProfileQueryService(
        repository=UserProfileProjectionRepository(h.memory.l2.db_path),
        builder=UserProfileProjectionBuilder(h.memory.l2),
    )
    writer = UserProfileCommandService(unified_memory=h.memory, query_service=query)
    await writer.update_from_settings(ProfileUpdatePatch(preferred_form_of_address="Silverleaf"))
    before = h.snapshot()
    response = await h.post()
    assert response.status_code == 200 and "Silverleaf" in str(h.calls[-1])
    assert h.snapshot() == before
    _continue(h, response.json(), h.reply)
    await writer.update_from_settings(ProfileUpdatePatch(preferred_form_of_address="Copperwood"))
    assert (await h.post()).status_code == 409 and len(h.calls) == 1
    assert (await h.post(_body(h.seven))).status_code == 200
    assert "Copperwood" in str(h.calls[-1]) and "Silverleaf" not in str(h.calls[-1])


async def test_production_invocation_checks_permissions_after_queueing(monkeypatch):
    from magi.api.routers.chat_preview_routes import _default_llm_call_dep
    from magi.chat_preview.relationship import TrialExpired
    from magi.llm.provider_bridge import _ProviderBridgeOperations

    adapter = SimpleNamespace(
        provider_name="custom", model_name="test-model", base_url="https://test.invalid",
        is_plugin_provider=True, stream_response=AsyncMock(),
    )
    monkeypatch.setattr("magi.llm.draft.resolve_adapter_for_scenario", lambda *_, **kwargs: adapter)
    monkeypatch.setattr(_ProviderBridgeOperations, "_emit_usage_event", AsyncMock())
    guard = AsyncMock(side_effect=TrialExpired())
    invoke = _default_llm_call_dep()
    with pytest.raises(TrialExpired):
        async for _ in invoke(system_prompt="sys", messages=[], model="test", before_dispatch=guard):
            pytest.fail("A revoked trial reached the provider")
    guard.assert_awaited_once()
    adapter.stream_response.assert_not_called()
