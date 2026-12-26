"""Build persona-preview prompts through the normal chat prompt pipeline."""

from __future__ import annotations

from typing import Any, Literal, TYPE_CHECKING

from magi.context.assembler import PromptContextAssembler
from magi.context.contracts import PromptPackage
from magi.context.renderer import PromptContextRenderer, is_cjk_persona_plan
from magi.context.scenarios import Scenario
from magi.context.service import ContextAssemblyService
from magi.personality.communication import ConversationLanguage
from magi.personality.loader import PersonalityConfig
from magi.personality.turn_planner import PersonaTurnPlanner

if TYPE_CHECKING:
    from .relationship import TrialRelationship


async def build_preview_prompt_package(
    *,
    persona_config: PersonalityConfig,
    user_message: str,
    conversation_language: ConversationLanguage | None = None,
    task_category: Literal["chat", "analysis", "task"] = "chat",
    simulated_stage: Literal["familiar", "close"] | None = None,
    relationship: TrialRelationship | None = None,
) -> PromptPackage:
    """Return the same persona-aware prompt package used by a first chat turn.

    Only the explicit current-relationship mode can supply read ports. No
    preview can open a session, request tools or run turn postprocessing.
    """
    persona_id = relationship.persona_id if relationship else "onboarding-preview"

    def resolve_persona(_persona_id: str) -> dict[str, Any]:
        return {
            "persona_id": persona_id,
            "slug": persona_config.name,
            "config": persona_config,
        }

    assembler = relationship.assembler() if relationship else PromptContextAssembler()
    if simulated_stage:
        assembler.persona_turn_planner = PersonaTurnPlanner(preview_stage=simulated_stage)
    service = ContextAssemblyService(
        agent_id="chat-preview",
        agent_type="chat",
        prompt_context_assembler=assembler,
        prompt_context_renderer=PromptContextRenderer(),
        retrieval_memory_provider=relationship.retrieve if relationship else None,
        memory=relationship,
        session_workspace_provider=None,
        persona_lookup=resolve_persona,
    )
    package = await service.build_prompt_package(
        user_id=relationship.user_id if relationship else "default_user",
        user_message=user_message,
        task_category=task_category,
        tools=[],
        scenario=Scenario.CHAT,
        include_tool_catalog=False,
        conversation_language=conversation_language,
        persona_id=persona_id,
    )
    availability = (
        "当前仅能对话，无法实际设置提醒、发消息或访问本地文件。不要承诺稍后执行。"
        if is_cjk_persona_plan(package.prompt_context.self_memory.persona_turn_plan)
        else "Chat only. You cannot set reminders, send messages or access local files. Do not promise to act later."
    )
    package.working_context = f"{package.working_context}\n\n{availability}".strip()
    return package


__all__ = ["build_preview_prompt_package"]
