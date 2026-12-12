"""Reauthorize a bounded set of previously displayed citations by identity."""

from __future__ import annotations

import logging
from typing import Any

from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .hybrid_retrieval.models import RetrievalQuery
from .recall_events import govern_summary_evidence

logger = logging.getLogger(__name__)


def _reference(item: dict[str, Any]) -> tuple[str, str] | None:
    kind, _, key = str(item.get("feedback_ref") or "").partition(":")
    record = item.get("record_ref")
    if isinstance(record, dict):
        record_kind, record_id = record.get("kind"), record.get("id")
        if not isinstance(record_kind, str) or not isinstance(record_id, str):
            return None
        if item.get("feedback_ref") and (record_kind, record_id) != (kind, key):
            return None
        kind, key = record_kind, record_id
    if not kind or not key:
        return None
    return kind, key


async def _lineage(memory: Any, item: dict[str, Any]) -> list[str]:
    """Resolve only the same record, never run a new similarity search."""
    ref = _reference(item)
    if ref is None:
        return []
    kind, key = ref
    saved = item.get("evidence_event_ids", [])
    if not isinstance(saved, list) or not all(isinstance(entry, str) and entry for entry in saved):
        return []
    if kind == "event":
        return [key, *saved]
    if kind == "assertion":
        raw = await memory.l2.get_tom_assertion(assertion_id=key)
        if not raw or not raw.get("slot_key"):
            return []
        rows = await memory.l2.list_current_assertions(
            entity_id=raw["entity_id"], slot_keys=[raw["slot_key"]]
        )
        current = next((row for row in rows if row["assertion_id"] == key), None)
        lineage = current and current.get("evidence_events")
    elif kind == "relationship":
        rows = await memory.l2.list_current_relationships(triple_ids=[key])
        current = next((row for row in rows if row["triple_id"] == key), None)
        lineage = current and current.get("evidence_event_ids")
    elif kind == "reflection":
        rows = await memory.l3.fetch_by_ids([key])
        current = next((row for row in rows if row["summary_id"] == key), None)
        lineage = current and current.get("source_event_ids")
    else:
        return []
    if not current or not isinstance(lineage, list) or not lineage:
        return []
    revision = current.get("updated_at") or current.get("last_validated_at")
    if not revision or revision != item.get("record_revision"):
        return []
    return [*lineage, *saved]


async def visible_citations(
    memory: Any, items: list[dict[str, Any]], *, user_id: str, is_local: bool,
) -> list[dict[str, Any]]:
    """Keep exact snapshots only while every source is still visible to this recipient."""
    if memory is None or not user_id:
        return []
    candidates = []
    for item in items:
        try:
            lineage = await _lineage(memory, item)
        except Exception as exc:
            logger.warning("Citation verification failed (error_type=%s)", type(exc).__name__)
            continue
        if lineage:
            candidates.append({"item": item, "source_event_ids": lineage})
    allowed = await govern_summary_evidence(
        memory, candidates, RetrievalQuery(query="", user_id=user_id, is_local_llm=is_local),
        USER_VISIBLE_L1_RETRIEVAL_SCOPES,
    )
    return [row["item"] for row in allowed]
