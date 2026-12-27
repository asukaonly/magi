"""Sanitizers for model text payloads before exposing internal responses."""

from __future__ import annotations

import json
import re


def sanitize_llm_text(text: str) -> str:
    """Remove provider/tool protocol artifacts from plain text responses."""
    sanitized = re.sub(r"<antml:function_calls>.*?</antml:function_calls>", "", text, flags=re.DOTALL)
    sanitized = re.sub(r"<antml:tool_result>.*?</antml:tool_result>", "", sanitized, flags=re.DOTALL)
    sanitized = re.sub(r"<tool_result>.*?</tool_result>", "", sanitized, flags=re.DOTALL)
    sanitized = re.sub(r"<tool_call>.*?</tool_call>", "", sanitized, flags=re.DOTALL)
    sanitized = re.sub(r"<invoke>.*?</invoke>", "", sanitized, flags=re.DOTALL)

    return "".join(line for line in sanitized.splitlines(keepends=True) if not _printed_call(line)).strip()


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
