"""Recipient-specific egress policy for retrieval model calls and answer payloads."""

from collections.abc import Iterable
from typing import Any

from ..privacy_filter import (
    evaluate_source_privacy,
    is_local_llm_endpoint,
    redact_cloud_egress_text,
    redact_structured_for_cloud,
    resolve_privacy_filter_settings,
    should_exclude_event_from_llm,
)


def is_local_retrieval_model(bridge: Any) -> bool:
    """Use the adapter that will receive this call, including unknown endpoints."""
    return is_local_llm_endpoint(getattr(getattr(bridge, "llm", None), "base_url", None))


def should_mask_model_previews(bridge: Any) -> bool:
    """Mask complete values before shortening them into model-facing candidate previews."""
    settings = resolve_privacy_filter_settings()
    return (
        not is_local_retrieval_model(bridge) and settings.enabled and settings.redact_cloud_egress
    )


def prepare_model_prompt(
    bridge: Any,
    text: str,
    *,
    records: Iterable[dict[str, Any]] = (),
) -> str | None:
    """Return a cloud-safe prompt, or skip the optional call to retain local-only candidates."""
    if is_local_retrieval_model(bridge):
        return text
    settings = resolve_privacy_filter_settings()
    if any(
        should_exclude_event_from_llm(row, is_local_provider=False, settings=settings)
        for row in records
    ):
        return None
    if settings.enabled and settings.redact_cloud_egress:
        text, _ = redact_cloud_egress_text(text)
    decision = evaluate_source_privacy(content=text, settings=settings)
    return text if decision.action == "allow" else None


def redact_recall_record(
    value: Any,
    *,
    scope_field: str | None,
    resolved_conditions: list[dict[str, str]],
) -> tuple[Any, bool]:
    """Preserve only canonical host-resolved scope references in their typed output fields."""
    scope = value.get(scope_field) if scope_field and isinstance(value, dict) else None
    if isinstance(scope, dict) and isinstance(scope.get("all_of"), list):
        verified = [condition for condition in resolved_conditions if condition in scope["all_of"]]
        if verified and scope == {"all_of": verified}:
            remaining = {key: item for key, item in value.items() if key != scope_field}
            clean, changed = redact_structured_for_cloud(remaining)
            clean[scope_field] = {"all_of": verified}
            return clean, changed
    return redact_structured_for_cloud(value)
