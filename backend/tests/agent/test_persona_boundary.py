from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from magi.core.chat_read_models import ChatDisplayMessage
from magi.chat.task_agent.persona_boundary import (
    PersonaBoundarySummarizer,
    PersonaBoundarySummaryInput,
    PersonaBoundarySummaryMessage,
)
from magi.config.models import LLMScenario
from magi.llm.window_budget import estimate_context_tokens
from magi.llm.model_context import ModelContextProfile, ResolvedModel


@pytest.mark.asyncio
async def test_persona_summary_failure_retains_only_current_history() -> None:
    history = [
        SimpleNamespace(
            message_id="message-1",
            role="user",
            content="Keep the original user request in full.",
            persona_id=None,
            message_kind="user_text",
        ),
        SimpleNamespace(
            message_id="message-2",
            role="assistant",
            content="Previous persona response.",
            persona_id="persona-a",
            message_kind="assistant_final",
        ),
        SimpleNamespace(
            message_id="message-3",
            role="user",
            content="Continue with the new persona.",
            persona_id=None,
            message_kind="user_text",
        ),
        SimpleNamespace(
            message_id="message-4",
            role="assistant",
            content="Current persona response.",
            persona_id="persona-b",
            message_kind="assistant_final",
        ),
    ]
    summarizer = PersonaBoundarySummarizer(
        chat_store=None,
        scenario_llm_pool=None,
        llm_adapter=None,
        persona_boundary_summary_generator=lambda summary_input: "",
    )

    retained, summary = await summarizer.summarize(
        session_id="session-1",
        history=history,
        active_persona_id="persona-b",
    )

    assert retained == history[2:]
    assert summary and "Previous persona response." not in summary


@pytest.mark.asyncio
async def test_persona_summary_exception_retains_only_current_history() -> None:
    history = [
        SimpleNamespace(message_id="initial", role="user", content="Bring the test data.",
                        persona_id="persona-a", message_kind="user_text"),
        SimpleNamespace(
            message_id="message-1",
            role="assistant",
            content="Previous persona response.",
            persona_id="persona-a",
            message_kind="assistant_final",
        ),
        SimpleNamespace(
            message_id="message-2",
            role="assistant",
            content="Current persona response.",
            persona_id="persona-b",
            message_kind="assistant_final",
        ),
    ]

    def raise_summary_error(summary_input: PersonaBoundarySummaryInput) -> str:
        assert [item.role for item in summary_input.messages] == ["user"]
        raise RuntimeError("summary storage unavailable")

    summarizer = PersonaBoundarySummarizer(
        chat_store=None,
        scenario_llm_pool=None,
        llm_adapter=None,
        persona_boundary_summary_generator=raise_summary_error,
    )

    retained, summary = await summarizer.summarize(
        session_id="session-1",
        history=history,
        active_persona_id="persona-b",
    )

    assert retained == history[2:]
    assert summary and "Previous persona response." not in summary


def test_persona_summary_includes_attachment_only_message_content() -> None:
    history = [
        ChatDisplayMessage(
            role="user",
            content="",
            timestamp=100,
            kind="user",
            attachments=[
                {
                    "attachment_id": "attachment-only",
                    "original_name": "diagram.png",
                    "kind": "image",
                }
            ],
            message_id="message-1",
            message_kind="user_text",
            persona_id="persona-a",
        )
    ]

    messages = PersonaBoundarySummarizer._build_messages(history)

    assert len(messages) == 1
    assert "attachment-only" in messages[0].content
    assert "diagram.png" in messages[0].content


@pytest.mark.asyncio
async def test_persona_summary_output_budget_tracks_active_model_capacity() -> None:
    summary_adapter = SimpleNamespace()
    core_adapter = SimpleNamespace()

    def resolve(scenario: LLMScenario) -> ResolvedModel:
        if scenario == LLMScenario.CONTEXT_COMPACT:
            return ResolvedModel(
                adapter=summary_adapter,
                context=ModelContextProfile(
                    provider_id="summary-provider",
                    model_id="large-summary-model",
                    context_window=1_000_000,
                    max_output_tokens=64_000,
                ),
            )
        return ResolvedModel(
            adapter=core_adapter,
            context=ModelContextProfile(
                provider_id="core-provider",
                model_id="small-core-model",
                context_window=32_000,
                max_output_tokens=8_000,
            ),
        )

    pool = SimpleNamespace(
        resolve=resolve,
        get=lambda scenario: resolve(scenario).adapter,
    )
    bridge = AsyncMock()
    bridge.chat = AsyncMock(return_value="neutral summary")
    summarizer = PersonaBoundarySummarizer(
        chat_store=None,
        scenario_llm_pool=pool,
        llm_adapter=None,
        persona_boundary_summary_generator=None,
    )
    summary_input = PersonaBoundarySummaryInput(
        session_id="session-1",
        active_persona_id="persona-b",
        messages=[
            PersonaBoundarySummaryMessage(
                message_id="message-1",
                role="user",
                content="Prior task context",
                persona_id="persona-a",
                message_kind="assistant_final",
            )
        ],
    )

    with patch(
        "magi.chat.task_agent.persona_boundary.LLMProviderBridge",
        return_value=bridge,
    ):
        summary = await summarizer._generate(summary_input)

    assert summary == "neutral summary"
    assert bridge.chat.await_args.kwargs["max_tokens"] == 1024
    assert "within 1024 tokens" in bridge.chat.await_args.kwargs["system_prompt"]


