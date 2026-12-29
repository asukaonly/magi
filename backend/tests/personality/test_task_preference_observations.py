"""Accepted user statements are the authority for cross-session task defaults."""

from types import SimpleNamespace

import pytest

from magi.context import ContextAssemblyService, PromptContextAssembler, PromptContextRenderer
from magi.context.retrieval import ContextRetrievalService
from magi.memory.l4.procedural_memory import L4ProceduralMemoryStore
from magi.personality.interaction_analyzer import InteractionObservation
from magi.personality.interaction_observation_router import apply_interaction_observations
from magi.personality.persona_seed import load_preset
from magi.personality.self_memory import SelfMemory


@pytest.fixture
async def memory(tmp_path):
    store = L4ProceduralMemoryStore(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    await store.initialize()
    try:
        yield SimpleNamespace(l4=store)
    finally:
        await store.shutdown()


async def _observe(memory, text, when=1, *, persona="one", **arguments):
    args = dict(task_scope="周报", dimension="", evidence_text=text, operation="set", confidence=0.96)
    return await apply_interaction_observations(
        observations=[InteractionObservation("task_preference", {**args, **arguments})],
        outcome_id=f"observation-{when}", user_id="owner", user_message=text, unified_memory=memory,
        self_memory=None, persona_id=persona, session_id="earlier", turn_id=f"t{when}",
        accepted_at=when, source_event_ids=(f"user-{when}",),
    )


async def _render(memory, query="起草周报", *, allow=True, persona="one"):
    assembly = ContextAssemblyService(
        agent_id="chat", agent_type="chat",
        prompt_context_assembler=PromptContextAssembler(), prompt_context_renderer=PromptContextRenderer(),
        memory=SelfMemory("qihao", persona_id=persona, personality_config=load_preset("qihao", "zh"),
                          enable_evolution=False),
        retrieval_memory_provider=ContextRetrievalService(unified_memory=memory).build_retrieved_memory_payload,
    )
    package = await assembly.build_prompt_package(
        user_id="owner", session_id="later", user_message=query, task_category="general",
        persona_id=persona, allow_implicit_memory=allow,
    )
    assert package.memory_retrieval_status not in {"unavailable", "failed"}
    return package


@pytest.mark.asyncio
async def test_observer_cannot_create_or_delete_a_default_from_weak_evidence(memory):
    for index, text in enumerate([
        "这次周报先写风险。", "你觉得以后周报先写风险好吗？", "同事说以后周报先写风险。",
        "“以后周报先写风险。”", "假设以后周报先写风险。", "上次周报先写风险挺好。",
        "今后周报先写风险，今天这次先写结论。", "不要记住我喜欢周报先写风险。",
    ]):
        assert not await _observe(memory, text, index + 1)
    for options in [
        {"confidence": True}, {"confidence": None}, {"confidence": float("nan")}, {"confidence": .5}, {"confidence": "0.9"},
        {"operation": "withdraw"}, {"operation": "delete"}, {"persona": None}, {"task_scope": "报"},
        {"task_scope": "weekly report"}, {"dimension": "opening"}, {"dimension": None},
        {"evidence_text": "周报先写风险"}, {"task_scope": ["周报"]},
    ]:
        assert not await _observe(memory, "以后周报先写风险。", **options)
    assert not await _observe(memory, "撤销周报默认值。")
    assert not await _observe(memory, "别把周报默认样式记下来。", operation="withdraw")
    assert "User task defaults" not in (await _render(memory)).working_context


@pytest.mark.asyncio
async def test_current_rule_is_a_default_and_inflight_correction_or_withdrawal_revokes_it(memory):
    yes, no = "以后周报先写风险。", "今后周报不要先写风险。"
    assert await _observe(memory, yes)
    first = await _render(memory)
    assert yes in first.working_context
    assert "never authorizes" in first.working_context
    assert yes not in (await _render(memory, allow=False)).working_context
    assert yes not in (await _render(memory, query="你好")).working_context
    assert yes not in (await _render(memory, persona="two")).working_context
    check = first.prompt_context.self_memory.before_dispatch
    await check()
    assert not await _observe(memory, "这次周报不要写风险。", 2)
    await check()
    assert await _observe(memory, no, 3, preference="先写风险", polarity="prefer")
    with pytest.raises(RuntimeError, match="preferences changed"):
        await check()
    current = await _render(memory)
    assert no in current.working_context and yes not in current.working_context
    assert await _observe(memory, "撤回周报要求。", 4, operation="withdraw")
    with pytest.raises(RuntimeError, match="preferences changed"):
        await current.prompt_context.self_memory.before_dispatch()
    assert "User task defaults" not in (await _render(memory)).working_context


@pytest.mark.asyncio
async def test_literal_aspects_coexist_and_message_deletion_invalidates_prompt(memory):
    first, second = "以后周报样式用 RD4。", "以后周报语言用英文。"
    assert await _observe(memory, first, dimension="样式")
    assert await _observe(memory, second, 2, dimension="语言")
    both = await _render(memory)
    assert first in both.working_context and second in both.working_context
    await memory.l4.forget_source_events(["user-1"])
    with pytest.raises(RuntimeError, match="preferences changed"):
        await both.prompt_context.self_memory.before_dispatch()
    surviving = await _render(memory)
    assert first not in surviving.working_context and second in surviving.working_context

@pytest.mark.asyncio
async def test_withdrawal_binds_named_aspect_even_when_observer_omits_it_in_either_delivery_order(memory):
    style, language = "以后周报样式用 RD4。", "以后周报语言用英文。"
    assert await _observe(memory, style, dimension="样式")
    assert await _observe(memory, language, 2, dimension="语言")
    assert await _observe(memory, "撤回周报样式的要求。", 3, operation="withdraw")
    prompt = (await _render(memory)).working_context
    assert style not in prompt and language in prompt
    assert await _observe(memory, "撤回周报排版的要求。", 5, operation="withdraw")
    assert not await _observe(memory, "以后周报排版用表格。", 4, dimension="排版")
    assert language in (await _render(memory)).working_context

@pytest.mark.asyncio
async def test_an_instruction_that_requires_masking_is_never_activated(memory, monkeypatch):
    from magi.memory.model_egress import MemoryModelEgress

    assert await _observe(memory, "以后周报标注项目 P6。")
    before = await _render(memory)
    assert "P6" in before.working_context
    monkeypatch.setattr(MemoryModelEgress, "prepare_text", lambda _, text: text.replace("P6", "[masked]"))
    assert "User task defaults" not in (await _render(memory)).working_context
    with pytest.raises(RuntimeError, match="preferences changed"):
        await before.prompt_context.self_memory.before_dispatch()


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "retained"), [
    ("撤回周报的全部默认设置", False),
    ("请清除所有周报偏好。", False),
    ("撤回周报格式和顺序的两个默认设置", True),
])
async def test_withdrawal_is_bound_to_the_whole_statement_and_invalidates_a_prepared_prompt(memory, message, retained):
    assert await _observe(memory, "以后周报先写数据")
    assert await _observe(memory, "以后周报格式用表格", 2, dimension="格式")
    assert await _observe(memory, "以后周报顺序先写风险", 3, dimension="顺序")
    snapshot = await _render(memory)
    await snapshot.prompt_context.self_memory.before_dispatch()
    assert await _observe(memory, message, 4, operation="withdraw")
    with pytest.raises(RuntimeError, match="preferences changed"):
        await snapshot.prompt_context.self_memory.before_dispatch()
    current = (await _render(memory)).working_context
    assert ("以后周报先写数据" in current) is retained
    assert "以后周报格式用表格" not in current and "以后周报顺序先写风险" not in current


@pytest.mark.asyncio
async def test_observer_cannot_widen_an_ambiguous_or_negated_withdrawal(memory):
    assert await _observe(memory, "以后周报格式用表格", dimension="格式")
    assert not await _observe(memory, "撤回周报的全部默认设置", 2, operation="withdraw_scope")
    for i, text in enumerate([
        "撤回周报的默认设置", "不要撤回周报的全部默认设置", "撤回周报格式和顺序的两个默认设置",
        "他说撤回周报的全部默认设置", "撤回周报的全部默认设置，保留格式", "撤回周报的全部默认设置？",
    ], start=3):
        assert not await _observe(memory, text, i, operation="withdraw")
    assert "以后周报格式用表格" in (await _render(memory)).working_context
