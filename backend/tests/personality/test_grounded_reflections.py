"""Exercise persistence, evidence invalidation and silent context consumption."""

import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from magi.config.models import LLMScenario, PersonalitySettings
from magi.llm.openai import OpenAIAdapter
from magi.memory.l0.contracts import AttentionExchange
from magi.personality import reflection_inference
from magi.personality.loader import IdentityCore, PersonalityConfig
from magi.personality.persona_journal_service import PersonaJournalService
from magi.personality.reflection_situation import ReflectionHints
from magi.personality.reflection_store import ReflectionStore


@asynccontextmanager
async def guard():
    yield


APPROVE = {"covered": True, "attributed": True}


def _verdicts(*values):
    return json.dumps({"reviews": values})


@pytest.fixture
async def harness(tmp_path, ensure_db_schema, monkeypatch):
    path = tmp_path / "growth.db"
    ensure_db_schema("growth_memory", path)
    settings = PersonalitySettings(enable_background_reflection=True)
    monkeypatch.setattr("magi.personality.persona_journal_service.get_config", lambda: SimpleNamespace(agent=SimpleNamespace(personality=settings)))
    persona = SimpleNamespace(persona_id="p1", identity_revision=1, updated_at=1, name="Magi", config=PersonalityConfig(
        name="Magi", description="Quiet and curious", identity_core=IdentityCore("Consider evidence", ["craft"], ["waste"], ["details"]),
    ))
    events = [{"event_id": "e1", "session_id": "first", "turn_id": "early", "user_id": "u1", "source": "chat", "author_type": "user",
               "content": "Please consider maintenance costs.", "timestamp": time.time()-1800},
              {"event_id": "e2", "session_id": "first", "turn_id": "early", "user_id": "u1", "source": "chat", "author_type": "assistant",
               "content": "I focused only on speed.", "timestamp": time.time()-1800}]
    evidence = SimpleNamespace(
        memory=SimpleNamespace(memory_operation_guard=guard, memory_operation_epoch=lambda: 1),
        governance_revision=AsyncMock(return_value="r1"), recent=AsyncMock(return_value=events),
        last_chat_at=AsyncMock(return_value=0),
        current=AsyncMock(side_effect=lambda _user, ids: [e for e in events if e["event_id"] in ids]),
    )
    async def recent(_user, *, limit, admit):
        return [e for e in evidence.recent.return_value if e.get("source") == "chat" and await admit(e)][:limit]

    evidence.recent.side_effect = recent
    draft = {"kind": "self_review", "topic": "Maintenance costs", "content": "I should consider maintenance alongside speed.",
             "applicability": "When evaluating engineering tradeoffs", "sources": [
                 {"event_id": "u1", "excerpt": "maintenance costs"}, {"event_id": "a2", "excerpt": "only on speed"}]}
    generate = AsyncMock(return_value=json.dumps({"thoughts": [draft]}))
    store = ReflectionStore(str(path))
    verify = AsyncMock(return_value=_verdicts(APPROVE))
    review_prompts = []
    adapter = OpenAIAdapter(api_key="fixture", model="gpt-6-luna", base_url="https://journal.invalid/v1")

    def get(scenario):
        assert scenario == LLMScenario.MEMORY_SUMMARIZER
        return adapter

    async def respond(_transport, request):
        assert request.url.host == "journal.invalid" and request.url.path == "/v1/responses"
        body = json.loads(request.content)
        assert body["store"] is False and "tools" not in body
        assert body["text"]["format"] == {"type": "json_object"}
        system, user = body["input"]
        assert (system["role"], user["role"]) == ("system", "user")
        if system["content"] == reflection_inference.GENERATION_PROMPT:
            answer = await generate(user["content"])
        else:
            assert system["content"] in {
                reflection_inference.REVIEW_PROMPT, reflection_inference.CONTEXT_REVIEW_PROMPT,
                reflection_inference.DIALOGUE_REVIEW_PROMPT, reflection_inference.QUOTED_DIALOGUE_PROMPT,
            }
            assert body["reasoning"]["effort"] == "low" and body["max_output_tokens"] == 1024
            review_prompts.append(system["content"])
            answer = await verify(user["content"])
        output = {"id": "m", "type": "message", "role": "assistant", "status": "completed",
                  "content": [{"type": "output_text", "text": answer, "annotations": []}]}
        return httpx.Response(200, json={"id": "r", "object": "response", "created_at": 1, "status": "completed",
                                         "model": body["model"], "output": [output]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    monkeypatch.setattr(reflection_inference, "get_scenario_llm_pool", lambda: SimpleNamespace(get=get))
    service = PersonaJournalService(
        store=store, evidence=evidence, embedding_service=None,
        personas=SimpleNamespace(get=AsyncMock(return_value=persona), get_by_slug=AsyncMock(return_value=persona),
                                 get_active_id=AsyncMock(return_value="p1")),
        allow_events=AsyncMock(side_effect=lambda rows, persona: {r["event_id"] for r in rows}),
    )
    async with adapter._client:
        yield SimpleNamespace(service=service, store=store, evidence=evidence, settings=settings, events=events,
                              generate=generate, verify=verify, draft=draft, persona=persona, review_prompts=review_prompts)


async def test_reflection_is_grounded_idempotent_and_only_used_when_relevant(harness):
    h = harness
    assert await h.service.reflect("u1", "p1") == "completed"
    assert await h.service.reflect("u1", "p1") == "unchanged_or_budget"
    h.generate.assert_awaited_once()
    assert h.review_prompts == [reflection_inference.CONTEXT_REVIEW_PROMPT]
    assert json.loads(h.generate.await_args.args[0])["persona"] == {
        "name": "Magi", "identity_core": {
            "identity_statement": "Consider evidence", "values_loved": ["craft"],
            "values_rejected": ["waste"], "attention_biases": ["details"],
        },
    }
    page = await h.service.page("u1", "p1")
    assert len(page.items) == 1
    h.evidence.current.reset_mock()
    detail = await h.service.detail("u1", "p1", page.items[0].id)
    h.evidence.current.assert_awaited_once()
    assert [(event.author_type, event.content) for event in detail.evidence] == [
        ("user", "Please consider maintenance costs."), ("assistant", "I focused only on speed."),
    ]
    assert await h.service.relevant(user_id="u1", persona_id="p1", query="maintenance costs")
    assert await h.service.relevant(user_id="u1", persona_id="p1", query="weather") == []
    assert await h.store.rows("other-user", "p1") == []
    assert await h.store.rows("u1", "other-persona") == []


@pytest.mark.parametrize("change", ["source_deleted", "source_changed", "correction", "persona_changed"])
async def test_changed_evidence_cannot_reach_later_context(harness, change):
    h = harness
    await h.service.reflect("u1", "p1")
    if change == "source_deleted":
        h.events.pop()
    elif change == "source_changed":
        h.events[0]["content"] = "The old statement is wrong."
    elif change == "correction":
        h.evidence.governance_revision.return_value = "r2"
    else:
        h.persona.updated_at = h.persona.identity_revision = 2
    assert (await h.service.page("u1", "p1")).items == []
    assert await h.service.relevant(user_id="u1", persona_id="p1", query="maintenance") == []


@pytest.mark.parametrize("first", ["en", "zh"])
async def test_journal_uses_a_stable_identity_source_independent_of_install_order(harness, first):
    from magi.personality.persona_seed import load_preset

    h = harness
    h.persona.config = load_preset("qihao", first)
    h.persona.name = h.persona.config.name
    assert await h.service.reflect("u1", "p1") == "completed"
    persona_prompt = json.loads(h.generate.await_args.args[0])["persona"]
    assert persona_prompt["name"] == "七号"
    assert persona_prompt["identity_core"] == load_preset("qihao", "zh").to_dict()["identity_core"]
    assert h.persona.config.name == ("Seven" if first == "en" else "七号")


async def test_renaming_preserves_grounded_thoughts_and_does_not_respend_budget(harness):
    h = harness
    assert await h.service.reflect("u1", "p1") == "completed"
    h.persona.name = h.persona.config.name = "Another name"
    h.persona.updated_at = 2
    assert len((await h.service.page("u1", "p1")).items) == 1
    assert await h.service.reflect("u1", "p1") == "unchanged_or_budget"
    h.generate.assert_awaited_once()


async def test_active_english_upgrade_preserves_relationship_across_language_and_restart(
    harness, tmp_path, ensure_db_schema, monkeypatch,
):
    """Start with an original English ID, established relationship and grounded journal."""
    import sqlite3

    from alembic import command

    from magi.context.assembler import PromptContextAssembler
    from magi.context.renderer import PromptContextRenderer
    from magi.context.service import ContextAssemblyService
    from magi.db.runner import MIGRATION_TARGETS, _build_config
    from magi.personality.bootstrap_service import BootstrapDialogueService
    from magi.personality.growth_memory import GrowthMemoryEngine, InteractionType
    from magi.personality.persona_repository import PersonaRepository
    from magi.personality.persona_seed import load_preset, seed_builtin_personas
    from magi.personality.self_memory import SelfMemory
    from magi.personality.session_state import SessionStateEngine, SessionStateShift

    h = harness
    paths = SimpleNamespace(
        growth_db_path=h.store.db_path, emotional_db_path=tmp_path / "emotional.db",
        behavior_db_path=tmp_path / "behavior.db",
    )
    ensure_db_schema("emotional", paths.emotional_db_path)
    monkeypatch.setattr("magi.personality.self_memory.get_runtime_paths", lambda: paths)
    path = tmp_path / "registry.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "persona_registry")
    migration = _build_config(target, path)
    command.upgrade(migration, "v1")
    original = load_preset("qihao", "en")
    original.avatar = "old.svg"
    original.translations.clear()
    h.persona.name, h.persona.config = original.name, original
    h.persona.updated_at = h.persona.identity_revision = 17.625
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO personas(persona_id, name, slug, locale, config_json, is_builtin,
                                 seed_slug, created_at, updated_at)
            VALUES ('p1', 'Seven', 'qihao_en', 'en', ?, 1, 'qihao_en', 15, 17.625)
        """, (json.dumps(original.to_dict()),))
        db.execute("INSERT INTO persona_active VALUES (1, 'p1')")
    assert await h.service.reflect("u1", "p1") == "completed"
    thought = (await h.service.page("u1", "p1")).items[0]
    initial = SelfMemory("qihao_en", persona_id="p1", personality_config=original)
    await initial.init()
    growth = GrowthMemoryEngine(h.store.db_path, persona_id="p1")
    await growth.init()
    await growth.record_interaction("u1", InteractionType.CHAT)
    await BootstrapDialogueService(growth_engine=growth).mark_bootstrap_started(
        persona_name="qihao_en", persona_id="p1", user_id="u1", session_id="first",
    )
    norm = "Call me Rain."
    assert await growth.upsert_norm(
        user_id="u1", category="style", content=norm, evidence_text=norm,
        source_session_id="first", source_turn_id="name", source_event_ids=["name-user"],
    )
    h.evidence.user_confirmations = AsyncMock(
        side_effect=lambda uid, groups: {key: {"event_id": "name-user", "content": norm} for key in groups},
    )
    state = SessionStateEngine(str(paths.emotional_db_path), persona_id="p1")
    await state.apply_turn_outcome(
        outcome_id="s1", user_id="u1", session_id="first",
        shift=SessionStateShift(state_tag="engaged", reason="An ongoing conversation"),
    )
    relationship = await initial.get_relationship("u1")
    milestones = await initial.get_milestones()
    assert relationship and len(milestones) >= 2
    command.upgrade(migration, "head")
    saved = {"language": "en"}
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: saved["language"])
    for locale, header in (("zh", "# 角色：七号"), ("en", "# Persona: Seven"), ("zh", "# 角色：七号")):
        saved["language"] = locale
        repo = PersonaRepository(str(path))
        await repo.init()
        await seed_builtin_personas(repo, locale)
        assert await repo.get_active_id() == "p1" and await repo.count() == 4
        person = await repo.get_by_seed_slug("qihao")
        assert (person.persona_id, person.slug, person.identity_revision) == ("p1", "qihao_en", 17.625)
        memory = SelfMemory(person.slug, persona_id=person.persona_id, personality_config=person.config)
        await memory.init()
        assert await memory.get_relationship("u1") == relationship
        assert await memory.get_milestones() == milestones
        assert (await memory.get_session_state("first")).state_tag == "engaged"
        assert [row["content"] for row in await memory.list_relationship_norms("u1")] == [norm]
        bootstrap = BootstrapDialogueService(growth_engine=GrowthMemoryEngine(h.store.db_path, persona_id="p1"))
        assert not await bootstrap.needs_bootstrap_init(person.for_locale(locale).name, persona_id="p1")
        h.service.personas = repo
        assert (await h.service.page("u1", "p1")).items == [thought]
        assert await h.service.reflect("u1", "p1") == "unchanged_or_budget"
        prompt = await ContextAssemblyService(
            agent_id="chat", agent_type="chat",
            prompt_context_assembler=PromptContextAssembler(persona_journal_service_factory=lambda: h.service),
            prompt_context_renderer=PromptContextRenderer(), memory=memory, retrieval_memory_provider=None,
        ).build_prompt_package(
            user_id="u1", task_category="chat", include_tool_catalog=False, session_id="first",
            user_message="What about maintenance costs?", persona_id="p1",
        )
        assert header in prompt.system_prompt
        assert norm in prompt.working_context
        assert await h.service.relevant(user_id="u1", persona_id="p1", query="maintenance costs")
    h.generate.assert_awaited_once()
    other = await repo.get_by_seed_slug("chichi")
    assert not (await h.service.page("u1", other.persona_id)).items
    assert not await memory.list_relationship_norms("u1", persona_id=other.persona_id)
    h.evidence.user_confirmations.side_effect = None
    h.evidence.user_confirmations.return_value = {}
    assert not (await h.service.chat_state(user_id="u1", persona_id="p1", query="maintenance costs")).norms
    h.events[0]["content"] = "I meant something different."
    assert not (await h.service.page("u1", "p1")).items


async def test_dismissed_topic_cannot_be_recreated_by_new_run(harness):
    h = harness
    await h.service.reflect("u1", "p1")
    thought = (await h.service.page("u1", "p1")).items[0]
    await h.service.dismiss("u1", "p1", thought.id)
    await h.service.dismiss("u1", "p1", thought.id)
    h.events[0]["content"] += " More context."
    assert await h.service.reflect("u1", "p1") == "completed"
    assert json.loads(h.generate.await_args.args[0])["previous_thoughts"] == []
    assert (await h.service.page("u1", "p1")).items == []


@pytest.mark.parametrize("change", ["disabled", "clear", "delete", "persona", "identity"])
async def test_generation_rechecks_admission_before_write(harness, change):
    h = harness
    async def generate(_prompt):
        if change == "disabled":
            h.settings.enable_background_reflection = False
        elif change == "clear":
            h.evidence.memory.memory_operation_epoch = lambda: 2
        elif change == "delete":
            h.events.pop()
        elif change == "identity":
            h.persona.identity_revision = 2
        else:
            h.persona.updated_at = 2
        return json.dumps({"thoughts": [h.draft]})
    h.generate.side_effect = generate
    assert await h.service.reflect("u1", "p1") == "stale"
    h.verify.assert_not_awaited()
    assert (await h.service.page("u1", "p1")).items == []


async def test_unquoted_claim_rejected_and_disabled_feature_makes_no_call(harness):
    h = harness
    h.settings.enable_background_reflection = False
    assert await h.service.reflect("u1", "p1") == "disabled"
    h.generate.assert_not_awaited()
    h.settings.enable_background_reflection = True
    h.draft["sources"][0]["excerpt"] = "invented source text"
    h.generate.return_value = json.dumps({"thoughts": [h.draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    h.verify.assert_not_awaited()
    assert (await h.service.page("u1", "p1")).items == []


async def test_budget_is_shared_across_personas(harness):
    h = harness
    assert await h.store.reserve("u1", "p1", "one", daily_limit=2)
    assert await h.store.reserve("u1", "p2", "two", daily_limit=2)
    assert not await h.store.reserve("u1", "p3", "three", daily_limit=2)


@pytest.mark.parametrize("rejected", ["covered", "attributed"])
async def test_either_semantic_failure_excludes_the_draft(harness, rejected):
    h = harness
    h.verify.return_value = _verdicts({**APPROVE, rejected: False})
    assert await h.service.reflect("u1", "p1") == "completed"
    assert not (await h.service.page("u1", "p1")).items


async def test_only_first_approved_draft_for_a_topic_is_published(harness):
    h = harness
    first = dict(h.draft, content="I failed to consider maintenance.")
    second = dict(h.draft, kind="perspective", topic="maintenance costs", content="Costs matter.")
    h.generate.return_value = json.dumps({"thoughts": [h.draft, first, second]})
    h.verify.return_value = _verdicts({**APPROVE, "attributed": False}, APPROVE, APPROVE)
    assert await h.service.reflect("u1", "p1") == "completed"
    assert len(json.loads(h.verify.await_args.args[0])["thoughts"]) == 3
    (stored,) = await h.store.rows("u1", "p1")
    assert h.store.thought(stored).content == first["content"]


def _complete_quotes(h):
    return dict(h.draft, topic="Whole reply", sources=[{"event_id": "u1"}, {"event_id": "a2"}])


async def test_interleaved_reviews_restore_proposal_order_before_topic_selection(harness):
    h = harness
    second = _complete_quotes(h)
    third = dict(h.draft, topic=second["topic"], content="My answer overemphasized speed.")
    h.generate.return_value = json.dumps({"thoughts": [h.draft, second, third]})
    h.verify.side_effect = [
        _verdicts({**APPROVE, "covered": False}, APPROVE),
        _verdicts(APPROVE),
    ]
    assert await h.service.reflect("u1", "p1") == "completed"
    assert h.review_prompts == [reflection_inference.CONTEXT_REVIEW_PROMPT, reflection_inference.REVIEW_PROMPT]
    contextual, complete = [json.loads(call.args[0])["thoughts"] for call in h.verify.await_args_list]
    assert [t["content"] for t in contextual] == [h.draft["content"], third["content"]]
    assert [t["content"] for t in complete] == [second["content"]]
    assert all("context" not in c for c in complete[0]["citations"])
    item, = (await h.service.page("u1", "p1")).items
    assert item.content == second["content"]


@pytest.mark.parametrize("change", ["wrong_count", "revoked"])
async def test_mixed_reviews_recheck_permission_and_publish_atomically(harness, change):
    h = harness
    h.generate.return_value = json.dumps({"thoughts": [_complete_quotes(h), h.draft]})

    async def first_review(_):
        if change == "revoked":
            h.service.personas.get_active_id.return_value = "other"
        if h.verify.await_count > 1:
            return _verdicts(APPROVE, APPROVE)
        return _verdicts(APPROVE)

    h.verify.side_effect = first_review
    if change == "revoked":
        assert await h.service.reflect("u1", "p1") == "stale"
        h.verify.assert_awaited_once()
    else:
        with pytest.raises(ValueError):
            await h.service.reflect("u1", "p1")
        assert h.verify.await_count == 2
    assert not await h.store.rows("u1", "p1")


async def test_empty_generation_is_a_completed_noop(harness):
    h = harness
    h.generate.return_value = '{"thoughts":[]}'
    assert await h.service.reflect("u1", "p1") == "completed"
    assert await h.service.reflect("u1", "p1") == "unchanged_or_budget"
    h.verify.assert_not_awaited()


@pytest.mark.parametrize("response", [
    {"supported": [True]}, {"reviews": []}, {"reviews": [APPROVE, APPROVE]},
    {"reviews": [{"covered": "yes", "attributed": True}]}, {"reviews": [{"covered": True, "attributed": 1}]},
    {"reviews": [{"covered": True}]}, {"reviews": [{**APPROVE, "extra": True}]},
])
async def test_untyped_or_misaligned_review_cannot_publish_a_thought(harness, response):
    h = harness
    h.verify.return_value = json.dumps(response)
    with pytest.raises(ValueError):
        await h.service.reflect("u1", "p1")
    page = await h.service.page("u1", "p1")
    assert not page.items and page.last_status == "failed"


async def test_sharing_requires_opt_in_and_is_at_most_once_per_day(harness):
    h = harness
    await h.service.reflect("u1", "p1")
    assert (await h.service.share("u1")).thought is None
    h.settings.enable_proactive_sharing = True
    assert (await h.service.share("u1")).thought is not None
    assert (await h.service.share("u1")).thought is None


async def test_forgetting_source_scrubs_even_dismissed_thoughts(harness):
    h = harness
    await h.service.reflect("u1", "p1")
    thought = (await h.service.page("u1", "p1")).items[0]
    await h.service.dismiss("u1", "p1", thought.id)
    await h.store.forget_events(["e1"])
    assert await h.store.rows("u1", "p1") == []


async def test_assistant_only_claim_removed_before_review_without_losing_valid_sibling(harness):
    h = harness
    unsupported = {
        **h.draft, "kind": "perspective", "topic": "Unconfirmed preference",
        "content": "The user likes speed more than maintenance.",
        "sources": [h.draft["sources"][1]],
    }
    h.generate.return_value = json.dumps({"thoughts": [unsupported, h.draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    reviewed = json.loads(h.verify.await_args.args[0])
    assert [item["topic"] for item in reviewed["thoughts"]] == ["Maintenance costs"]
    assert [c["author"] for c in reviewed["thoughts"][0]["citations"]] == ["user", "assistant"]
    assert "evidence" not in reviewed
    assert [thought.topic for thought in (await h.service.page("u1", "p1")).items] == ["Maintenance costs"]


async def test_only_authored_material_reaches_independent_review_and_publication(harness):
    h = harness
    h.events[0]["content"] += "\n\n> I care only about speed."
    pasted = {
        **h.draft, "topic": "Quoted preference",
        "sources": [{"event_id": "u1", "excerpt": "I care only about speed."}, h.draft["sources"][1]],
    }
    h.generate.return_value = json.dumps({"thoughts": [pasted, h.draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    reviewed = json.loads(h.verify.await_args.args[0])
    assert [item["topic"] for item in reviewed["thoughts"]] == ["Maintenance costs"]
    assert "I care only about speed" not in h.verify.await_args.args[0]
    assert [thought.topic for thought in (await h.service.page("u1", "p1")).items] == ["Maintenance costs"]


@pytest.mark.parametrize("invented", [
    "我爸嘴上说清静，可把凳子搬到门口，就是盼着有人路过。",
    "他说“那我还落个清静”。",
    "Their neighbour said ‘It was too late’.",
])
async def test_invented_speech_is_reviewed_separately_from_self_criticism(harness, invented):
    h = harness
    h.events[0]["content"] = "他把凳子搬到门口了。希望热闹一点。"
    h.events[1]["content"] = "他肯定回你一句，‘那我还落个清静。’"
    bad = dict(h.draft, kind="perspective", topic="A fact", content=invented,
               sources=[{"event_id": "u1", "excerpt": "他把凳子搬到门口了"}])
    good = dict(h.draft, topic="Self-review", content="我偏说“那我还落个清静”，其实没依据。",
                sources=[{"event_id": "a2", "excerpt": "他肯定回你一句，‘那我还落个清静。’"}])
    h.generate.return_value = json.dumps({"thoughts": [bad, good]})
    h.verify.side_effect = [_verdicts({**APPROVE, "attributed": False}), _verdicts(APPROVE)]
    assert await h.service.reflect("u1", "p1") == "completed"
    assert h.review_prompts == [reflection_inference.CONTEXT_REVIEW_PROMPT, reflection_inference.REVIEW_PROMPT]
    (wrong,), (right,) = [json.loads(call.args[0])["thoughts"] for call in h.verify.await_args_list]
    assert wrong["content"] == invented and wrong["citations"][0]["author"] == "user"
    assert right["citations"][0]["author"] == "assistant"
    thought, = (await h.service.page("u1", "p1")).items
    assert thought.content == good["content"] and thought.citations[0].event_id == "e2"


async def test_invalid_reference_or_quote_cannot_sink_a_grounded_sibling(harness):
    h = harness
    h.generate.return_value = json.dumps({"thoughts": [
        dict(h.draft, sources=[{"event_id": "e2", "excerpt": "only on speed"}]),
        dict(h.draft, sources=[{"event_id": "a2", "excerpt": "I promised to call"}]),
        h.draft,
    ]})
    assert await h.service.reflect("u1", "p1") == "completed"
    record, = json.loads(h.verify.await_args.args[0])["thoughts"]
    assert [c["event_id"] for c in record["citations"]] == ["u1", "a2"]
    thought, = (await h.service.page("u1", "p1")).items
    assert [c.event_id for c in thought.citations] == ["e1", "e2"]


async def test_self_review_can_quote_the_personas_own_avoided_phrases(harness):
    h = harness
    h.persona.config.idiolect.vocab_avoided = ["好的", "收到"]
    h.events[0]["content"] = "请别再连着说‘好的，收到’。"
    h.events[1]["content"] = "好的，收到。"
    h.draft.update(topic="确认语", content="对方刚让我停用，我却又说了一遍“好的，收到”。",
                   applicability="确认收到请求时", sources=[
                       {"event_id": "u1", "excerpt": h.events[0]["content"]},
                       {"event_id": "a2", "excerpt": h.events[1]["content"]},
                   ])
    h.generate.return_value = json.dumps({"thoughts": [h.draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    h.verify.assert_awaited_once()
    thought, = (await h.service.page("u1", "p1")).items
    assert thought.content == h.draft["content"]


async def _make_descendant(h):
    """Generate a second thought with no shared direct sources."""
    h.events[0].update(turn_id="early", session_id="first")
    assert await h.service.reflect("u1", "p1") == "completed"
    first = (await h.service.page("u1", "p1")).items[0]
    h.events.extend([dict(event, event_id="new-" + event["event_id"], turn_id="late", session_id="second")
                     for event in h.events])
    h.evidence.recent.return_value = h.events[2:]
    successor = dict(h.draft, topic="Schedule")
    h.generate.return_value = json.dumps({"thoughts": [successor]})
    assert await h.service.reflect("u1", "p1") == "completed"
    assert len(json.loads(h.generate.await_args.args[0])["previous_thoughts"]) == 1
    items = (await h.service.page("u1", "p1")).items
    assert len(items) == 2
    return first, next(t for t in items if t.id != first.id)


@pytest.mark.parametrize("source", ["e1", "early", "session"])
async def test_forgetting_withdraws_derivatives_of_previous_thoughts(harness, source):
    from magi.memory.source_event_governance import chat_session_source_reference

    h = harness
    first, second = await _make_descendant(h)
    detail = await h.service.detail("u1", "p1", second.id)
    assert {e.event_id for e in detail.evidence} == {"new-e1", "new-e2"}
    await h.store.forget_events(["unrelated"])
    assert len((await h.service.page("u1", "p1")).items) == 2
    await h.service.dismiss("u1", "p1", first.id)
    assert (await h.service.page("u1", "p1")).items == []
    if source == "session":
        source = chat_session_source_reference(user_id="u1", session_id="first")
    await h.store.forget_events([source])
    assert await h.store.rows("u1", "p1") == []


async def test_short_quotes_can_keep_a_whole_correction_through_publication_and_read(harness):
    h = harness
    lines = [
        "Kai avoids cilantro.", "I will leave it out of your meal.",
        "That's Kai, not me. I want extra.", "Extra for you and none for Kai?",
        "Yes.", "Understood.",
    ]
    start = h.events[0]["timestamp"]
    h.events[:] = [
        dict(h.events[i % 2], content=line, timestamp=start + i, turn_id=f"t{i // 2}", event_id=f"e{i}")
        for i, line in enumerate(lines)
    ]
    sources = [{"event_id": f"{'ua'[i % 2]}{i + 1}"} for i in range(len(lines))]
    draft = dict(h.draft, topic="Meal order", sources=sources, applicability="When ordering food",
                 content="I mixed up the two orders. The user confirmed extra cilantro for them and none for Kai.")
    h.generate.return_value = json.dumps({"thoughts": [draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    record, = json.loads(h.verify.await_args.args[0])["thoughts"]
    assert h.review_prompts == [reflection_inference.QUOTED_DIALOGUE_PROMPT]
    assert [ref["quote"] for ref in record["citations"]] == lines
    assert "attribution_context" not in record
    item, = (await h.service.page("u1", "p1")).items
    assert [ref.event_id for ref in item.citations] == [e["event_id"] for e in h.events]
    detail = await h.service.detail("u1", "p1", item.id)
    assert [e.content for e in detail.evidence] == lines
    h.events[-1]["content"] = "Changed answer"
    assert not (await h.service.page("u1", "p1")).items


async def test_uncited_material_must_stay_visible_but_not_appear_as_a_citation(harness):
    h = harness
    h.events.append(dict(h.events[0], event_id="e3", turn_id="third", content="A child announced each subway stop."))
    h.draft["sources"][1]["event_id"] = "a3"
    h.generate.return_value = json.dumps({"thoughts": [h.draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    item = (await h.service.page("u1", "p1")).items[0]
    assert [e["event_id"] for e in json.loads(h.generate.await_args.args[0])["events"]] == ["u1", "u2", "a3"]
    assert {e.event_id for e in (await h.service.detail("u1", "p1", item.id)).evidence} == {"e1", "e2"}
    h.service._allow_events.side_effect = lambda rows, persona: {r["event_id"] for r in rows} - {"e3"}
    with pytest.raises(KeyError):
        await h.service.detail("u1", "p1", item.id)
    assert (await h.service.page("u1", "p1")).items == []
    await h.store.forget_events(["e3"])
    assert not await h.store.rows("u1", "p1")


@pytest.mark.parametrize("change", ["suppress", "delete", "edited"])
async def test_review_cannot_publish_after_prior_thought_lost_support(harness, change):
    h = harness
    first, _ = await _make_descendant(h)
    h.events.append(dict(h.events[0], event_id="third", session_id="second", turn_id="third",
                         timestamp=h.events[-1]["timestamp"] + 1, content="Reopen the maintenance schedule."))
    h.evidence.recent.return_value = h.events[2:]
    h.settings.reflection_daily_limit = 5

    async def review(_):
        if change == "suppress":
            await h.service.dismiss("u1", "p1", first.id)
        elif change == "delete":
            h.events.pop(0)
        else:
            h.events[0]["content"] += " changed"
        return _verdicts(APPROVE)

    h.verify.reset_mock()
    h.verify.side_effect = review
    assert await h.service.reflect("u1", "p1") == "stale"
    h.verify.assert_awaited_once()
    assert not (await h.service.page("u1", "p1")).items


@pytest.mark.parametrize("prefix", ["", "coverage_and_attribution:", "speaker_grounding:"])
async def test_old_receipts_cannot_authorize_reuse_or_block_fresh_review(harness, monkeypatch, prefix):
    h = harness
    h.settings.enable_proactive_sharing = True
    with monkeypatch.context() as legacy:
        old_revision = prefix + await h.evidence.governance_revision()
        legacy.setattr(h.service, "_governance_revision", AsyncMock(return_value=old_revision))
        assert await h.service.reflect("u1", "p1") == "completed"
        (item,) = (await h.service.page("u1", "p1")).items

    assert not (await h.service.page("u1", "p1")).items
    with pytest.raises(KeyError):
        await h.service.detail("u1", "p1", item.id)
    assert not (await h.service.chat_state(user_id="u1", persona_id="p1", query="maintenance", preview=True)).entries
    assert (await h.store.rows("u1", "p1"))[0]["status"] == "active"
    assert (await h.service.share("u1")).thought is None
    assert not await h.service.relevant(user_id="u1", persona_id="p1", query="maintenance")

    assert await h.service.reflect("u1", "p1") == "completed"
    assert not json.loads(h.generate.await_args.args[0])["previous_thoughts"]
    assert h.verify.await_count == 2
    (fresh,) = (await h.service.page("u1", "p1")).items
    assert fresh.id != item.id


async def test_incomplete_manifests_fail_closed_and_are_scrubbed_on_forget(harness):
    from magi.core.sqlite import sqlite_connection_async

    h = harness
    await h.service.reflect("u1", "p1")
    async with sqlite_connection_async(h.store.db_path) as db:
        await db.execute("UPDATE persona_reflections SET evidence_json='{}'")
        await db.commit()
    assert not (await h.service.page("u1", "p1")).items
    await h.store.forget_events(["uncited"])
    assert not await h.store.rows("u1", "p1")


async def _apply_limit(h, text):
    from magi.personality.growth_memory import GrowthMemoryEngine

    growth = GrowthMemoryEngine(h.store.db_path, persona_id="p1")
    saved = await growth.upsert_norm(
        user_id="u1", category="boundary", content=text, evidence_text=text,
        source_turn_id="limit-turn", source_session_id="chat", source_event_ids=["reply"],
    )
    h.evidence.user_confirmations = AsyncMock(
        side_effect=lambda uid, groups: {group: {"event_id": "limit-user", "content": text} for group in groups},
    )
    return growth, saved


async def test_confirmation_without_an_original_id_cannot_authorize_a_norm(harness):
    h = harness
    text = "以后聊我爸的事，别替他猜心思。"
    await _apply_limit(h, text)
    h.evidence.user_confirmations.side_effect = lambda uid, groups: {group: {"content": text} for group in groups}
    policy = await h.service._policy("u1", "p1")
    assert policy.unresolved_limit
    assert not policy.limits
    h.service._allow_events.assert_not_awaited()


@pytest.mark.parametrize("field", ["topic", "content", "applicability"])
async def test_limit_hides_prior_interpretation_without_deleting_it(harness, field):
    h = harness
    h.events[0]["content"] = "爸爸在门口坐了一会儿。"
    h.draft.update(kind="perspective", topic="门口", content="爸爸坐了一会儿。",
                   applicability="谈起门口的场景", sources=[{"event_id": "u1", "excerpt": "门口坐了一会儿"}])
    h.draft[field] = "他其实是在等人吧。"
    h.generate.return_value = json.dumps({"thoughts": [h.draft]})
    await h.service.reflect("u1", "p1")
    item = (await h.service.page("u1", "p1")).items[0]
    state = await h.service.chat_state(user_id="u1", persona_id="p1", query="门口")
    assert state.entries
    growth, saved = await _apply_limit(h, "以后聊我爸的事，别替他猜心思。")
    with pytest.raises(RuntimeError, match="limits changed"):
        await state.before_dispatch()
    assert not (await h.service.page("u1", "p1")).items
    assert (await h.store.rows("u1", "p1"))[0]["status"] == "active"
    with pytest.raises(KeyError):
        await h.service.detail("u1", "p1", item.id)
    assert not await h.service.relevant(user_id="u1", persona_id="p1", query="门口")
    h.settings.enable_proactive_sharing = True
    assert not (await h.service.share("u1")).thought
    h.events.append(dict(h.events[0], event_id="new", turn_id="new", content="门口坐了一会儿"))
    assert await h.service.reflect("u1", "p1") == "completed"
    assert not json.loads(h.generate.await_args.args[0])["previous_thoughts"]
    assert h.verify.await_count == 1
    assert await growth.delete_norm("u1", saved.norm_id)
    assert (await h.service.page("u1", "p1")).items[0].id == item.id
    assert (await h.service.share("u1")).thought.id == item.id


async def test_preview_does_not_retire_or_persist_invalid_evidence(harness):
    from magi.core.sqlite import sqlite_read_only_scope

    h = harness
    assert await h.service.reflect("u1", "p1") == "completed"
    before = await h.store.rows("u1", "p1")
    params = dict(user_id="u1", persona_id="p1", query="How about maintenance?", preview=True)
    with sqlite_read_only_scope():
        revision = await h.service.preview_revision("u1", "p1")
        state = await h.service.chat_state(**params)
        assert state.entries
        await state.before_dispatch()
        h.events.pop()
        with pytest.raises(RuntimeError, match="authorization expired"):
            await state.before_dispatch()
        assert not (await h.service.chat_state(**params)).entries
        assert await h.service.preview_revision("u1", "p1") != revision
        # The settings page also mounts the inspection panel on the way to a trial.
        assert not (await h.service.page("u1", "p1")).items
        with pytest.raises(KeyError):
            await h.service.detail("u1", "p1", before[0]["id"])
    assert await h.store.rows("u1", "p1") == before
    assert not await h.service.relevant(user_id="u1", persona_id="p1", query=params["query"])
    assert (await h.store.rows("u1", "p1"))[0]["status"] == "stale"


async def test_preview_skips_external_ranking_and_keeps_boundaries_for_changed_identity(harness, monkeypatch):
    from magi.core.sqlite import sqlite_read_only_scope

    h = harness
    assert await h.service.reflect("u1", "p1") == "completed"
    external = SimpleNamespace(embed_text=AsyncMock(), local_query_ready=lambda: False)
    monkeypatch.setattr(h.service, "_embeddings", external)
    params = dict(user_id="u1", persona_id="p1", query="How about maintenance?", preview=True)
    revision = await h.service.preview_revision("u1", "p1")
    empty = await h.service.chat_state(**{**params, "query": "Weather"})
    assert not empty.entries and not empty.norms
    await _apply_limit(h, "Don't bring up maintenance unless I ask.")
    with sqlite_read_only_scope():
        with pytest.raises(RuntimeError, match="limits changed"):
            await empty.before_dispatch()
        assert await h.service.preview_revision("u1", "p1") != revision
        original = await h.service.chat_state(**params)
        assert original.entries and original.norms
        changed = await h.service.chat_state(**params, include_perspectives=False)
        assert not changed.entries and changed.norms == original.norms
        await changed.before_dispatch()
    assert not h.service._reflection_embedding_cache
    external.embed_text.assert_not_awaited()


async def test_proactive_opt_out_still_allows_an_explicit_question(harness):
    h = harness
    assert await h.service.reflect("u1", "p1") == "completed"
    await _apply_limit(h, "Don't bring up maintenance unless I ask.")
    h.settings.enable_proactive_sharing = True
    assert not (await h.service.share("u1")).thought
    assert not await h.service.relevant(user_id="u1", persona_id="p1", query="speed")
    state = await h.service.chat_state(user_id="u1", persona_id="p1", query="How about maintenance?")
    assert state.entries and state.norms
    await state.before_dispatch()
    h.events.pop()
    with pytest.raises(RuntimeError, match="authorization expired"):
        await state.before_dispatch()


async def test_continuation_can_rank_but_cannot_authorize_a_restricted_subject(harness):
    h = harness
    assert await h.service.reflect("u1", "p1") == "completed"
    prior = AttentionExchange("t1", "How about maintenance?", "Let's see.")
    hints = ReflectionHints(exchanges=(prior,))
    assert not (await h.service.chat_state(
        user_id="u1", persona_id="p1", query="It needs repairs.", hints=hints,
    )).entries
    query = "Speed?"
    assert not await h.service.relevant(user_id="u1", persona_id="p1", query=query)
    state = await h.service.chat_state(user_id="u1", persona_id="p1", query=query, hints=hints)
    assert state.entries
    await state.before_dispatch()

    await _apply_limit(h, "Don't bring up maintenance unless I ask.")
    with pytest.raises(RuntimeError, match="limits changed"):
        await state.before_dispatch()
    restricted = await h.service.chat_state(user_id="u1", persona_id="p1", query=query, hints=hints)
    assert not restricted.entries
    explicit = await h.service.chat_state(user_id="u1", persona_id="p1", query=prior.user_text, hints=hints)
    assert explicit.entries
    h.evidence.governance_revision.return_value = "r2"
    with pytest.raises(RuntimeError, match="authorization expired"):
        await explicit.before_dispatch()


async def test_limit_arriving_during_generation_aborts_review(harness):
    h = harness

    async def generate(_prompt):
        await _apply_limit(h, "今天别主动找我。")
        return json.dumps({"thoughts": [h.draft]})

    h.generate.side_effect = generate
    assert await h.service.reflect("u1", "p1") == "stale"
    h.verify.assert_not_awaited()
    assert not await h.store.rows("u1", "p1")


async def test_unrelated_material_does_not_inherit_withdrawal_dependencies(harness):
    h = harness
    assert await h.service.reflect("u1", "p1") == "completed"
    h.events.extend([dict(h.events[0], event_id="later", content="I finished a puzzle."),
                     dict(h.events[1], event_id="later2", content="How about maintenance costs?")])
    h.evidence.recent.return_value = h.events[2:]
    h.draft.update(kind="perspective", topic="Puzzle", content="I like this puzzle.",
                   sources=[{"event_id": "u1", "excerpt": "finished a puzzle"}])
    h.generate.return_value = json.dumps({"thoughts": [h.draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    assert json.loads(h.generate.await_args.args[0])["previous_thoughts"] == []
    await h.store.forget_events(["e1"])
    assert [t.topic for t in (await h.service.page("u1", "p1")).items] == ["Puzzle"]


@pytest.mark.parametrize("stage", ["generate", "review", "publish"])
async def test_persona_switch_revokes_each_journal_use(harness, stage):
    h = harness
    active = h.service.personas.get_active_id
    active.side_effect = ["p1"] * ["generate", "review", "publish"].index(stage) + ["other"]
    assert await h.service.reflect("u1", "p1") == "stale"
    assert h.generate.await_count == int(stage != "generate")
    assert h.verify.await_count == int(stage == "publish")
    assert not await h.store.rows("u1", "p1")


async def test_reloading_authorization_at_review_rolls_back_the_whole_publication(harness, monkeypatch):
    h = harness
    assert await h.service.reflect("u1", "p1") == "completed"
    initial = await h.store.rows("u1", "p1")
    h.events.append(dict(h.events[0], event_id="e3", turn_id="third",
                         timestamp=h.events[-1]["timestamp"] + 1, content="Different exchange."))
    h.generate.return_value = json.dumps({"thoughts": [h.draft, dict(h.draft, topic="A second view")]})

    async def reload_settings(_):
        renewed = h.settings.model_copy()
        monkeypatch.setattr(
            "magi.personality.persona_journal_service.get_config",
            lambda: SimpleNamespace(agent=SimpleNamespace(personality=renewed)),
        )
        return _verdicts(APPROVE, APPROVE)

    h.verify.reset_mock()
    h.verify.side_effect = reload_settings
    assert await h.service.reflect("u1", "p1") == "stale"
    h.verify.assert_awaited_once()
    assert await h.store.rows("u1", "p1") == initial


async def test_imported_material_cannot_enter_reflection_or_its_lineage(harness):
    h = harness
    h.events.insert(0, dict(h.events[0], event_id="e3", source="history_import", content="Private import"))
    assert await h.service.reflect("u1", "p1") == "completed"
    assert "Private import" not in h.generate.await_args.args[0]
    row, = await h.store.rows("u1", "p1")
    assert set(json.loads(row["evidence_json"])["events"]) == {"e1", "e2"}
    h.events[1]["source"] = "calendar"
    assert not (await h.service.page("u1", "p1")).items


async def test_quiet_journal_requires_user_material_and_never_splits_a_late_correction(harness):
    h = harness
    h.evidence.last_chat_at.return_value = time.time()
    assert await h.service.reflect("u1", "p1") == "waiting_for_idle"
    h.evidence.recent.assert_not_awaited()
    h.evidence.last_chat_at.return_value = 0
    h.events.insert(0, dict(h.events[0], event_id="unrelated", content="Another persona"))
    h.service._allow_events.side_effect = lambda rows, persona: {r["event_id"] for r in rows} - {"unrelated"}
    h.events.insert(0, dict(h.events[1], event_id="overlong", content="x" * 1800 + "I take that back"))
    h.events[2]["author_type"] = "assistant"
    assert await h.service.reflect("u1", "p1") == "no_material"
    h.generate.assert_not_awaited()
    h.events[2]["author_type"] = "user"
    assert await h.service.reflect("u1", "p1") == "completed"
    assert {e["event_id"] for e in json.loads(h.generate.await_args.args[0])["events"]} == {"u1", "a2"}


@pytest.mark.parametrize("same_session", [False, True])
async def test_unrelated_or_later_reply_is_not_a_prompt_for_a_user_quote(harness, same_session):
    h = harness
    if not same_session:
        h.events.append(dict(h.events[0], event_id="e3", timestamp=h.events[1]["timestamp"] + 1,
                             session_id="other", turn_id="later", content="I collect books."))
    sources = [{"event_id": "a2"}, {"event_id": "u1" if same_session else "u3"}]
    h.generate.return_value = json.dumps({"thoughts": [dict(h.draft, sources=sources)]})
    assert await h.service.reflect("u1", "p1") == "completed"
    assert h.review_prompts == [reflection_inference.REVIEW_PROMPT]
    item, = json.loads(h.verify.await_args.args[0])["thoughts"]
    assert [c["event_id"] for c in item["citations"]] == [s["event_id"] for s in sources]


@pytest.mark.parametrize("reverse", [False, True])
async def test_cited_question_frames_its_answer_without_borrowing_other_entries(harness, reverse):
    h = harness
    lines = ["This is for my uncle.", "What should I edit?", "I work in a hospital.", "Noted.", "I play piano."]
    h.events[:] = [
        dict(h.events[i % 2], event_id=f"e{i}", turn_id=f"t{i // 2}", timestamp=100 + i, content=line,
             session_id="other" if i == 4 else "editing")
        for i, line in enumerate(lines)
    ]
    supplied = dict(h.draft, kind="perspective", topic="Work", content="The user works in a hospital.",
                    sources=[{"event_id": key} for key in ("u1", "a2", "u3", "a4")])
    own = dict(h.draft, kind="perspective", topic="Music", content="The user plays piano.", sources=[{"event_id": "u5"}])
    drafts = [own, supplied] if reverse else [supplied, own]
    h.generate.return_value = json.dumps({"thoughts": drafts})
    rejected = dict(covered=True, attributed=False)
    h.verify.return_value = _verdicts(APPROVE, rejected) if reverse else _verdicts(rejected, APPROVE)
    assert await h.service.reflect("u1", "p1") == "completed"
    assert h.review_prompts == [reflection_inference.QUOTED_DIALOGUE_PROMPT]
    entries = json.loads(h.verify.await_args.args[0])["thoughts"]
    work, music = sorted(entries, key=lambda item: len(item["citations"]), reverse=True)
    assert [c["quote"] for c in work["citations"]] == lines[:4]
    assert [c["quote"] for c in music["citations"]] == lines[4:]
    assert all("attribution_context" not in item for item in entries)
    approved, = (await h.service.page("u1", "p1")).items
    assert approved.topic == "Music"


@pytest.mark.parametrize("review_question", [False, True])
async def test_framing_reply_cannot_become_evidence_for_a_sibling(harness, review_question):
    h = harness
    lines = ["I am editing a letter.", "Which sentence?", "I work in a hospital.", "Noted."]
    h.events[:] = [
        dict(h.events[i % 2], event_id=f"e{i}", turn_id=f"t{i // 2}", timestamp=100 + i, content=line)
        for i, line in enumerate(lines)
    ]
    drafts = [dict(h.draft, kind="perspective", topic="Employment",
                   content="The user works in a hospital.", sources=[{"event_id": "u3"}])]
    rejected = {"covered": True, "attributed": False}
    if review_question:
        drafts.append(dict(h.draft, topic="Editing", content="I asked for the sentence to edit.",
                           sources=[{"event_id": "u1"}, {"event_id": "a2"}]))
    h.generate.return_value = json.dumps({"thoughts": drafts})
    h.verify.return_value = _verdicts(rejected, APPROVE) if review_question else _verdicts(rejected)
    assert await h.service.reflect("u1", "p1") == "completed"
    h.verify.assert_awaited_once()
    entries = json.loads(h.verify.await_args.args[0])["thoughts"]
    if review_question:
        assert h.review_prompts == [reflection_inference.CONTEXT_REVIEW_PROMPT]
        assert [c["quote"] for c in entries[0]["citations"]] == [lines[2]]
        assert [c["content"] for c in entries[0]["attribution_context"]] == lines[:2]
        assert [c["quote"] for c in entries[1]["citations"]] == lines[:2]
        kept, = (await h.service.page("u1", "p1")).items
        assert kept.topic == "Editing"
    else:
        assert h.review_prompts == [reflection_inference.DIALOGUE_REVIEW_PROMPT]
        framing, quote = entries[0]["dialogue"]
        assert framing["context"] == lines[1] and "quote" not in framing
        assert quote["quote"] == lines[2]
        assert [m["context"] for m in entries[0]["uncited_user_context"]] == [lines[0]]
        assert not (await h.service.page("u1", "p1")).items


async def test_later_feedback_is_ordered_and_reviewed_separately_from_the_original_reply(harness):
    h = harness
    texts = ["我当场卡了好一会儿。", "嗯，我听着，你慢慢说。",
             "小周没替我接话，安安静静等我自己讲完了。", "我也听着，你慢慢说。",
             "其实今天最让我开心的就是这几秒钟。", "真好。"]
    messages = [
        dict(h.events[i % 2], event_id=f"e{i}", turn_id=f"private-{i // 2}", session_id="hidden-session",
             timestamp=100 + i // 2, content=text)
        for i, text in enumerate(texts)
    ]
    # The record seen first was projected last. An orphan reply in another
    # session has the same turn string as a valid one and must not pair with it.
    h.events[:] = [dict(messages[-1], session_id="other", event_id="lost", content="Unverified"),
                   messages[5], messages[2], messages[4], messages[3], messages[1], messages[0]]
    h.draft.update(topic="等待", content="我当时以为卡住是件难过的事，后来才听出这几秒让你开心。",
                   applicability="当再次聊起这段早会时", sources=[
                       {"event_id": "u5", "excerpt": "最让我开心的就是这几秒钟"},
                       {"event_id": "a2", "excerpt": "你慢慢说"},
                       {"event_id": "u1", "excerpt": "我当场卡了好一会儿"},
                   ])
    h.generate.return_value = json.dumps({"thoughts": [h.draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    incoming = h.generate.await_args.args[0]
    assert "hidden-session" not in incoming and "private-" not in incoming and "Unverified" not in incoming
    window = json.loads(incoming)["events"]
    assert [event["content"] for event in window] == texts
    assert [event["turn"] for event in window] == [1, 1, 2, 2, 3, 3]
    review = h.verify.await_args.args[0]
    assert "真好" not in review and "hidden-session" not in review
    thought, = json.loads(review)["thoughts"]
    assert h.review_prompts == [reflection_inference.DIALOGUE_REVIEW_PROMPT]
    assert [m["context"] for m in thought["uncited_user_context"]] == texts[2:3]
    assert [(c["order"], c["turn"], c["author"]) for c in thought["dialogue"]] == [
        (1, 1, "user"), (2, 1, "assistant"), (4, 2, "assistant"), (5, 3, "user"),
    ]
    prompt = thought["dialogue"][2]
    assert prompt["context"] == texts[3] and "quote" not in prompt and "event_id" not in prompt
    assert [c["event_id"] for c in thought["dialogue"] if "quote" in c] == ["u1", "a2", "u5"]
    row, = await h.store.rows("u1", "p1")
    assert set(json.loads(row["evidence_json"])["events"]) == {f"e{i}" for i in range(6)}
    detail = await h.service.detail("u1", "p1", row["id"])
    assert [e.event_id for e in detail.evidence] == ["e0", "e1", "e4"]
    # Even uncited framing can disqualify an interpretation, so it remains a withdrawal dependency.
    h.events.remove(messages[2])
    assert not (await h.service.page("u1", "p1")).items


async def test_core_change_retires_past_views_without_invalidating_or_copying_evidence(harness):
    h = harness
    h.settings.reflection_daily_limit = 4
    assert await h.service.reflect("u1", "p1") == "completed"
    original, = await h.store.rows("u1", "p1")
    h.persona.updated_at = h.persona.identity_revision = 2
    assert not (await h.service.page("u1", "p1")).items
    with pytest.raises(KeyError):
        await h.service.detail("u1", "p1", original["id"])
    assert not await h.service.relevant(user_id="u1", persona_id="p1", query="maintenance costs")
    assert await h.store.rows("u1", "p1") == [original]

    assert await h.service.reflect("u1", "p1") == "completed"
    new, = await h.store.rows("u1", "p1", persona_revision=2)
    assert new["id"] != original["id"]
    assert await h.store.rows("u1", "p1", persona_revision=1) == [original]
    h.persona.updated_at = h.persona.identity_revision = 3
    assert not (await h.service.page("u1", "p1")).items
    await h.store.forget_events(["e1"])
    assert await h.store.rows("u1", "p1") == []


@pytest.fixture
def bubble_feedback(harness):
    """Exercise the real journal transcript receipt against a two-bubble reply."""
    from functools import partial

    from magi.chat.contracts import ChatMessageRecord
    from magi.chat.task_agent.previous_exchange import verified_originals

    h = harness
    receipt = {
        "reply_feedback_scope": "relationship",
        "feedback_target_message_id": "second-bubble",
        "feedback_target_turn_id": "early",
    }

    def message(identity, turn, text, role="assistant", **kwargs):
        return ChatMessageRecord(
            message_id=identity, user_id="u1", session_id="first", turn_id=turn,
            role=role, message_kind="assistant_rhythm_segment" if role == "assistant" else "user_text",
            content_text=text, payload_json=json.dumps(receipt if turn == "later" else {}),
            is_final=True, is_visible=True, created_at_ms=1, sequence_no=1,
            replaces_message_id=None, replaced_by_message_id=None, persona_id="p1", **kwargs,
        )

    h.transcript = {
        "early": [message("question", "early", "Bad day.", "user"),
                  message("first-bubble", "early", "All that work!"),
                  message("second-bubble", "early", "Make a plan.")],
        "later": [message("reaction", "later", "When I vent, don't make plans.", "user",
                          reply_to_message_id="second-bubble"),
                  message("ack", "later", "Got it.")],
    }
    h.events.clear()
    for t, parts in h.transcript.items():
        for role in ("user", "assistant"):
            messages = [m for m in parts if m.role == role]
            h.events.append({
                "event_id": f"{t}-{role}", "session_id": "first", "turn_id": t, "user_id": "u1",
                "source": "chat", "timestamp": len(h.events) + 1, "source_item_id": messages[0].message_id,
                "author_type": role, "content": "\n".join(m.content_text for m in messages),
                "metadata_json": receipt if role == "user" and t == "later" else {},
            })
    store = SimpleNamespace(load_completed_transcripts=AsyncMock(return_value=h.transcript))
    h.service._allow_events = partial(verified_originals, store)
    h.draft.update(
        topic="Venting", content="My suggestion came too soon.", applicability="During a complaint",
        sources=[{"event_id": "u3", "excerpt": "When I vent"},
                   {"event_id": "a2"}],
    )
    h.generate.return_value = json.dumps({"thoughts": [h.draft]})
    return h


async def test_feedback_review_targets_exact_bubble_and_binds_both_sources(bubble_feedback):
    h = bubble_feedback
    assert await h.service.reflect("u1", "p1") == "completed"
    prompt = h.generate.await_args.args[0]
    assert "second-bubble" not in prompt and "All that work!" not in prompt
    events = json.loads(prompt)["events"]
    anchor = {"scope": "relationship", "target_event_id": "a2"}
    assert events[1]["content"] == ["Make a plan."]
    assert events[1]["selected_bubbles_only"] is True
    assert events[2]["reply_feedback"] == {**anchor, "bubble": "Make a plan."}
    reviewed = h.verify.await_args.args[0]
    assert "All that work!" not in reviewed and "Bad day." not in reviewed
    feedback, reply = json.loads(reviewed)["thoughts"][0]["citations"]
    assert feedback["reply_feedback"] == anchor
    assert feedback["context"] == "When I vent, don't make plans."
    assert reply["quote"] == "Make a plan." and "context" not in reply
    (thought,) = (await h.service.page("u1", "p1")).items
    detail = await h.service.detail("u1", "p1", thought.id)
    assert [(item.author_type, item.content) for item in detail.evidence] == [
        ("assistant", "Make a plan."), ("user", "When I vent, don't make plans."),
    ]
    # The combined reply and its first source ID stay identical.
    h.transcript["early"][2].message_id = "different-bubble"
    assert not (await h.service.page("u1", "p1")).items


@pytest.mark.parametrize("obstacle", ["turn", "other_persona", "wrong_target", "wrong_scope",
                                      "wrong_session", "missing_target", "hidden", "clipped", "out_of_order"])
async def test_feedback_requires_the_original_exchange_and_scope(bubble_feedback, obstacle):
    h = bubble_feedback
    target = h.transcript["early"][2]
    feedback = h.events[2]
    if obstacle == "turn":
        feedback["metadata_json"]["reply_feedback_scope"] = "turn"
        h.transcript["later"][0].payload_json = json.dumps(feedback["metadata_json"])
    elif obstacle == "other_persona":
        target.persona_id = "p2"
    elif obstacle == "wrong_target":
        feedback["metadata_json"]["feedback_target_message_id"] = "first-bubble"
    elif obstacle == "wrong_scope":
        feedback["metadata_json"]["reply_feedback_scope"] = "user"
    elif obstacle == "wrong_session":
        target.session_id = "other"
    elif obstacle == "missing_target":
        h.events.pop(1)
    elif obstacle == "hidden":
        target.is_visible = False
    elif obstacle == "clipped":
        h.events.pop(0)
    elif obstacle == "out_of_order":
        feedback["timestamp"] = 0
    h.generate.return_value = '{"thoughts":[]}'
    result = await h.service.reflect("u1", "p1")
    if h.generate.await_count:
        prompt = h.generate.await_args.args[0]
        assert "When I vent" not in prompt and "Got it" not in prompt
    else:
        assert result == "no_material"
    assert not (await h.service.page("u1", "p1")).items


@pytest.mark.parametrize("unsupported", ["other_bubble", "wrong_turn", "preference", "missing_answer", "missing_feedback"])
async def test_feedback_is_only_evidence_for_review_of_the_target(bubble_feedback, unsupported):
    h = bubble_feedback
    if unsupported == "missing_feedback":
        h.draft["sources"].pop(0)
    elif unsupported == "other_bubble":
        h.draft["sources"][1]["excerpt"] = "All that work!"
    elif unsupported == "wrong_turn":
        h.draft["sources"][1] = {"event_id": "a4", "excerpt": "Got it."}
    else:
        h.draft["kind"] = "perspective"
        if unsupported == "missing_answer":
            h.draft["sources"].pop()
    h.generate.return_value = json.dumps({"thoughts": [h.draft]})
    assert await h.service.reflect("u1", "p1") == "completed"
    h.verify.assert_not_awaited()
    assert not (await h.service.page("u1", "p1")).items


@pytest.mark.parametrize("source", ["early-user", "early-assistant", "later-user"])
async def test_feedback_thought_is_withdrawn_with_any_source(bubble_feedback, source):
    h = bubble_feedback
    assert await h.service.reflect("u1", "p1") == "completed"
    assert len((await h.service.page("u1", "p1")).items) == 1
    h.events[:] = [event for event in h.events if event["event_id"] != source]
    assert not (await h.service.page("u1", "p1")).items
    await h.store.forget_events([source])
    assert not await h.store.rows("u1", "p1")


@pytest.mark.parametrize("source", ["early-assistant", "later-user"])
async def test_projected_feedback_uses_the_same_correction_barriers_as_chat(
    bubble_feedback, tmp_path, source,
):
    from dataclasses import replace

    import aiosqlite

    from _shared.memory_stores import build_memory_store
    from magi.chat.projector import ChatProjector
    from magi.memory.event_translation import translate
    from magi.memory.reflection_evidence import JournalEvidenceReader

    h = bubble_feedback
    memory = build_memory_store(
        persist_dir=str(tmp_path / "memory"), l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"), enable_l0=False, enable_l2=False,
        enable_l3=False, enable_l4=False,
    )
    await memory.initialize(start_workers=False)
    try:
        bus = AsyncMock()
        projector = ChatProjector(event_bus=bus)
        for event in h.events:
            project = (projector.project_user_message if event["author_type"] == "user"
                       else projector.project_assistant_message)
            await project(
                user_id=event["user_id"], session_id=event["session_id"], turn_id=event["turn_id"],
                message_id=event["source_item_id"], created_at_ms=event["timestamp"] * 1000,
                content=event["content"],
                **({"standalone_text": False, "metadata": event["metadata_json"]} if event["author_type"] == "user" else {}),
            )
            row = translate(bus.publish.await_args.args[0])
            await memory.ingest_event(replace(row, event_id=event["event_id"]))
        h.service.evidence = JournalEvidenceReader(memory)
        assert await h.service.reflect("u1", "p1") == "completed"
        assert len((await h.service.page("u1", "p1")).items) == 1
        async with aiosqlite.connect(memory.memory_db_path) as db:
            await db.execute("""INSERT INTO memory_corrections(
                correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
                correction_kind,before_json,source_event_id,created_at
            ) VALUES('fix','req','u1','assertion','target','slot','fp','record_error','{}','new',1)""")
            await db.execute("""INSERT INTO memory_correction_evidence_events(
                correction_id,event_id,target_kind,created_at) VALUES('fix',?,'assertion',1)""", (source,))
            await db.commit()
        assert not (await h.service.page("u1", "p1")).items
        assert not await h.service.relevant(user_id="u1", persona_id="p1", query="Venting")
    finally:
        await memory.shutdown()


async def test_target_changed_during_generation_is_never_sent_for_review(bubble_feedback):
    h = bubble_feedback

    async def resegment(_prompt):
        # Keep the same two message IDs and full source text, but change the
        # selected bubble by moving a line across the bubble boundary.
        first, second = h.transcript["early"][1:]
        first.content_text = "All that work!"
        second.content_text = "Really.\nMake a plan."
        return h.generate.return_value

    h.transcript["early"][1].content_text = "All that work!\nReally."
    h.events[1]["content"] = "All that work!\nReally.\nMake a plan."
    h.generate.side_effect = resegment
    assert await h.service.reflect("u1", "p1") == "stale"
    h.verify.assert_not_awaited()
    assert not await h.store.rows("u1", "p1")
