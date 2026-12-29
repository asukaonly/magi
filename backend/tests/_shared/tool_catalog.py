"""Minimal provider-visible tool schemas for native transport tests."""

from typing import Any


def tool_catalog(*names: str) -> list[dict[str, Any]]:
    return [
        {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
        for name in names
    ]
