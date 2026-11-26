"""Recipient-specific input policy for optional retrieval model calls."""

from collections.abc import Iterable
from typing import Any

from ..privacy_filter import (
    evaluate_source_privacy,
    is_local_llm_endpoint,
    redact_cloud_egress_text,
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
