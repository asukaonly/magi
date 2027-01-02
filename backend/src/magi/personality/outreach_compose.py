"""Compose a short, persona-voiced proactive line (outreach Personifier).

Mirrors persona_journal_service: resolve the active persona, render a
compose-specific system prompt, and call LLMProviderBridge.chat. Always
returns a string — falls back to a deterministic template on any failure
so the delivery pipeline never blocks on the LLM.
"""
from __future__ import annotations

from ..config.models import LLMScenario, ThinkingDepth
from ..core.logger import get_logger
from ..i18n import llm_language_label, t
from ..llm.provider import get_scenario_llm_pool
from ..llm.provider_bridge import LLMProviderBridge
from .communication import ConversationLanguage
from .prompt_text import render_freeform_persona
from .active_persona import get_current_personality_config, resolve_persona_config

logger = get_logger(__name__)

_OUTREACH_MAX_TOKENS = 200

_GROUNDING_GUARD = (
    "You are proactively reaching out to the user about a background task you "
    "ran for them. Speak in your own voice, first person, ONE or two short "
    "sentences. You may ONLY restate/announce the facts given below — do NOT "
    "invent results, numbers, or outcomes beyond them. If it fits your "
    "character, end by offering the obvious next step. Output ONLY the message."
)

_REMINDER_GROUNDING_GUARD = (
    "You are proactively reminding the user about a scheduled reminder they "
    "asked for. Speak in your own voice, first person, ONE short natural "
    "sentence. Restate ONLY the reminder topic given below — do NOT invent "
    "extra tasks, times, or details. Output ONLY the reminder message."
)

def render_batch_report(counts: dict[str, int]) -> str:
    """Render settled counts without turning incomplete work into a success claim."""
    return t(
        "personality.outreach.batch", language=ConversationLanguage.configured().locale,
        total=sum(counts.values()), done=counts.get("done", 0), failed=counts.get("failed", 0),
        review=counts.get("needs_review", 0), skipped=counts.get("skipped", 0),
    )


def render_outreach_line(*, kind: str, facts: str, title: str = "") -> str:
    """Keep the accepted answer intact and render only controlled status reasons."""
    locale = ConversationLanguage.configured().locale
    if kind == "personal_task_reminder":
        label = title.strip() or facts.strip() or t("personality.outreach.no_details", language=locale)
        return t("personality.outreach.reminder", language=locale, title=label)
    if kind in {"task_failed", "task_cancelled"}:
        key = "failed" if kind == "task_failed" else "cancelled"
        if facts in {"authorization_expired", "background_disabled", "timeout", "backend_restart"}:
            key = facts
        return t(f"personality.outreach.{key}", language=locale)
    facts = facts.strip() or t("personality.outreach.no_details", language=locale)
    if kind == "task_partial":
        return t("personality.outreach.partial", language=locale, facts=facts)
    return facts


async def compose_outreach_line(
    *,
    kind: str,
    title: str,
    facts: str,
    allow_model: bool,
    persona_name: str | None = None,
) -> str:
    fallback = render_outreach_line(kind=kind, facts=facts, title=title)
    if not allow_model or kind not in {"task_completed", "personal_task_reminder"}:
        return fallback
    if kind == "task_completed" and not facts.strip():
        return fallback
    if kind == "personal_task_reminder" and not (title.strip() or facts.strip()):
        return fallback
    language = ConversationLanguage.configured()
    try:
        # persona_name=None means "use the active persona". resolve_persona_config
        # requires a real slug (it returns None for None), so read the active
        # persona's cached config directly — otherwise every outreach line would
        # silently degrade to the un-personified fallback in production.
        if persona_name is None:
            config = get_current_personality_config()
        else:
            config = await resolve_persona_config(persona_name)
    except Exception:
        logger.warning("outreach compose: persona resolve failed", exc_info=True)
        return fallback
    if config is None:
        return fallback

    config = language.project(config)
    persona_desc = f"You are {getattr(config, 'name', None) or 'an assistant'}"
    description = getattr(config, "description", None)
    if description:
        persona_desc += f": {description}"
    identity = getattr(getattr(config, "identity_core", None), "identity_statement", "") or ""
    if getattr(getattr(config, "identity_core", None), "prompt_mode", None) == "freeform":
        persona_desc = render_freeform_persona(config.name, identity, chinese=language.locale == "zh")
        identity = ""
    output_language = f"Write in {llm_language_label(language.locale)}. Keep source names and identifiers intact."
    guard = _REMINDER_GROUNDING_GUARD if kind == "personal_task_reminder" else _GROUNDING_GUARD
    system_prompt = "\n".join(p for p in [persona_desc, identity, guard, output_language] if p)

    if kind == "personal_task_reminder":
        reminder_topic = title.strip() or facts.strip()
        user_prompt = f"A personal reminder is due now.\nReminder: {reminder_topic}"
    else:
        user_prompt = (
            "The task finished successfully.\n"
            f"Task: {title or '(untitled)'}\n"
            f"Facts: {(facts or '').strip() or '(no details)'}"
        )

    try:
        pool = get_scenario_llm_pool()
        try:
            adapter = pool.get(LLMScenario.AUXILIARY)
        except (ValueError, KeyError):
            adapter = pool.get(LLMScenario.CORE)
        bridge = LLMProviderBridge(adapter)
        raw = await bridge.chat(
            system_prompt=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
            max_tokens=_OUTREACH_MAX_TOKENS,
            temperature=0.7,
            thinking_depth=ThinkingDepth.NONE,
            event_context={"request_kind": "outreach:compose", "agent_id": "outreach:compose"},
        )
    except Exception:
        logger.warning("outreach compose: LLM call failed; using fallback", exc_info=True)
        return fallback

    text = (raw or "").strip()
    return text or fallback
