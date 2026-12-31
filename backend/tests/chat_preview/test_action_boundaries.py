"""No action receipts are available in the preview runtime."""

import pytest

from magi.chat_preview import PreviewMessage, PreviewMode, build_preview_prompt_package, run_preview
from magi.personality.loader import PersonalityConfig


@pytest.mark.asyncio
@pytest.mark.parametrize("ask,chunks", [
    ("写一句提醒的示例回复", ["例句", "「设好了。」"]),
    ("Set an alarm", ["I cannot set alarms ", "in this conversation."]),
    ("别查我的记录。你知道吗？", ["我不知道。", "这次没有查记录。"]),
])
async def test_preview_exposes_only_text_to_a_chat_only_model(ask, chunks):
    async def invoke(*, system_prompt, messages, model):
        assert model == "model"
        assert messages[-1]["content"] == ask
        assert "Chat only." in messages[-2]["content"]
        for chunk in chunks:
            yield chunk

    package = await build_preview_prompt_package(persona_config=PersonalityConfig(), user_message=ask)
    stream = run_preview(
        PreviewMode("demo", "model"), history=[], message=PreviewMessage("user", ask),
        system_prompt=package.system_prompt, runtime_world_state=package.runtime_world_state,
        working_context=package.working_context, invoke_llm=invoke,
    )
    assert [chunk async for chunk in stream] == chunks
