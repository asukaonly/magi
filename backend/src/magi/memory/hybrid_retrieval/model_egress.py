"""Recipient-specific egress policy for retrieval model calls and answer payloads."""

from collections.abc import Iterable
from typing import Any
from uuid import UUID

from ..context_scope import normalize_context_scope
from ..model_egress import MemoryModelEgress
from ..privacy_filter import (
    is_active_chat_llm_local,
    is_excluded_from_llm,
    redact_structured_for_cloud,
    resolve_privacy_filter_settings,
    should_exclude_event_from_llm,
)
from .model_binding import RetrievalModel
from .models import RetrievalPayload, RetrievalQuery


def _policy(bridge: Any) -> MemoryModelEgress:
    if isinstance(bridge, RetrievalModel):
        return bridge.policy
    return MemoryModelEgress.for_adapter(getattr(bridge, "llm", None))


def is_local_retrieval_model(bridge: Any) -> bool:
    """Use the adapter that will receive this call, including unknown endpoints."""
    return _policy(bridge).is_local


def should_mask_model_previews(bridge: Any) -> bool:
    """Mask complete values before shortening them into model-facing candidate previews."""
    return _policy(bridge).masks_text


def prepare_model_prompt(
    bridge: Any,
    text: str,
    *,
    records: Iterable[dict[str, Any]] = (),
) -> str | None:
    """Return a cloud-safe prompt, or skip the optional call to retain local-only candidates."""
    policy = _policy(bridge)
    if not policy.is_local and any(not policy.allows(row) for row in records):
        return None
    return policy.prepare_text(text)


_REFERENCE_FIELDS = {"l2_experiences": "experience_id", "l2_assertions": "assertion_id"}


def _canonical_reference(field: str, value: str) -> bool:
    assertion = field == "assertion_id"
    try:
        parsed = UUID(value.removeprefix("assert_") if assertion else value)
    except ValueError:
        return False
    canonical = f"assert_{parsed.hex}" if assertion else str(parsed)
    return parsed.version == 4 and value == canonical


def resolved_references(payload: RetrievalPayload) -> frozenset[tuple[str, str]]:
    """Capture governed IDs before structured recall can add user-controlled data."""
    return frozenset(
        (name, key)
        for name, field in _REFERENCE_FIELDS.items()
        for row in getattr(payload, name)
        if isinstance(key := row.get(field), str) and _canonical_reference(field, key)
    )


def _redact_recall_record(
    value: Any,
    *,
    section: str,
    resolved_conditions: list[dict[str, str]],
    references: frozenset[tuple[str, str]],
) -> tuple[Any, bool]:
    """Keep host-resolved references separate from free text and nested metadata."""
    if not isinstance(value, dict):
        return redact_structured_for_cloud(value)

    preserved: dict[str, Any] = {}
    field = _REFERENCE_FIELDS.get(section)
    if field is not None:
        key = value.get(field)
        if isinstance(key, str) and (section, key) in references:
            preserved[field] = key
    if section in {"trace", "l2_relationships", "l2_assertions"}:
        field = "context_scope" if section == "trace" else "scope"
        scope = value.get(field)
        if isinstance(scope, dict) and isinstance(scope.get("all_of"), list):
            verified = [condition for condition in resolved_conditions if condition in scope["all_of"]]
            if verified and scope == {"all_of": verified}:
                preserved[field] = {"all_of": verified}
    if not preserved:
        return redact_structured_for_cloud(value)
    clean, changed = redact_structured_for_cloud({key: item for key, item in value.items() if key not in preserved})
    clean.update(preserved)
    return clean, changed


