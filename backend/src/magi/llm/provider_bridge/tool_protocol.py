"""Translate the shared function catalog and host history at the provider boundary."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from .models import ProviderUsage


class ToolTransportUnavailable(ValueError):
    """A requested native invocation cannot reach a capable transport."""


class UnexpectedToolCallError(ValueError):
    """The response signalled an action outside the requested tool protocol."""

    def __init__(self, usage: ProviderUsage | None) -> None:
        super().__init__("Provider returned an unexpected or incomplete tool call")
        self.usage = usage


def require_tool_channel(
    finish_reason: str | None,
    usage: ProviderUsage | None,
    *,
    has_calls: bool,
    allow_calls: bool,
    legacy_call: bool = False,
    announced_call: bool = False,
) -> None:
    """Reject orphan action signals before accepting text or decoding arguments."""
    if legacy_call or finish_reason == "function_call":
        raise UnexpectedToolCallError(usage)
    if has_calls and (not allow_calls or finish_reason in {"refusal", "content_filter"}):
        raise UnexpectedToolCallError(usage)
    if (announced_call or finish_reason in {"tool_calls", "tool_use"}) and not has_calls:
        raise UnexpectedToolCallError(usage)


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Tool arguments contain duplicate keys")
    return result


def tool_arguments(value: str | dict[str, Any]) -> dict[str, Any]:
    """Only a complete JSON object may become executable arguments."""
    parsed = json.loads(value, object_pairs_hook=_unique_keys) if isinstance(value, str) else value
    if not isinstance(parsed, dict):
        raise ValueError("Tool arguments must be an object")
    json.dumps(parsed, allow_nan=False)
    return parsed


def anthropic_tool_options(
    tools: list[dict[str, Any]], timeout_seconds: float | None,
) -> dict[str, Any]:
    """Omit empty options so the SDK's configured timeout remains in force."""
    options: dict[str, Any] = {}
    if timeout_seconds is not None:
        options["timeout"] = timeout_seconds
    if tools:
        definitions = []
        for tool in tools:
            function = tool["function"]
            schema = function.get("parameters", {"type": "object", "properties": {}})
            if tool.get("type") != "function" or not function["name"] or schema.get("type") != "object":
                raise ValueError("Expected a named function with an object input schema")
            definitions.append({
                "name": function["name"], "description": function.get("description") or "",
                "input_schema": schema,
            })
        options["tools"] = definitions
    return options


def assistant_content(message: dict[str, Any]) -> str | list[dict[str, Any]]:
    """Keep native blocks intact. Host and other function calls use structured tool_use."""
    content = message.get("content") or ""
    calls = message.get("tool_calls")
    if not calls:
        return content
    blocks = list(content) if isinstance(content, list) else ([{"type": "text", "text": content}] if content else [])
    for call in calls:
        function = call["function"]
        blocks.append({
            "type": "tool_use", "id": call["id"], "name": function["name"],
            "input": tool_arguments(function["arguments"]),
        })
    return blocks


def message_groups(messages: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    """Yield one wire message per turn fragment, grouping adjacent tool results."""
    pending = []
    for message in messages:
        if message.get("role") in {"tool", "tool_result"}:
            pending.append(message)
            continue
        if pending:
            yield pending
            pending = []
        yield [message]
    if pending:
        yield pending


def openai_assistant_message(message: dict[str, Any]) -> dict[str, Any]:
    """Carry calls across endpoints without sending provider-private thinking blocks."""
    if message.get("role") != "assistant" or not isinstance(message.get("content"), list):
        return message
    content = message["content"]
    if not any(b.get("type") in {"thinking", "redacted_thinking", "tool_use"} for b in content):
        return message
    result: dict[str, Any] = {
        "role": "assistant",
        "content": "".join(b["text"] for b in content if b.get("type") == "text"),
    }
    calls = [
        {
            "type": "function", "id": block["id"],
            "function": {"name": block["name"], "arguments": json.dumps(block["input"], ensure_ascii=False)},
        }
        for block in content if block.get("type") == "tool_use"
    ]
    if calls:
        result["tool_calls"] = calls
    return result


def discard_narration(assistant: dict[str, Any]) -> dict[str, Any]:
    """Keep native signatures and calls without replaying untrusted narration."""
    cleaned = dict(assistant)
    blocks = cleaned.get("content")
    if isinstance(blocks, list):
        cleaned["content"] = [block for block in blocks if block.get("type") != "text"]
    else:
        cleaned["content"] = ""
        cleaned.pop("responses_replay", None)
    return cleaned
