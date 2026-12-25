"""Inline reply-segmentation prompt injection for conversation rhythm."""

from __future__ import annotations

import magi.context.renderer as renderer_module
from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.context.assembler import PromptContextAssembler, PromptContextRenderer
from magi.context.schema import (
    IdentityConstraintContext,
    ProfileMemoryContext,
    PromptAssemblyContext,
    RuntimeSystemContext,
    SelfMemoryContext,
    ToolCatalogContext,
)
from magi.personality.turn_planner import PersonaTurnPlan


def _context(
    *,
    register: str = "chat",
    chattiness: float = 0.8,
    persona_intensity: int = 1,
    persona_name: str = "Seven",
) -> PromptAssemblyContext:
    return PromptAssemblyContext(
        identity_constraints=IdentityConstraintContext(
            system_definition="You are a test entity.",
            core_truths_and_boundaries="Be useful.",
        ),
        self_memory=SelfMemoryContext(
            persona_turn_plan=PersonaTurnPlan(
                persona_name=persona_name,
                identity_core={"identity_statement": "Pinned."},
                idiolect={"sentence_style": "terse", "chattiness": chattiness},
                register=register,
                persona_intensity=persona_intensity,
            ),
        ),
        profile_memory=ProfileMemoryContext(user_id="u1"),
        runtime_system=RuntimeSystemContext(
            current_date="2026-01-01",
            timezone="UTC",
            os_name="Darwin",
            os_version="24.0",
            cwd="/tmp",
            agent_id="test",
            agent_type="chat",
        ),
        tool_catalog=ToolCatalogContext(selected_tools=["alpha_tool"]),
    )


def _set_rhythm(monkeypatch, *, on: bool = True) -> None:
    def fake_get_user_preference(key, default=None):  # type: ignore[no-untyped-def]
        if key == "conversation_rhythm_enabled":
            return on
        return default

    monkeypatch.setattr(renderer_module, "get_user_preference", fake_get_user_preference)


def test_segmentation_protocol_is_above_cache_boundary_and_stable(monkeypatch) -> None:
    _set_rhythm(monkeypatch)
    renderer = PromptContextRenderer()
    chat_prompt = renderer.render_prompt_layers(
        _context(register="chat", chattiness=0.9)
    ).system_prompt
    task_prompt = renderer.render_prompt_layers(
        _context(register="task", chattiness=0.1, persona_name="Other")
    ).system_prompt

    assert "## Chat Response Choices" in chat_prompt
    assert "‖" in chat_prompt
    assert chat_prompt.index("## Chat Response Choices") < chat_prompt.index(SYSTEM_PROMPT_CACHE_BOUNDARY)

    def protocol_section(prompt: str) -> str:
        start = prompt.index("## Chat Response Choices")
        end = prompt.index(SYSTEM_PROMPT_CACHE_BOUNDARY)
        return prompt[start:end]

    assert protocol_section(chat_prompt) == protocol_section(task_prompt)


def test_written_reply_mode_does_not_teach_silent_controls_or_change_the_next_turn(monkeypatch) -> None:
    renderer = PromptContextRenderer()
    for name, cue in (("Seven", "Written Reply"), ("七号", "文字回应")):
        for enabled in (True, False):
            _set_rhythm(monkeypatch, on=enabled)
            context = _context(persona_name=name)
            normal = renderer.render_prompt_layers(context).system_prompt
            guided = renderer.render_prompt_layers(context, require_text_reply=True).system_prompt
            assert cue in guided and "[[SILENT]]" not in guided and "[[REACT:" not in guided
            assert guided.count(SYSTEM_PROMPT_CACHE_BOUNDARY) == 1
            assert "[[SILENT]]" in normal
            assert renderer.render_prompt_layers(context).system_prompt == normal


def test_reply_pacing_is_in_working_context_and_persona_aware(monkeypatch) -> None:
    _set_rhythm(monkeypatch)
    renderer = PromptContextRenderer()
    chatty_layers = renderer.render_prompt_layers(
        _context(register="chat", chattiness=0.85)
    )
    chatty_prompt = chatty_layers.working_context
    assert "2-3 short bubbles" in chatty_prompt
    assert "2-3 short bubbles" not in chatty_layers.system_prompt

    serious_prompt = renderer.render_prompt_layers(
        _context(register="crisis", chattiness=0.9, persona_intensity=0)
    ).working_context
    assert "one message (no `‖` split)" in serious_prompt

    reserved_prompt = renderer.render_prompt_layers(
        _context(register="chat", chattiness=0.3)
    ).working_context
    assert "only for clearly separate beats" in reserved_prompt


def test_segmentation_blocks_absent_when_rhythm_disabled(monkeypatch) -> None:
    _set_rhythm(monkeypatch, on=False)
    layers = PromptContextRenderer().render_prompt_layers(
        _context(register="chat", chattiness=0.9)
    )

    assert "‖" not in layers.system_prompt
    assert "‖" not in layers.working_context
    assert "2-3 short bubbles" not in layers.working_context


def test_scope_of_reply_is_shared_across_bubble_settings_and_registers(monkeypatch) -> None:
    assembler = PromptContextAssembler()
    renderer = PromptContextRenderer()
    for name, cue in (
        ("Seven", "A few words, a fragment or even an emoji can be a whole chat message"),
        ("七号", "闲聊时几个词、半句话、一个表情也可以是一条完整的消息"),
    ):
        for enabled, register in ((True, "chat"), (False, "chat"), (True, "task"), (False, "task")):
            _set_rhythm(monkeypatch, on=enabled)
            context = _context(persona_name=name, register=register)
            context.identity_constraints = assembler._build_identity_constraints(
                persona_turn_plan=context.self_memory.persona_turn_plan
            )
            layers = renderer.render_prompt_layers(context)
            prefix = layers.system_prompt.split(SYSTEM_PROMPT_CACHE_BOUNDARY)[0]
            assert prefix.count(cue) == 1
            assert prefix.count("[[SILENT]]") == 1
            assert prefix.count("[[REACT:") == 1
            assert ("‖" in prefix) == enabled
            assert cue not in layers.working_context
