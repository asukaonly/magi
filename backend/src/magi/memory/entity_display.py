"""Resolve readable entity labels separately from governed assertion targets."""

from __future__ import annotations

from dataclasses import dataclass

# Hash-likeness threshold: a slug is treated as a hash when length >= 8 AND
# >= 80% of characters are lowercase hex (0-9, a-f). Empirical: matches the
# uuid-style ids used by L2 (e.g. 74f953b57f75) without false-positive on
# common username/topic forms.
_MIN_HASH_LENGTH = 8
_HASH_RATIO_THRESHOLD = 0.8
_HEX_CHARS = frozenset("0123456789abcdef")


def parse_entity_id(entity_id: str) -> tuple[str, str] | None:
    """Parse 'type:slug' into (type, slug). Only splits on the first colon
    so slugs containing ':' are preserved (e.g. 'preference:address_form:子涵'
    → ('preference', 'address_form:子涵')). Returns None when the format
    isn't valid."""
    if not entity_id:
        return None
    if ":" not in entity_id:
        return None
    entity_type, _, slug = entity_id.partition(":")
    if not entity_type or not slug:
        return None
    return entity_type, slug


def is_hash_like_slug(slug: str) -> bool:
    """True when the slug looks like a UUID / hash rather than human text.

    Heuristic: length >= 8 AND >= 80% of characters are lowercase hex digits.
    Short strings (<8 chars) and strings with significant non-hex characters
    are treated as human-readable."""
    if len(slug) < _MIN_HASH_LENGTH:
        return False
    hex_count = sum(1 for c in slug if c in _HEX_CHARS)
    return (hex_count / len(slug)) >= _HASH_RATIO_THRESHOLD


def _name(entity_id: str, value: object) -> str | None:
    """Identifiers and their opaque slugs cannot also serve as display labels."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not name or name == entity_id:
        return None
    parsed = parse_entity_id(entity_id)
    if parsed and name == parsed[1] and is_hash_like_slug(name):
        return None
    return name


def catalog_name_for(entity_id: str, canonical_names: dict[str, str]) -> str | None:
    """Return the authorized catalog name without deriving a target from a display hint."""
    return _name(entity_id, canonical_names.get(entity_id)) if entity_id else None


@dataclass(frozen=True, slots=True)
class EntityLabel:
    """Only a label derived from a readable slug carries a type for localization."""

    text: str
    slug_type: str | None = None


def resolve_entity_label(
    entity_id: str,
    canonical_names: dict[str, str],
    *labels: object,
) -> EntityLabel | None:
    """Prefer a catalog name, then a supplied label, then a readable typed identifier."""
    if catalog_name := catalog_name_for(entity_id, canonical_names):
        return EntityLabel(catalog_name)
    for label in labels:
        if name := _name(entity_id, label):
            return EntityLabel(name)
    parsed = parse_entity_id(entity_id)
    if parsed is None:
        return None
    entity_type, slug = parsed
    if is_hash_like_slug(slug):
        return EntityLabel(f"(未命名 {entity_type})")
    return EntityLabel(slug, entity_type)
