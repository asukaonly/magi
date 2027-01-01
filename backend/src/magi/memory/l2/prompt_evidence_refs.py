"""Request-local evidence labels; durable identities remain host-owned."""

from __future__ import annotations

from typing import Any

from .models import L2EventWindow


def evidence_ref_labels(
    window: L2EventWindow, context_messages: list[dict[str, Any]] | None
) -> dict[str, str]:
    """Assign stable short labels without modifying source message contents."""
    labels = {event.event_id: f"E{index}" for index, event in enumerate(window.events, 1)}
    for index, message in enumerate(context_messages or [], 1):
        event_id = str(message.get("event_id") or "").strip()
        if event_id:
            labels.setdefault(event_id, f"C{index}")
    return labels


def restore_evidence_refs(payload: dict[str, Any], labels: dict[str, str]) -> None:
    """Decode only reference fields, never quotes, names or other evidence text."""
    reverse = {label: event_id for event_id, label in labels.items()}
    claims = payload.get("fact_claims")
    if not isinstance(claims, list):
        return
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        values = claim.get("antecedent_event_ids")
        if isinstance(values, list):
            claim["antecedent_event_ids"] = [reverse.get(str(value).lstrip("#"), value) for value in values]
