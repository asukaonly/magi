"""Sanitizers for model text payloads before exposing internal responses."""

from __future__ import annotations

import json
import re

_BLOCKS = {
    f"<{name}>": f"</{name}>" for name in ("antml:function_calls", "antml:tool_result", "tool_result", "tool_call", "invoke")
}
_TAGS = (*_BLOCKS, *_BLOCKS.values())
_TAG = re.compile("|".join(map(re.escape, _TAGS)))
_PREFIXES = frozenset(tag[:i] for tag in _TAGS for i in range(1, len(tag)))
_BREAKS = "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"


class ProtocolTextFilter:
    """Project model text for display without interpreting printed calls."""

    def __init__(self) -> None:
        self._blocks: list[str] = []
        self._prefix = ""
        self._line: list[str] | None = []
        self._json = False

    def feed(self, text: str) -> str:
        """Stream prose immediately, holding incomplete tags and possible call lines."""
        result: list[str] = []
        for part in self._outside_blocks(text).splitlines(keepends=True):
            if self._line is None:
                result.append(part)
            else:
                self._line.append(part)
                if not self._json and (start := part.lstrip()):
                    if start.startswith("{"):
                        self._json = True
                    else:
                        result.extend(self._line)
                        self._line = None
            if part[-1] in _BREAKS:
                result.append(self._finish_line())
        return "".join(result)

    def flush(self) -> str:
        """Drop unterminated private blocks and release literal tag prefixes."""
        if self._prefix and not self._blocks and self._line is not None:
            self._line.append(self._prefix)
        suffix = self._prefix if not self._blocks and self._line is None else ""
        self._blocks.clear()
        self._prefix = ""
        return suffix + self._finish_line()

    def _finish_line(self) -> str:
        line = "".join(self._line or ())
        self._line = []
        self._json = False
        return line[len(line.rstrip(_BREAKS)):] if _printed_call(line) else line

    def _outside_blocks(self, text: str) -> str:
        if not self._prefix and "<" not in text:
            return "" if self._blocks else text
        text = self._prefix + text
        # Only a proper tag prefix can straddle the next chunk.
        last = text.rfind("<")
        self._prefix = text[last:] if last >= 0 and text[last:] in _PREFIXES else ""
        if self._prefix:
            text = text[:last]
        visible: list[str] = []
        start = 0
        for match in _TAG.finditer(text):
            if not self._blocks:
                visible.append(text[start:match.start()])
            tag = match[0]
            if tag in _BLOCKS:
                self._blocks.append(_BLOCKS[tag])
            elif self._blocks and self._blocks[-1] == tag:
                self._blocks.pop()
            elif not self._blocks:
                visible.append(tag)
            start = match.end()
        if not self._blocks:
            visible.append(text[start:])
        return "".join(visible)


def sanitize_llm_text(text: str) -> str:
    """Use the same policy for buffered responses and previews."""
    projection = ProtocolTextFilter()
    return (projection.feed(text) + projection.flush()).strip()


def _printed_call(line: str) -> bool:
    stripped = line.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return False
    try:
        value = json.loads(stripped)
    except (ValueError, RecursionError):
        return False
    return (
        isinstance(value, dict)
        and value.keys() == {"name", "arguments"}
        and isinstance(value["name"], str)
        and isinstance(value["arguments"], dict)
    )
