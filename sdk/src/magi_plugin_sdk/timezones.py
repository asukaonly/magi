"""Shared IANA validation for client facts and explicit time requests."""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate_timezone_id(value: str | None) -> str | None:
    """Validate timezone identity before it enters runtime context."""
    if value is not None:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("timezone must be a valid IANA timezone") from exc
    return value
