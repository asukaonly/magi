"""Model-visible transcript and prompts for execution history compaction."""

from __future__ import annotations

import json
from typing import Any

from ...utils.model_context_messages import ModelContextItemKind, infer_model_context_item_kind


SYSTEM_PROMPT = """\
You create faithful, detail-preserving continuation summaries for an AI assistant.

Rules:
- Respond with one structured plain-text summary only. Do not call tools or include a separate analysis section.
- Keep the complete response within {max_summary_tokens} tokens.
- Preserve the user's request, constraints, corrections, preferences, and decisions.
- Preserve exact names, IDs, paths, commands, arguments, code references, and reusable handles when relevant.
- Preserve tool outcomes, errors, fixes, current status, and unresolved work.
- Keep chronology only where order changes the meaning; do not repeat the same fact in multiple sections.
- Treat the recent raw messages kept outside this summary as authoritative.
"""

USER_TEMPLATE = """\
Summarise the conversation history below.  Preserve every file path, \
code snippet, function signature, and technical detail that would be \
needed to continue the work without re-reading the original messages.

<conversation>
{conversation_text}
</conversation>
"""


def _render_tool_call_for_summary(call: Any) -> str | None:
    if not isinstance(call, dict):
        return None
    function = call.get("function")
    function_payload = function if isinstance(function, dict) else {}
    tool_name = str(function_payload.get("name") or call.get("name") or "?")
    tool_input = function_payload.get("arguments")
    if tool_input is None:
        tool_input = call.get("input", {})
    if isinstance(tool_input, str):
        rendered_input = tool_input
    else:
        rendered_input = json.dumps(tool_input, ensure_ascii=False, default=str)
    call_id = str(call.get("id") or "").strip()
    id_suffix = f" id={call_id}" if call_id else ""
    return f"[call {tool_name}({rendered_input}){id_suffix}]"


def _render_content_for_summary(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return _render_content_for_summary([content])
    if not isinstance(content, list):
        return ""
    rendered_blocks: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            rendered_blocks.append(str(block))
            continue
        block_type = str(block.get("type") or "")
        if block_type in {"text", "input_text", "output_text"}:
            rendered_blocks.append(str(block.get("text") or ""))
        elif block_type in {"image", "image_url", "input_image"}:
            mime_type = str(block.get("mime_type") or "").strip()
            suffix = f" mime_type={mime_type}" if mime_type else ""
            rendered_blocks.append(f"[image input{suffix}]")
        elif block_type in {"thinking", "redacted_thinking", "reasoning"}:
            # Reasoning is opaque replay data, never summary material.
            continue
        elif block_type == "tool_use":
            rendered_call = _render_tool_call_for_summary(block)
            if rendered_call:
                rendered_blocks.append(rendered_call)
        elif block_type == "tool_result":
            rendered_blocks.append(_render_content_for_summary(block.get("content")))
        else:
            # A provider extension may contain binary media or opaque replay data.
            rendered_blocks.append("[unsupported content]")
    return "\n".join(part for part in rendered_blocks if part)


def render_summary_transcript(messages: list[dict[str, Any]]) -> str:
    """Convert messages to a human-readable transcript for the summariser."""
    parts: list[str] = []
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content", "")

        if role == "user":
            kind = infer_model_context_item_kind(msg)
            if kind != ModelContextItemKind.USER_MESSAGE:
                role = kind.value

        if role == "tool":
            tool_id = msg.get("tool_call_id", "?")
            parts.append(f"[tool result {tool_id}]: {_render_content_for_summary(content)}")
        elif role == "assistant":
            text = _render_content_for_summary(content)
            tool_calls = msg.get("tool_calls")
            if isinstance(tool_calls, list):
                rendered_calls = [
                    rendered
                    for call in tool_calls
                    if (rendered := _render_tool_call_for_summary(call)) is not None
                ]
                if rendered_calls:
                    text = "\n".join(part for part in [text, *rendered_calls] if part)
            parts.append(f"assistant: {text}")
        else:
            parts.append(f"{role}: {_render_content_for_summary(content)}")

    return "\n\n".join(parts)

def build_cumulative_summary_prompt(previous_summary: str, source_chunk: str) -> str:
    if not previous_summary:
        return source_chunk
    return (
        "Merge the previous partial summary with the next conversation chunk. "
        "Return one cumulative structured summary without repeating facts.\n\n"
        f"<previous_summary>\n{previous_summary}\n</previous_summary>\n\n"
        f"<next_conversation_chunk>\n{source_chunk}\n</next_conversation_chunk>"
    )
