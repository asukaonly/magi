"""Pure helper functions for chat post-processing."""

from __future__ import annotations

import time
from typing import Any

from magi.agent.runtime.contracts import FactRecord


def build_trace_id(turn_id: str) -> str:
    return f"trace:{turn_id}"


def build_root_span_id(turn_id: str) -> str:
    return f"{turn_id}:turn"


def build_span_id(turn_id: str, suffix: str) -> str:
    return f"{turn_id}:{suffix}"


def resolve_started_at_ms(latest_fact: FactRecord) -> int:
    """Use the same admission timestamp for every terminal outcome."""
    return max(0, int(float(latest_fact.timestamp or time.time()) * 1000))


def normalize_mode(mode: Any) -> str:
    return str(getattr(mode, "value", mode) or "agent_run")
