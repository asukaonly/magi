"""Tool advisory helpers for L4 procedural memory."""
from __future__ import annotations

from typing import Any, Mapping


def build_tool_advisory(
    *,
    row: Mapping[str, Any],
    tool_name: str,
) -> dict[str, Any]:
    breaker = str(row["circuit_breaker_state"])
    success_rate = float(row["success_rate"])
    total_attempts = int(row["total_attempts"])
    return {
        "tool_name": tool_name,
        "available": breaker != "open",
        "breaker_state": breaker,
        "success_rate": success_rate,
        "total_attempts": total_attempts,
        "risk_note": build_tool_risk_note(
            breaker=breaker,
            success_rate=success_rate,
            total_attempts=total_attempts,
        ),
    }


def build_tool_risk_note(
    *,
    breaker: str,
    success_rate: float,
    total_attempts: int,
) -> str | None:
    if breaker == "open":
        return "Circuit breaker open: consecutive failures detected"
    if breaker == "half_open":
        return "Circuit breaker recovering: recent failures observed"
    if success_rate < 0.5 and total_attempts >= 3:
        return f"Low success rate ({success_rate:.0%} over {total_attempts} attempts)"
    return None


def is_tool_advisory_notable(advisory: Mapping[str, Any]) -> bool:
    return (
        advisory["breaker_state"] != "closed"
        or (float(advisory["success_rate"]) < 0.7 and int(advisory["total_attempts"]) >= 3)
    )
