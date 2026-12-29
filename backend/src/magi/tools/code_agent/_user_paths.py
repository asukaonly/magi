"""Read-only path resolution for the user-level settings and display cache."""

from __future__ import annotations

from pathlib import Path

from magi_plugin_sdk.runtime_paths import get_magi_home


def code_agent_settings_path() -> Path:
    return get_magi_home() / "code_agent.toml"


def code_agent_probe_cache_path() -> Path:
    return get_magi_home() / "code_agent_probe.json"
