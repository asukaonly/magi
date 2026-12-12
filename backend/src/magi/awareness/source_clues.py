"""Project a bounded set of authorized source details for recall."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from ..memory.privacy_filter import redact_cloud_egress_text

# Only named public-facing fields can enrich the short narration. In particular,
# text blocks can contain paths, full diffs, note bodies, URLs and diagnostics.
_FIELDS = {
    "git_activity": ("repo_name", "representative_messages"),
    "system_media": ("title", "artist", "album", "app_name"),
    "netease_music": ("track_name", "artist_name", "album_name", "track_alias"),
    "chrome_history": ("domain",),
    "calendar": ("title", "location"),
    "photo_library": ("camera_model", "camera_make"),
    "photo_library_directory": ("camera_model", "camera_make"),
    "apple_photos": ("camera_model", "camera_make"),
}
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
    source_type: str, provenance: Mapping[str, Any], *, blocks: Iterable[tuple[str, Any]] = (),
    title: str = "", body: str = "",
) -> list[str]:
    """Keep up to eight short details with a shared 512-character budget."""
    values = []
    for key in _FIELDS.get(source_type, ()):
        if key == "representative_messages" and provenance.get("sensitive_redacted"):
            continue
        value = provenance.get(key)
        values.extend(value[:5] if isinstance(value, list) else [value])
    if source_type in _FIELDS:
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
