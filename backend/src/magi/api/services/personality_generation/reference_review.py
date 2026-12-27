"""Build a per-draft review without putting creative choices in the research cache."""

from __future__ import annotations

from typing import Any, Optional

from ....personality.reference_research import ReferenceDossier
from ....personality.reference_research.service import calculate_profile_coverage
from ...routers.personality_config_schemas import PersonalityConfigModel


def _adaptations(config: PersonalityConfigModel, target_language: str) -> list[str]:
    """Quote actual final choices, including any corrections from integration."""
    chat = config.registers.get("chat")
    change = next((
        item for item in config.situational_shifts
        if not item.serious_clamp and item.when.strip() and item.shift.strip()
    ), None)
    chinese = target_language.casefold().startswith(("chinese", "zh", "中文"))
    fields = (
        ("名字", "Name", config.name),
        ("个性", "Character", config.identity_core.identity_statement),
        ("关注点", "Notices", " / ".join(config.identity_core.attention_biases)),
        ("在意的事", "Values", " / ".join(config.identity_core.values_loved)),
        ("表达", "Voice", config.idiolect.sentence_style),
        ("闲聊", "Conversation", chat.behavior if chat else ""),
        ("情境变化", "Shift", f"{change.when} → {change.shift}" if change else ""),
        ("初次见面", "Opening", config.bootstrap.opening_line if config.bootstrap else ""),
    )
    return [
        (f"{zh} · {value}" if chinese else f"{en} · {value}")[:500]
        for zh, en, value in fields
        if value.strip()
    ]


def build_reference_review(
    dossier: Optional[ReferenceDossier],
    profile: Optional[dict[str, Any]],
    config: PersonalityConfigModel,
    target_language: str,
) -> Optional[ReferenceDossier]:
    """Separate the verified claims, optional model suggestions and authored result."""
    if dossier is None:
        return None
    review = dossier.model_copy(deep=True)
    material = profile or {}
    evidence = material.get("evidence_by_dimension") or {}
    review.profile_dimensions = {
        key: [item["claim"] for item in items] for key, items in evidence.items()
    }
    review.coverage = calculate_profile_coverage({"dimensions": review.profile_dimensions})
    review.unknowns = list(material.get("unknowns", dossier.unknowns))[:16]
    suggestions = material.get("dimensions") or {}
    review.model_inferences = list(dict.fromkeys(
        text[:500] for items in suggestions.values() for text in items
    ))[:8]
    review.adaptations = _adaptations(config, target_language)
    return review