@pytest.mark.asyncio
async def test_persona_summary_chunks_chinese_input_for_writer_capacity() -> None:
    adapter = SimpleNamespace()
    pool = SimpleNamespace(
        resolve=lambda scenario: ResolvedModel(
            adapter=adapter,
            context=ModelContextProfile(
                provider_id="provider",
                model_id="small-summary-model",
                context_window=4_000,
                max_output_tokens=1_000,
            ),
        )
    )
    bridge = AsyncMock()
    bridge.chat = AsyncMock(return_value="neutral summary")
    summarizer = PersonaBoundarySummarizer(
        chat_store=None,
        scenario_llm_pool=pool,
        llm_adapter=None,
        persona_boundary_summary_generator=None,
    )
    summary_input = PersonaBoundarySummaryInput(
        session_id="session-1",
        active_persona_id="persona-b",
        messages=[
            PersonaBoundarySummaryMessage(
                message_id=f"message-{index}",
                role="user",
                content="这是需要保留的上下文。" * 400,
                persona_id="persona-a",
                message_kind="user_text",
            )
            for index in range(8)
        ],
    )

    with patch(
        "magi.chat.task_agent.persona_boundary.LLMProviderBridge",
        return_value=bridge,
    ):
        summary = await summarizer._generate(summary_input)

    assert summary == "neutral summary"
    assert bridge.chat.await_count > 1
    assert all(
        estimate_context_tokens(
            {
                "system_prompt": call.kwargs["system_prompt"],
                "messages": call.kwargs["messages"],
            }
        )
        <= 2_700
        for call in bridge.chat.await_args_list
    )


@pytest.mark.asyncio
async def test_handoff_requires_exact_original_user_evidence_before_cache_reuse() -> None:
    def user(message_id, value):
        return SimpleNamespace(message_id=message_id, role="user", source="user", content=value,
                               persona_id="a", message_kind="user_message")

    history = [
        user("a", "Plan a trip"), user("b", "By train"), user("c", "On Sunday"),
        SimpleNamespace(role="user", source="runtime", content="private working state",
                        persona_id="a", message_kind="working_context"),
        SimpleNamespace(role="user", source="runtime", content="old mixed summary",
                        persona_id="a", message_kind="compaction_summary"),
        SimpleNamespace(message_id="r", role="assistant", persona_id=None, content="old voice"),
        SimpleNamespace(message_id="t", role="tool", persona_id="b", content="detached data"),
        user("tail", "Continue"),
    ]
    history[-1].persona_id = "b"
    cache = []
    generated = []

    def summarize(source):
        generated.append([entry.content for entry in source.messages])
        return " ".join(generated[-1])

    store = SimpleNamespace(
        get_active_context_summary=AsyncMock(side_effect=lambda **_: cache[-1] if cache else None),
        activate_context_summary=AsyncMock(side_effect=cache.append),
    )
    summarizer = PersonaBoundarySummarizer(
        chat_store=store, scenario_llm_pool=None, llm_adapter=None,
        persona_boundary_summary_generator=summarize,
    )

    async def read():
        retained, summary = await summarizer.summarize(session_id="s", history=history, active_persona_id="b")
        assert retained == [history[-1]]
        return summary

    assert await read() == "Plan a trip By train On Sunday"
    assert await read() == "Plan a trip By train On Sunday"
    assert generated == [["Plan a trip", "By train", "On Sunday"]]
    history.pop(1)
    assert await read() == "Plan a trip On Sunday"
    assert len(generated) == len(cache) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("old, active", [(None, "b"), ("a", None), ("a", "b")])
async def test_unsigned_or_different_persona_cannot_supply_an_earlier_reply(old, active) -> None:
    generator = AsyncMock(side_effect=AssertionError("No user evidence for a summary"))
    summarizer = PersonaBoundarySummarizer(
        chat_store=None, scenario_llm_pool=None, llm_adapter=None,
        persona_boundary_summary_generator=generator,
    )
    source = SimpleNamespace(message_id="a", role="assistant", content="old voice", persona_id=old)
    retained, summary = await summarizer.summarize(session_id="s", history=[source], active_persona_id=active)
    assert not retained and summary and "old voice" not in summary
    generator.assert_not_awaited()
