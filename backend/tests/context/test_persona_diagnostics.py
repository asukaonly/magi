from dataclasses import replace

import pytest

from magi.chat_preview.prompt import build_preview_prompt_package
from magi.context.persona_diagnostics import inspect_persona_prompt
from magi.personality.communication import ConversationLanguage
from magi.personality.loader import PersonalityConfig, Register, SituationalShift


def _persona() -> PersonalityConfig:
    return PersonalityConfig(
        name="林某",
        registers={
            "chat": Register(
                behavior="随意聊",
                examples=[
                    "[User: 放风筝]\n林某：我想看。",
                    "[User: 放风筝]\n\n[User: 第二轮]\n这可不能进来",
                    "只有回答",
                    "[User: 看展]\n林某：哪儿？",
                ],
            )
        },
        situational_shifts=[
            SituationalShift("放风筝", "留意风向"),
            SituationalShift("别开玩笑", "收起玩笑", serious_clamp=True),
        ],
    )


@pytest.mark.asyncio
async def test_inspection_checks_actual_prompt_and_does_not_retain_personal_text() -> None:
    config = _persona()
    package = await build_preview_prompt_package(
        persona_config=config, user_message="放风筝", conversation_language=ConversationLanguage("zh", "zh")
    )
    report = inspect_persona_prompt(package, config)
    assert report and report.identity_rendered and report.steer_rendered
    assert report.available_examples == 4 and report.usable_examples == 2
    assert report.selected_examples == report.rendered_examples == 1
    assert report.available_shifts == report.selected_shifts == report.rendered_shifts == 1
    assert "第二轮" not in package.working_context
    assert "放风筝" not in repr(report) and "林某" not in repr(report)
    lost = inspect_persona_prompt(replace(package, working_context="", system_prompt=""), config)
    assert lost and not lost.identity_rendered and not lost.steer_rendered
    assert lost.selected_examples == lost.selected_shifts == 1
    assert lost.rendered_examples == lost.rendered_shifts == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "serious"), [("先别开玩笑", True), ("今天下雪", False)])
async def test_unrelated_examples_stay_out_and_clamps_are_independent(message: str, serious: bool) -> None:
    config = _persona()
    package = await build_preview_prompt_package(persona_config=config, user_message=message)
    report = inspect_persona_prompt(package, config)
    assert report and report.hard_clamp is serious
    assert report.selected_examples == report.selected_shifts == 0
    assert report.selected_clamps == report.rendered_clamps
    assert bool(report.selected_clamps) is serious
