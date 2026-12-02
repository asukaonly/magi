"""Source eligibility and text masking for the model receiving a memory request."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..config.memory_models import PrivacyFilterSettings
from .privacy_filter import (
    evaluate_source_privacy,
    is_local_llm_endpoint,
    redact_cloud_egress_text,
    redact_structured_for_cloud,
    resolve_privacy_filter_settings,
    should_exclude_event_from_llm,
)


@dataclass(frozen=True, slots=True)
class MemoryModelEgress:
    """Apply the same privacy settings to source records and the rendered request."""

    is_local: bool
    settings: PrivacyFilterSettings

    @classmethod
    def for_adapter(cls, adapter: object | None) -> MemoryModelEgress:
        return cls(
            is_local=is_local_llm_endpoint(getattr(adapter, "base_url", None)),
            settings=resolve_privacy_filter_settings(),
        )

    @property
    def masks_text(self) -> bool:
        return not self.is_local and self.settings.enabled and self.settings.redact_cloud_egress

    def allows(self, record: Mapping[str, Any]) -> bool:
        return not should_exclude_event_from_llm(
            record, is_local_provider=self.is_local, settings=self.settings,
        )

    def prepare_record(self, record: Mapping[str, Any]) -> dict[str, Any] | None:
        """Filter the complete source before rendering or shortening any of its fields."""
        if not self.allows(record):
            return None
        if self.masks_text:
            prepared: dict[str, Any] = redact_structured_for_cloud(dict(record))[0]
            return prepared
        return dict(record)

    def prepare_text(self, text: str) -> str | None:
        """Check remaining free text, such as user instructions or a model-generated draft."""
        if self.is_local:
            return text
        if self.masks_text:
            text, _ = redact_cloud_egress_text(text)
        decision = evaluate_source_privacy(content=text, settings=self.settings)
        return text if decision.action == "allow" else None
