"""Shared boundaries for private and interaction-changing profile signals."""

from __future__ import annotations

PRIVATE_PROFILE_FAMILIES = frozenset(
    {
        "identity",
        "health",
        "medical",
        "finance",
        "financial",
        "relationship",
        "family",
        "sexuality",
        "religion",
        "politics",
        "sensitive",
        "location",
    }
)


def is_private_trait(trait_name: str) -> bool:
    """Classify by the host-owned ontology, never by the user's wording."""
    return trait_name.strip().casefold().partition(".")[0] in PRIVATE_PROFILE_FAMILIES


def requires_profile_confirmation(trait_name: str) -> bool:
    """An inferred identity or communication choice must not direct future replies."""
    return trait_name.startswith("communication.") or is_private_trait(trait_name)
