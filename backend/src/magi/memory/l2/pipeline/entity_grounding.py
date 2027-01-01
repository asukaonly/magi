"""Deterministic evidence and script grounding for Phase 1 entities."""

from __future__ import annotations

import unicodedata

from ..claim_spans import ClaimSpanIndex, eligible_evidence_ranges
from ..entities.identity import normalized_entity_name
from ..entity_names import valid_entity_name
from ..models import L2EventWindow
from ..ontology import normalize_entity_type


def evidence_script_names(event_window: L2EventWindow) -> tuple[str, ...]:
    """Return the letter scripts present in the current eligible evidence."""

    scripts: set[str] = set()
    for event in event_window.events:
        for start, end in eligible_evidence_ranges(event):
            scripts.update(_letter_scripts(event.content[start:end]))
    return tuple(sorted(scripts))


def normalize_phase1_entity_contract(
    payload: dict[str, object],
    claim_spans: ClaimSpanIndex,
) -> list[str]:
    """Ground each name in its cited sentence without rewriting other proposals."""

    raw_entities = payload.get("entities")
    if not isinstance(raw_entities, list):
        return []

    normalizations: list[str] = []
    kept_entities: list[dict[str, object]] = []
    rejected_count = 0
    repaired_name_count = 0
    dropped_alias_count = 0
    rejected_non_entity_count = 0

    for index, raw_entity in enumerate(raw_entities):
        if not isinstance(raw_entity, dict):
            rejected_count += 1
            normalizations.append(f"entities[{index}]: dropped non-object candidate")
            continue

        entity = dict(raw_entity)
        surface = _non_empty_text(entity.get("surface"))
        span = claim_spans.take_reference(entity)
        if span is None or surface is None or surface not in span.text:
            rejected_count += 1
            normalizations.append(
                f"entities[{index}]: dropped candidate (missing exact current evidence)"
            )
            continue

        if entity.get("referent_kind") != "entity":
            rejected_count += 1
            rejected_non_entity_count += 1
            normalizations.append(f"entities[{index}]: dropped candidate (non-entity or unknown referent)")
            continue
        entity_type = _non_empty_text(entity.get("entity_type")) or ""
        name = _non_empty_text(entity.get("normalized_name"))
        if span.provenance.source == "chat" and normalize_entity_type(entity_type) == "person":
            # A personal alias requires a separate, reviewed declaration.
            entity["alias_signals"] = []
            name = surface
        elif not name or normalized_entity_name(name) not in normalized_entity_name(surface):
            name = surface
            repaired_name_count += 1
            normalizations.append(f"entities[{index}].normalized_name: restored source surface")
        entity["normalized_name"] = name
        if not valid_entity_name(surface) or not valid_entity_name(name):
            rejected_count += 1
            normalizations.append(f"entities[{index}]: dropped candidate (invalid name shape)")
            continue

        aliases = entity.get("alias_signals")
        grounded_aliases: list[str] = []
        seen_aliases: set[str] = {
            normalized_entity_name(surface),
            normalized_entity_name(name),
        }
        if isinstance(aliases, list):
            for alias in aliases:
                alias_text = _non_empty_text(alias)
                if alias_text is None:
                    continue
                alias_key = normalized_entity_name(alias_text)
                if alias_key in seen_aliases:
                    continue
                if alias_text not in span.text:
                    dropped_alias_count += 1
                    continue
                seen_aliases.add(alias_key)
                grounded_aliases.append(alias_text)
        entity["_evidence_span"] = span
        entity["surface"] = surface
        entity["alias_signals"] = grounded_aliases
        kept_entities.append(entity)

    payload["entities"] = kept_entities
    diagnostics = payload.get("diagnostics")
    if not isinstance(diagnostics, dict):
        diagnostics = {}
        payload["diagnostics"] = diagnostics
    for key in (
        "rejected_entity_count",
        "repaired_entity_name_count",
        "dropped_entity_alias_count",
        "rejected_non_entity_count",
    ):
        diagnostics.pop(key, None)
    diagnostics["entity_status"] = "found" if kept_entities else "none"
    if rejected_count:
        diagnostics["rejected_entity_count"] = rejected_count
    if repaired_name_count:
        diagnostics["repaired_entity_name_count"] = repaired_name_count
    if dropped_alias_count:
        diagnostics["dropped_entity_alias_count"] = dropped_alias_count
        normalizations.append(
            f"entities: dropped {dropped_alias_count} alias signals without current evidence"
        )
    if rejected_non_entity_count:
        diagnostics["rejected_non_entity_count"] = rejected_non_entity_count
    return normalizations


def _letter_scripts(value: object) -> set[str]:
    scripts: set[str] = set()
    for character in unicodedata.normalize("NFKC", str(value or "")):
        if not unicodedata.category(character).startswith("L"):
            continue
        scripts.add(_letter_script(character))
    return scripts


def _letter_script(character: str) -> str:
    name = unicodedata.name(character, "")
    if "CJK" in name or "IDEOGRAPH" in name:
        return "Han"
    for marker, script in (
        ("HIRAGANA", "Hiragana"),
        ("KATAKANA", "Katakana"),
        ("HANGUL", "Hangul"),
        ("CYRILLIC", "Cyrillic"),
        ("LATIN", "Latin"),
        ("ARABIC", "Arabic"),
        ("HEBREW", "Hebrew"),
        ("DEVANAGARI", "Devanagari"),
        ("THAI", "Thai"),
        ("GREEK", "Greek"),
    ):
        if marker in name:
            return script
    return "Other"


def _non_empty_text(value: object) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


__all__ = [
    "evidence_script_names",
    "normalize_phase1_entity_contract",
]
