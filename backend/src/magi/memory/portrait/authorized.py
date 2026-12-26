"""Rebuild private prompt inputs from assertions with complete, readable evidence."""

from __future__ import annotations

from typing import Any

from ..evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ..hybrid_retrieval.models import RetrievalQuery
from ..recall_events import govern_summary_evidence
from ..use_context import current_use


async def authorized_assertions(memory: Any, user_id: str) -> list[dict[str, Any]]:
    """Filter before selecting preferred values. Never redact an already mixed projection."""
    use = current_use()
    if (not use or use.purpose not in {"portrait", "chat"} or not use.permits_private(user_id)
            or getattr(memory, "l2", None) is None):
        return []
    entity_id = f"user:{user_id}"
    rows = await memory.l2.list_current_assertions(
        entity_id=entity_id, entity_type="user", context_scope=None, limit=500,
    )
    selected = []
    links = []
    for assertion in rows:
        if assertion.get("entity_id") != entity_id or assertion.get("entity_type") != "user":
            continue
        if assertion.get("source_domain") == "settings_profile":
            # Profile settings are authored directly in this installation.
            selected.append(assertion)
        else:
            links.append({"source_event_ids": assertion.get("evidence_events"), "row": assertion})
    verified = await govern_summary_evidence(
        memory, links, RetrievalQuery(query="", user_id=user_id), USER_VISIBLE_L1_RETRIEVAL_SCOPES,
    )
    selected.extend(item["row"] for item in verified)
    return selected if use.current() else []
