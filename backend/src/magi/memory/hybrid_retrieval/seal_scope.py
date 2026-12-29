"""Integrate reversible source restrictions without disabling unrelated summaries."""

from __future__ import annotations

from typing import Any

from ..sealed_originals import SealedOriginals
from .models import RetrievalPayload, RetrievalQuery
from .retained_scope import RetainedSourceScope


def exclude_sealed(
    seals: SealedOriginals,
    prior: RetainedSourceScope | None,
) -> RetainedSourceScope | None:
    """A preexisting positive selection must retain its original layer limits."""
    if not seals.events:
        return prior
    return RetainedSourceScope(
        ("seals", str(seals.revision), *(prior.key if prior else ())),
        lambda row: seals.allows(row) and (prior is None or prior.allows(row)),
        verify_derivatives=prior is None,
    )


def _lineage(row: dict[str, Any]) -> list[str]:
    ids = row.get("source_event_ids") or row.get("evidence_events") or row.get("evidence_event_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(key, str) and key for key in ids):
        return []
    count = row.get("source_event_count")
    if count is not None and (not isinstance(count, int) or count > len(set(ids))):
        return []
    return ids


async def verify_l2(
    scope: RetainedSourceScope,
    result: dict[str, Any],
    *,
    memory: Any,
    request: RetrievalQuery,
) -> dict[str, Any]:
    """Only fully attributable claims may reach expansion, fusion or a model ranker."""
    payload = RetrievalPayload()
    groups = ("assertions", "relationships", "episodes", "experiences")
    for group in groups:
        rows = []
        for item in result.get(group) or []:
            if isinstance(item, dict) and (ids := _lineage(item)):
                rows.append({**item, "source_event_ids": ids})
        setattr(payload, "l2_" + group, rows)
    checked = await scope.restrict_verified(payload, memory=memory, request=request)
    return {group: getattr(checked, "l2_" + group) for group in groups}