def apply_llm_egress_privacy(
    *,
    request: RetrievalQuery,
    payload: RetrievalPayload,
    references: frozenset[tuple[str, str]] = frozenset(),
) -> RetrievalPayload:
    """Apply the same recipient policy to originals, bundled evidence, summaries and traces."""
    is_local = (
        bool(request.is_local_llm)
        if request.is_local_llm is not None
        else is_active_chat_llm_local()
    )
    if is_local:
        payload.trace["egress_privacy"] = {
            "is_local_provider": True,
            "excluded_local_only_count": 0,
            "redacted": False,
        }
        return payload

    excluded_ids: set[str] = set()
    kept_events: list[dict[str, Any]] = []
    for event in payload.l1_events:
        if isinstance(event, dict) and should_exclude_event_from_llm(
            event,
            is_local_provider=False,
        ):
            event_id = str(event.get("event_id") or "").strip()
            if event_id:
                excluded_ids.add(event_id)
            continue
        kept_events.append(event)
    excluded_count = len(payload.l1_events) - len(kept_events)
    payload.l1_events = kept_events

    if payload.l1_evidence_bundles:
        filtered_bundles: list[dict[str, Any]] = []
        for bundle in payload.l1_evidence_bundles:
            if not isinstance(bundle, dict):
                continue
            next_bundle = dict(bundle)
            for key in ("events", "answer_events"):
                items = next_bundle.get(key)
                if isinstance(items, list):
                    kept_items = []
                    for item in items:
                        if isinstance(item, dict) and (
                            str(item.get("event_id") or "").strip() in excluded_ids
                            or should_exclude_event_from_llm(item, is_local_provider=False)
                        ):
                            item_id = str(item.get("event_id") or "").strip()
                            if item_id and item_id not in excluded_ids:
                                excluded_ids.add(item_id)
                                excluded_count += 1
                            continue
                        kept_items.append(item)
                    next_bundle[key] = kept_items
            hit_ids = next_bundle.get("hit_event_ids")
            if isinstance(hit_ids, list):
                next_bundle["hit_event_ids"] = [
                    eid for eid in hit_ids if str(eid or "").strip() not in excluded_ids
                ]
            if (
                next_bundle.get("events")
                or next_bundle.get("answer_events")
                or next_bundle.get("hit_event_ids")
            ):
                filtered_bundles.append(next_bundle)
        payload.l1_evidence_bundles = filtered_bundles

    if payload.l1_timeline_summary:
        filtered_timeline: list[dict[str, Any]] = []
        for entry in payload.l1_timeline_summary:
            if not isinstance(entry, dict):
                continue
            entry_id = str(entry.get("event_id") or "").strip()
            if entry_id and entry_id in excluded_ids:
                continue
            supporting = entry.get("supporting_event_ids")
            if isinstance(supporting, list) and supporting and all(
                str(eid or "").strip() in excluded_ids for eid in supporting
            ):
                continue
            if should_exclude_event_from_llm(
                {"content": str(entry.get("summary") or entry.get("content") or "")},
                is_local_provider=False,
            ):
                excluded_count += 1
                continue
            filtered_timeline.append(entry)
        payload.l1_timeline_summary = filtered_timeline

    privacy_cfg = resolve_privacy_filter_settings()
    mask = privacy_cfg.enabled and privacy_cfg.redact_cloud_egress
    resolved_conditions = normalize_context_scope(request.context_scope).get("all_of", []) if mask else []
    any_redacted = False
    for attr in (
        "l0_workbench", "l1_events", "l1_evidence_bundles", "l1_timeline_summary",
        "l2_entity_cards", "l2_relationships", "l2_assertions", "l2_episodes",
        "l2_experiences", "l2_state_facts", "l2_state_history", "l3_reflections",
        "l4_procedures", "structured_results",
    ):
        rows = getattr(payload, attr)
        if not rows:
            continue
        permitted = []
        for row in rows:
            if is_excluded_from_llm(row):
                excluded_count += 1
                continue
            if mask:
                row, changed = _redact_recall_record(
                    row, section=attr, resolved_conditions=resolved_conditions,
                    references=references,
                )
                any_redacted = any_redacted or changed
            permitted.append(row)
        setattr(payload, attr, permitted)
    if mask and payload.trace:
        payload.trace, trace_changed = _redact_recall_record(
            payload.trace, section="trace", resolved_conditions=resolved_conditions,
            references=references,
        )
        any_redacted = any_redacted or trace_changed

    pre_dropped = int(payload.trace.get("l1_egress_privacy_dropped_count") or 0)
    payload.trace["egress_privacy"] = {
        "is_local_provider": False,
        "excluded_local_only_count": excluded_count + pre_dropped,
        "redacted": any_redacted,
    }
    return payload
