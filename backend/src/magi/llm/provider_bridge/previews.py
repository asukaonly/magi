"""Build bounded text previews for model spans across all provider paths."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ...utils.diagnostic_logging import usage_only_request_kind
from ...utils.message_text import extract_text_content
from .models import ProviderToolCall

_LIMIT = 240


@dataclass(slots=True)
class TextPreview:
    """Normalize whitespace across chunks without retaining the response body."""

    text: str = ""
    _space: bool = False
    has_text: bool = False

    def append(self, value: str) -> None:
        if not value:
            return
        self.has_text = True
        if usage_only_request_kind():
            return
        for char in value:
            if len(self.text) >= _LIMIT:
                break
            if char.isspace():
                self._space = bool(self.text)
                continue
            if self._space:
                self.text += " "
                self._space = False
            if len(self.text) < _LIMIT:
                self.text += char


def _preview(value: object) -> str:
    if not isinstance(value, str):
        return ""
    result = TextPreview()
    result.append(value)
    return result.text


def with_trace_previews(
    event_context: dict[str, Any] | None,
    *,
    messages: list[dict[str, Any]],
    response_text: str | None = None,
    tool_calls: Sequence[ProviderToolCall] = (),
) -> dict[str, Any]:
    """Expose only bounded visible text or native tool names to diagnostics."""
    context = dict(event_context or {})
    if usage_only_request_kind():
        context.pop("request_preview", None)
        context.pop("response_preview", None)
        return context
    request = _preview(context.get("request_preview"))
    if not request:
        for message in reversed(messages):
            request = _preview(extract_text_content(message.get("content")))
            if request:
                break
    response = _preview(context.get("response_preview")) or _preview(response_text)
    if not response and tool_calls:
        response = _preview("Requested tools: " + ", ".join(call.name for call in tool_calls))
    context["request_preview"] = request or None
    context["response_preview"] = response or None
    return context
