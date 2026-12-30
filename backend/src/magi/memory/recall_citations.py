"""Reauthorize a bounded set of previously displayed citations by identity."""

from __future__ import annotations

from hashlib import blake2s
import logging
import secrets
import sqlite3
from typing import TYPE_CHECKING, Any

from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .history_governance import evidence_revision
from .hybrid_retrieval.models import RetrievalQuery
from .recall_events import govern_summary_evidence

if TYPE_CHECKING:
    from .unified_store import UnifiedMemoryStore

logger = logging.getLogger(__name__)
_INSTANCE = secrets.token_bytes(16)


async def citation_cache_token(memory: UnifiedMemoryStore | None) -> str | None:
    """A chat revision can validate citations only under the same evidence revision."""
    if memory is None:
        return None
    try:
        revision = await evidence_revision(memory)
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        logger.warning("Citation revision unavailable (error_type=%s)", type(exc).__name__)
        return None
    # Keep the shared page prefix opaque, compact and invalid across restarts.
    return blake2s(str(revision).encode(), key=_INSTANCE, digest_size=12).hexdigest() + ":"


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


async def _lineage(memory: Any, item: dict[str, Any], ref: tuple[str, str]) -> list[str]:
    """Resolve only the same record, never run a new similarity search."""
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
    originals: list[dict[str, Any]] = []
    assertions: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        try:
            ref = _reference(item)
            if not ref:
                continue
            lineage = await _lineage(memory, item, ref)
        except Exception as exc:
            logger.warning("Citation verification failed (error_type=%s)", type(exc).__name__)
            continue
        if lineage:
            group = assertions if ref[0] == "assertion" else originals
            group.append({"index": index, "source_event_ids": lineage})
    request = RetrievalQuery(query="", user_id=user_id, is_local_llm=is_local)
    # Only a current assertion with the original revision can rely on an audit backlink.
    # Verify it separately so a raw citation in the same batch cannot inherit this grant.
    allowed = await govern_summary_evidence(memory, originals, request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)
    verified = await govern_summary_evidence(
        memory, assertions, request, USER_VISIBLE_L1_RETRIEVAL_SCOPES, verify_backlinks=True,
    )
    return [items[index] for index in sorted(row["index"] for row in allowed + verified)]
