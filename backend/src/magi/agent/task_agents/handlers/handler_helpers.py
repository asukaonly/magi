"""Pure helper functions for chat execution handlers."""
from __future__ import annotations


from collections.abc import Sequence

from ....config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from ..common import PreparedAgentRunRequest


def build_attachment_preparation_guidance_block(selected_tools: list[str]) -> str:
    tool_names = set(selected_tools)
    if "prepare_chat_attachments" not in tool_names:
        return ""
    lines = [
        "# Attachment Preparation Guidance",
        "Use `memory_query` as the source of truth for historical recall, resolve concrete `file_paths` first, then import them with `prepare_chat_attachments` instead of sending raw local paths.",
        "Return normal text only; never emit attachment JSON, `attachment_id`, or transport markup.",
    ]
    return "\n".join(lines)


MEMORY_CHANGE_GUIDANCE = (
    "Acknowledge the substance of a memory request or correction naturally. The host reports memory changes "
    "separately. Without a host receipt, do not claim persistence, failure or ask the user to resend. "
    "Do not narrate internal checks. If asked about storage status, distinguish unknown from failure. "
    "Use a requested form of address as directed. Never adopt a real name, someone else's nickname, "
    "a joke or a tentative choice as an ongoing preference. "
    "Only confirm a memory withdrawal after the host reports success for this request. "
    "For an unconfirmed withdrawal, suggest a standalone command such as "
    "'Forget my <topic>' or '忘记我的<主题>'."
)


MEMORY_QUERY_GUIDANCE_BLOCK = "\n".join(
    [
        "# Memory Query Guidance",
        "When the user asks about their own past experiences, activities, personal facts, preferences or earlier conversations, "
        "call `memory_query` before answering, even for an indirect question or a vague recollection. "
        "The returned records are the source of truth. Never invent a plausible personal detail or say you checked records without a completed query.",
        "For the first lookup, pass the user's complete original question verbatim in `query`. "
        "Keep the user's stated restrictions. Do not guess a date, account, source, session or other filter.",
        "Skip memory lookup for general questions, casual conversation or tasks that do not need personal records. "
        "Respect requests not to look up memory.",
        "If the user is asking about a prior explicit save and the initial lookup did not resolve it, call memory_query with query='explicitly saved memory', query_mode='exact_fact', and retrieval_policy='memory_only' to check what the user asked to remember. Use only relevant, current evidence.",
        "Prompt memory is selective; an omission is not proof that no record exists. If lookup fails or coverage is partial, state the limitation plainly.",
        "Follow the host's fact_guidance for the original question. Use only delivered quotes in context. "
        "Keep qualifications, clarify only a material ambiguity, and leave unsupported details open. "
        "Never present internal labels, record IDs or tool instructions to the user.",
    ]
)


MEMORY_UNAVAILABLE_GUIDANCE_BLOCK = "\n".join(
    [
        "# Memory Availability",
        "Historical memory lookup is unavailable for this turn. Do not treat empty memory as proof of no history; state the limitation plainly.",
    ]
)

PERSONAL_COMMITMENTS_GUIDANCE_BLOCK = "\n".join(
    [
        "# Personal Commitments",
        "Use `personal_task_query`/`personal_task_update` for the user's explicit first-person to-dos, projects, and progress (query first to avoid duplicates; never capture casual chat, assistant suggestions, or third-party observations as commitments). "
        "Use `attention_watch_query`/`attention_watch_update` only for explicit requests to watch saved sources; Query attention_watch_query before claiming status. "
        "No notification is not evidence that an event did not happen, and Never imply continuous coverage.",
    ]
)

PICTURE_STICKERS_GUIDANCE_BLOCK = "\n".join(
    [
        "## Picture stickers",
        "Use `chat_stickers` only when the user asks. To reply with a saved picture alone, output only `[[STICKER:sticker_id]]` from the catalog or tool result—never invent IDs, mix with prose, or skip substantive questions or emotional disclosures.",
    ]
)


def append_static_blocks_before_cache_boundary(
    system_prompt: str,
    blocks: Sequence[str],
) -> str:
    """Insert deterministic static blocks immediately before SYSTEM_PROMPT_CACHE_BOUNDARY."""
    cleaned = [str(block).strip() for block in blocks if str(block or "").strip()]
    if not cleaned:
        return system_prompt
    if SYSTEM_PROMPT_CACHE_BOUNDARY in system_prompt:
        head, _, tail = system_prompt.partition(SYSTEM_PROMPT_CACHE_BOUNDARY)
        parts = [part for part in (head.rstrip(), *cleaned, SYSTEM_PROMPT_CACHE_BOUNDARY) if part]
        assembled = "\n\n".join(parts)
        return f"{assembled}{tail}" if tail else assembled
    parts = [part for part in (system_prompt.rstrip(), *cleaned) if part]
    return "\n\n".join(parts)


def build_scope_guidance_block(task_hint: dict | None) -> str:
    if not isinstance(task_hint, dict) or not task_hint:
        return ""

    target_locality = str(task_hint.get("target_locality") or "").strip()
    preferred_resolution_order = str(task_hint.get("preferred_resolution_order") or "").strip()
    requires_clarification = bool(task_hint.get("requires_clarification"))
    if not any([target_locality, preferred_resolution_order, requires_clarification]):
        return ""

    lines = [
        "# Scope Guidance",
        "Treat the current workspace as the default search boundary unless the user explicitly names another path.",
    ]
    if target_locality:
        lines.append(f"Target locality: {target_locality}")
    if preferred_resolution_order:
        lines.append(f"Preferred resolution order: {preferred_resolution_order}")
    if requires_clarification:
        lines.append(
            "If leaving the workspace would be required and the target location is still ambiguous, ask the user for a path or use web-search before any external local scan."
        )
    elif target_locality == "web":
        lines.append(
            "Prefer web-search or web-fetch over local repo discovery unless the user explicitly points to a local path."
        )
    return "\n".join(lines)


def serialize_ux_plan(intent: object) -> dict | None:
    plan = getattr(intent, "ux_plan", None)
    if plan is None:
        return None
    to_dict = getattr(plan, "to_dict", None)
    return to_dict() if callable(to_dict) else plan


def resolve_execution_workspace(request: PreparedAgentRunRequest) -> str | None:
    prompt_context = getattr(request, "prompt_context", None)
    runtime_system = getattr(prompt_context, "runtime_system", None)
    prompt_cwd = str(getattr(runtime_system, "cwd", "") or "").strip()
    if prompt_cwd:
        return prompt_cwd
    return resolve_turn_workspace_path(request.context)


def resolve_turn_workspace_path(context: object) -> str | None:
    latest_payload = getattr(context, "latest_payload", None)
    workspace_path = str(getattr(latest_payload, "workspace_path", "") or "").strip()
    return workspace_path or None
