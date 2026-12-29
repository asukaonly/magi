"""Identify an exact version of an original released on a memory page."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
from typing import Any

from ..recall_rendering import aggregate_by_statement


def record_key(item: Mapping[str, Any]) -> str:
    """Include scope, speaker and correction changes even when text is unchanged."""
    fields = (
        "memory_ref", "kind", "source", "source_layer", "source_ref", "status", "author_type",
        "evidence_semantics", "correction_status", "attribution", "updated_at", "occurred_at",
        "statement", "truncated",
    )
    identity = {key: item.get(key) for key in fields}
    return sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()


def intact_original(row: Mapping[str, Any], *, max_text_chars: int | None = None) -> bool:
    """Require unique identity, a whole original and consistent provenance."""
    ref = row.get("memory_ref")
    read, source = row.get("read") or {}, row.get("source_ref") or {}
    text = str(row.get("statement") or "").strip()
    return bool(
        isinstance(ref, str) and ref.strip() and text and row.get("kind", "event") == "event"
        and (not row.get("feedback_ref") or row["feedback_ref"] == f"event:{ref}")
        and isinstance(source, dict) and (not source.get("event_id") or source["event_id"] == ref)
        and not row.get("truncated") and (max_text_chars is None or len(text) <= max_text_chars)
        and isinstance(read, dict) and not read.get("offset") and read.get("next_offset") is None
    )


def delivered_findings(selected: list[dict[str, Any]], limit: int) -> tuple[list[dict[str, Any]], int]:
    """Use one excerpt policy for rendering and identifying complete originals."""
    focused = len(selected) == 1 and (selected[0].get("kind") == "source_record" or selected[0].get("read"))
    return aggregate_by_statement(selected), 16384 if focused else limit


def released_records(selected: list[dict[str, Any]], limit: int) -> tuple[str, ...]:
    """Bind only packed originals shown in full, excluding shortened excerpts."""
    delivered, budget = delivered_findings(selected, limit)
    return tuple(
        record_key(row) for row in delivered
        if row["count"] == 1 and intact_original(row, max_text_chars=budget)
    )
