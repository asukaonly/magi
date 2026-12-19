"""Optional cross-session reference to a closely matching personal conversation."""

from __future__ import annotations

import math
from typing import Any

from ..core.sqlite import sqlite_connection_async
from .chat_turn_links import governed_chat_ids, is_chat_original
from .evidence.recall import select_evidence
from .hybrid_retrieval.retained_scope import current_retained_scope
from .model_egress import MemoryModelEgress
from .privacy_filter import resolve_privacy_filter_settings

_MIN_COSINE = 0.80
_MIN_LEAD = 0.05
_MAX_CHARS = 240


def _identity(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


async def related_user_quotes(
    memory: Any, *, user_id: str, excluded_turn_ids: frozenset[str], query: str,
) -> list[str]:
    """Return at most two past user statements. A miss must leave ordinary chat intact."""
    if (not user_id or not excluded_turn_ids or not query or len(query) > 512 or len(_identity(query)) < 5
            or getattr(memory, "l1", None) is None):
        return []
    async with memory.memory_operation_guard():
        candidates = await memory.l1.local_chat_candidates(query=query, user_id=user_id)
        if not candidates or memory.memory_clear_in_progress():
            return []
        # The receiving adapter is chosen after prompt assembly. Keep even
        # local chat references safe for a cloud recipient at this boundary.
        egress = MemoryModelEgress(is_local=False, settings=resolve_privacy_filter_settings())
        scope = current_retained_scope()
        query_key = _identity(query)

        def eligible(row: dict[str, Any]) -> bool:
            return bool(
                row.get("user_id") == user_id and row.get("source") == "chat"
                and row.get("turn_id") and row["turn_id"] not in excluded_turn_ids and row.get("session_id")
                and row.get("memory_domain") == "user_authored" and row.get("cognition_eligible") is True
                and row.get("l1_retrieval_scope") == "fact_authoritative"
                and row.get("evidence_class") == "user_self_report" and is_chat_original(row, role="user")
                and len(row["content"]) <= _MAX_CHARS and _identity(row["content"]) != query_key
                and (scope is None or scope.allows(row)) and egress.allows(row)
            )

        ranked = sorted(
            (row for row in candidates if math.isfinite(row["cosine"]) and eligible(row)),
            key=lambda row: row["cosine"], reverse=True,
        )
        ranked = select_evidence(ranked, "", include_conversation=False)
        if not ranked or ranked[0]["cosine"] < _MIN_COSINE:
            return []
        async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
            await db.execute("BEGIN")
            allowed = await governed_chat_ids(db, ranked)
        ranked = [row for row in ranked if row["event_id"] in allowed]
        if not ranked or ranked[0]["cosine"] < _MIN_COSINE:
            return []
        anchor = ranked[0]
        links = await memory.linked_chat_events(
            user_id=user_id, event_ids=[anchor["event_id"]], limit_per_event=1, is_local_llm=egress.is_local,
        )
        # The link store authorizes both complete turns. Only user statements can
        # reach an ordinary prompt, even when the paired assistant framed the topic.
        pair = links.get(anchor["event_id"], [])
        if memory.memory_clear_in_progress() or any(row.get("turn_id") in excluded_turn_ids for row in pair):
            return []
        related = [row for row in pair
                   if row.get("session_id") == anchor["session_id"] and eligible(row)]
        group = [anchor, *select_evidence(related, "", include_conversation=False)[:1]]
        identities = {_identity(row["content"]) for row in group}
        if any(anchor["cosine"] - row["cosine"] < _MIN_LEAD
               and _identity(row["content"]) not in identities for row in ranked[1:]):
            return []
        quotes: list[str] = []
        for row in sorted(group, key=lambda row: row["session_seq"]):
            prepared = egress.prepare_record(row)
            if not prepared or len(prepared["content"]) > _MAX_CHARS:
                return []
            quote = prepared["content"].strip()
            if quote and quote not in quotes:
                quotes.append(quote)
        return quotes
