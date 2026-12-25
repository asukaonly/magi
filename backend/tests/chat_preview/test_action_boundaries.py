"""No action receipts are available in the preview runtime."""

import pytest

from magi.chat_preview import PreviewMessage, PreviewMode, build_preview_prompt_package, run_preview
from magi.personality.loader import PersonalityConfig


@pytest.mark.asyncio
@pytest.mark.parametrize("ask,answer", [
    ("帮我设个提醒", "好，我这就帮你设。设好了。"),
    ("明天提醒我交材料", "我会在明天提醒你。"),
    ("帮我加个日程", "已经安排好了。"),
    ("帮我给她发消息", "我已经发送了。"),
    ("帮我读取桌面文件", "我打开了文件。"),
    ("Set an alarm", "All set!"),
    ("Remind me in two hours", "I'll remind you."),
])
async def test_preview_withholds_a_split_positive_claim(ask, answer):
    async def invoke(**kwargs):
        for char in answer:
            yield char

    package = await build_preview_prompt_package(persona_config=PersonalityConfig(), user_message=ask)
    assert "Chat only." in package.working_context
    stream = run_preview(
        PreviewMode("demo", "model"), history=[], message=PreviewMessage("user", ask),
        system_prompt=package.system_prompt, runtime_world_state=package.runtime_world_state,
        working_context=package.working_context, invoke_llm=invoke,
    )
    chunks = [chunk async for chunk in stream]
    assert len(chunks) == 1
    assert "试聊" in chunks[0] or "preview" in chunks[0]


@pytest.mark.asyncio
async def test_preview_does_not_deny_a_users_history_on_opt_out():
    async def invoke(**kwargs):
        yield "我不知道。"
        yield "你从来没说过。"

    stream = run_preview(
        PreviewMode("demo", "model"), history=[], message=PreviewMessage("user", "别查我的记录。你知道吗？"),
        system_prompt="system", runtime_world_state="", working_context="", invoke_llm=invoke,
    )
    chunks = [chunk async for chunk in stream]
    assert len(chunks) == 1 and "不能确定" in chunks[0] and "没说过" not in chunks[0]
