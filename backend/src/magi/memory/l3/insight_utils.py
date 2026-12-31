"""Shared helpers for deterministic L3 insight rendering."""

from __future__ import annotations

import json

from ... import i18n as core_i18n


def wants_zh() -> bool:
    """Return whether generated user-facing insight text should use zh-CN."""
    return core_i18n.is_effective_zh_language(default="en")


def trait_group(trait_name: str) -> str:
    normalized = str(trait_name or "").strip()
    if (
        normalized in {"music_interests", "music.artists", "music.genres"}
        or normalized.startswith("preference.music.")
    ):
        return "music_preferences"
    return normalized


def decode_value(value: str) -> object:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value
