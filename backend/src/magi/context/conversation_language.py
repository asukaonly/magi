"""Render language decisions below the shared prompt cache boundary."""

from __future__ import annotations

from ..personality.turn_planner import PersonaTurnPlan


def render_conversation_language(plan: PersonaTurnPlan, *, cjk: bool) -> str:
    """Keep conversational language distinct from a requested deliverable."""
    language = plan.conversation_language
    if language is None:
        return ""
    aliases = ""
    if plan.localized_names:
        zh, en = plan.localized_names
        aliases = f"你的中文名是{zh}，英文名是 {en}。" if cjk else f"Your names are {zh} in Chinese and {en} in English. "
    if cjk:
        label = "中文" if language.locale == "zh" else "英文"
        default = (
            f"跟随用户本人说话的语言。短应答、引文和代码沿用对话语言，无上下文时用{label}。"
            if language.preference == "auto" else f"平时用{label}交流。"
        )
        return (
            f"{aliases}{default}本轮明确要求优先，其次遵守仍适用的语言约定。"
            "译文、邮件等成品按指定语言交付，不因此切换解释和后续聊天的语言。"
        )
    label = "Simplified Chinese" if language.locale == "zh" else "English"
    default = (
        f"Follow the user's own speech. For brief acknowledgments, quotes or code, keep the conversation language "
        f"(fallback: {label})."
        if language.preference == "auto" else f"Default conversation language: {label}."
    )
    return (
        f"{aliases}{default} Prioritize an explicit request this turn, then applicable language agreements. "
        "Use the requested language for deliverables such as translations or emails without switching explanations or later chat."
    )
