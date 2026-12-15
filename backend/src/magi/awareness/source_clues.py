"""Project a bounded set of authorized source details for recall."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from magi_plugin_sdk.sources import SourceRecall

from ..memory.privacy_filter import redact_cloud_egress_text

_UNSAFE = re.compile(
    r"(?:[/\\]|\bwww\.|[?&][^\s=]{1,64}=|[\x00-\x1f]|\S+@\S+|^(?:diff |@@|\+\+\+|---)|"
    r"\b(?:secret|token|passw(?:or)?d|api[_-]?key|authorization)\s*[:=])", re.I,
)
_GENERIC = frozenset({"fix", "update", "merge", "chore", "wip", "fixes", "updates"})


def _safe_value(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    first = raw[:512].split("\n", 1)[0].strip()
    if not first or _UNSAFE.search(first) or redact_cloud_egress_text(first)[1]:
        return ""
    return " ".join(first.split())[:160].strip()


def source_clues(
    fields: tuple[str, ...], provenance: Mapping[str, Any], *, blocks: Iterable[tuple[str, Any]] = (),
    title: str | None = None, body: str = "",
) -> list[str]:
    """Keep up to eight short details with a shared 512-character budget."""
    values: list[object] = []
    if provenance.get("sensitive_redacted"):
        return []
    for key in fields:
        value = provenance.get(key)
        values.extend(value[:5] if isinstance(value, list) else [value])
    values.append(title)
    for kind, value in blocks:
        if kind == "retrieval_term":
            values.append(value)
            if len(values) >= 24:
                break
    return bounded_terms(values, body=body, exclude_generic=True)


def bounded_terms(values: Iterable[object], *, body: str = "", exclude_generic: bool = False) -> list[str]:
    """Bound tags and evidence independently so producer tags cannot starve the evidence."""
    remaining = 512
    seen: set[str] = set()
    result: list[str] = []
    existing = body.casefold()
    for raw in values:
        term = _safe_value(raw)
        key = term.casefold()
        if not term or key in seen or key in existing or (exclude_generic and key in _GENERIC):
            continue
        if len(term) > remaining:
            continue
        seen.add(key)
        result.append(term)
        remaining -= len(term)
        if len(result) >= 8 or not remaining:
            break
    return result


def _digest_fields(namespace: str, fields: tuple[str, ...], data: Mapping[str, Any]) -> str:
    """Never manufacture an identity from a partial key or clipped identifier."""
    if not fields:
        return ""
    parts = [namespace]
    for field in fields:
        raw = data.get(field)
        if type(raw) not in (str, int) or not raw:
            return ""
        value = str(raw).strip()
        if not value or len(value) > 8192:
            return ""
        parts.append(value)
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()


def recall_metadata(
    hint: SourceRecall, provenance: Mapping[str, Any], *, title: str | None,
) -> dict[str, Any]:
    """Freeze bounded search and aggregation hints without copying raw identifiers."""
    if not isinstance(hint, SourceRecall):
        raise ValueError("Invalid source recall declaration")
    result: dict[str, Any] = {}
    if hint.index == "lexical":
        result["index"] = hint.index
    if provenance.get("sensitive_redacted"):
        return result
    for field in ("label_zh", "label_en"):
        if label := _safe_value(getattr(hint, field)):
            result[field] = label
    if hint.relation != "standard":
        result["relation"] = hint.relation
    scope = _digest_fields("", (hint.scope_field,), provenance) if hint.scope_field else ""
    if scope:
        result["scope"] = scope
    if scope or (not hint.scope_field and hint.object_kind != "url"):
        if key := _digest_fields(hint.namespace, hint.object_fields, provenance):
            result.update(kind=hint.object_kind, key=key)
    if label := _safe_value(hint.fold_label):
        value = _safe_value(provenance.get(hint.fold_field) if hint.fold_field else title)
        duration = provenance.get(hint.duration_field)
        if value and not hint.duration_field:
            result["fold"] = {"label": label, "value": value}
        elif value and type(duration) is int and 0 < duration <= 86400:
            result["fold"] = {"label": label, "value": value, "seconds": duration}
    return result
