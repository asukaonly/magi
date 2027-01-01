"""Deterministic evidence and script grounding for Phase 1 entities."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

from ..entity_names import valid_entity_name
from ..models import L2BatchEvent, L2EventWindow
from ..ontology import normalize_entity_type
from ..document_policy import is_personal_document
from .history_markdown import (
    find_history_document_author_occurrence,
)

_WHITESPACE_RE = re.compile(r"\s+")


def evidence_script_names(event_window: L2EventWindow) -> tuple[str, ...]:
    """Return the letter scripts present in the current eligible evidence."""

    scripts: set[str] = set()
    for _, content, _ in _eligible_evidence_sources(event_window):
        scripts.update(_letter_scripts(content))
    return tuple(sorted(scripts))


def normalize_phase1_entity_contract(
    payload: dict[str, object],
    event_window: L2EventWindow,
) -> list[str]:
    """Ground entity surfaces and aliases, repairing translated canonical names."""

    raw_entities = payload.get("entities")
    if not isinstance(raw_entities, list):
        return []

    eligible_sources = _eligible_evidence_sources(event_window)
    chat = any(event.source == "chat" for event in event_window.events)
    normalizations: list[str] = []
    kept_entities: list[dict[str, object]] = []
    name_replacements: dict[tuple[str, str], set[str]] = {}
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
        if surface is None or not _is_grounded_surface(surface, eligible_sources):
            rejected_count += 1
            normalizations.append(
                f"entities[{index}]: dropped candidate (missing exact current evidence)"
            )
            continue

        entity_type = _non_empty_text(entity.get("entity_type")) or ""
        raw_normalized_name = _non_empty_text(entity.get("normalized_name"))
        normalized_name = raw_normalized_name or surface
        if chat and normalize_entity_type(entity_type) == "person":
            # An unreviewed alternate name must not become a claim reference.
            entity["normalized_name"] = surface
            entity["alias_signals"] = []
        elif raw_normalized_name is None or _loses_source_script(surface, normalized_name):
            if raw_normalized_name and _canonical_text(raw_normalized_name) != _canonical_text(
                surface
            ):
                replacement_key = (
                    entity_type.casefold(),
                    _canonical_text(raw_normalized_name),
                )
                name_replacements.setdefault(replacement_key, set()).add(surface)
            entity["normalized_name"] = surface
            repaired_name_count += 1
            normalizations.append(
                f"entities[{index}].normalized_name: restored current evidence surface"
            )
        else:
            entity["normalized_name"] = normalized_name

        if entity.get("referent_kind") != "entity":
            rejected_count += 1
            rejected_non_entity_count += 1
            normalizations.append(f"entities[{index}]: dropped candidate (non-entity or unknown referent)")
            continue
        if not valid_entity_name(surface) or not valid_entity_name(str(entity["normalized_name"])):
            rejected_count += 1
            normalizations.append(f"entities[{index}]: dropped candidate (invalid name shape)")
            continue

        aliases = entity.get("alias_signals")
        grounded_aliases: list[str] = []
        seen_aliases: set[str] = {
            _canonical_text(surface),
            _canonical_text(entity["normalized_name"]),
        }
        if isinstance(aliases, list):
            for alias in aliases:
                alias_text = _non_empty_text(alias)
                if alias_text is None:
                    continue
                alias_key = _canonical_text(alias_text)
                if alias_key in seen_aliases:
                    continue
                if not _is_grounded_surface(alias_text, eligible_sources):
                    dropped_alias_count += 1
                    continue
                seen_aliases.add(alias_key)
                grounded_aliases.append(alias_text)
        entity["surface"] = surface
        entity["alias_signals"] = grounded_aliases
        kept_entities.append(entity)

    payload["entities"] = kept_entities
    rewritten_claim_ref_count = _rewrite_claim_entity_refs(payload, name_replacements)
    diagnostics = payload.get("diagnostics")
    if not isinstance(diagnostics, dict):
        diagnostics = {}
        payload["diagnostics"] = diagnostics
    for key in (
        "rejected_entity_count",
        "repaired_entity_name_count",
        "dropped_entity_alias_count",
        "rewritten_claim_entity_ref_count",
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
    if rewritten_claim_ref_count:
        diagnostics["rewritten_claim_entity_ref_count"] = rewritten_claim_ref_count
        normalizations.append(
            f"fact_claims: restored {rewritten_claim_ref_count} translated entity references"
        )
    return normalizations


def _eligible_evidence_sources(
    event_window: L2EventWindow,
) -> list[tuple[L2BatchEvent | None, str, bool]]:
    sources: list[tuple[L2BatchEvent | None, str, bool]] = []
    for event in event_window.events:
        if str(event.author_type or "").strip().casefold() == "assistant":
            continue
        requires_authored_prose = (
            str(event.author_type or "").strip().casefold() == "user"
            or is_personal_document(source=event.source, event_type=event.event_type)
        )
        sources.append((event, event.content, requires_authored_prose))
    return sources


def _is_grounded_surface(
    surface: str,
    eligible_sources: Iterable[tuple[L2BatchEvent | None, str, bool]],
) -> bool:
    canonical_surface = _canonical_text(surface)
    if not canonical_surface:
        return False
    for _, content, requires_authored_prose in eligible_sources:
        if requires_authored_prose:
            if find_history_document_author_occurrence(content, surface) is not None:
                return True
            continue
        if canonical_surface in _canonical_text(content):
            return True
    return False


def _loses_source_script(surface: str, normalized_name: str) -> bool:
    source_scripts = _letter_scripts(surface)
    normalized_scripts = _letter_scripts(normalized_name)
    return bool(source_scripts and not source_scripts.issubset(normalized_scripts))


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


def _rewrite_claim_entity_refs(
    payload: dict[str, object],
    replacements: dict[tuple[str, str], set[str]],
) -> int:
    raw_claims = payload.get("fact_claims")
    if not replacements or not isinstance(raw_claims, list):
        return 0
    rewritten_count = 0
    for claim in raw_claims:
        if not isinstance(claim, dict):
            continue
        for ref_field, type_field in (
            ("subject_ref", "subject_type"),
            ("object_ref", "object_type"),
        ):
            ref = _non_empty_text(claim.get(ref_field))
            ref_type = _non_empty_text(claim.get(type_field))
            if ref is None or ref_type is None:
                continue
            candidates = replacements.get((ref_type.casefold(), _canonical_text(ref)))
            if candidates is None or len(candidates) != 1:
                continue
            claim[ref_field] = next(iter(candidates))
            rewritten_count += 1
    return rewritten_count


def _canonical_text(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return _WHITESPACE_RE.sub(" ", text).strip()


def _non_empty_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


__all__ = [
    "evidence_script_names",
    "normalize_phase1_entity_contract",
]
