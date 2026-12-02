"""Recipient-specific egress policy for retrieval model calls and answer payloads."""

from collections.abc import Iterable
from typing import Any

from ..model_egress import MemoryModelEgress
from ..privacy_filter import is_local_llm_endpoint, redact_structured_for_cloud


def is_local_retrieval_model(bridge: Any) -> bool:
    """Use the adapter that will receive this call, including unknown endpoints."""
    return is_local_llm_endpoint(getattr(getattr(bridge, "llm", None), "base_url", None))


def should_mask_model_previews(bridge: Any) -> bool:
    """Mask complete values before shortening them into model-facing candidate previews."""
    return MemoryModelEgress.for_adapter(getattr(bridge, "llm", None)).masks_text


def prepare_model_prompt(
    bridge: Any,
    text: str,
    *,
    records: Iterable[dict[str, Any]] = (),
) -> str | None:
    """Return a cloud-safe prompt, or skip the optional call to retain local-only candidates."""
    policy = MemoryModelEgress.for_adapter(getattr(bridge, "llm", None))
    if not policy.is_local and any(not policy.allows(row) for row in records):
        return None
    return policy.prepare_text(text)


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
