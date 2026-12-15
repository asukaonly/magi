"""Declarative recall hints validated before a source output crosses the worker boundary."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SourceRecall:
    """Optional per-observation hints, resolved from structured data at ingestion.

    Fields reference top-level provenance keys only. Identity components are
    hashed separately from text and scoped by the host. Index controls only
    the auxiliary terms. Retention remains a SourceMemoryPolicy request.
    """

    detail_fields: tuple[str, ...] = ()
    include_title: bool = False
    index: str = "hybrid"
    object_kind: str = "object"
    object_fields: tuple[str, ...] = ()
    namespace: str = ""
    scope_field: str = ""
    relation: str = "standard"
    label_zh: str = ""
    label_en: str = ""
    fold_label: str = ""
    fold_field: str = ""
    duration_field: str = ""

    def __post_init__(self) -> None:
        for name, limit in (("detail_fields", 8), ("object_fields", 4)):
            fields = getattr(self, name)
            if (not isinstance(fields, (list, tuple)) or len(fields) > limit
                    or not all(isinstance(key, str) and key for key in fields)):
                raise ValueError(f"Invalid source recall {name}")
            object.__setattr__(self, name, tuple(fields))
        for key in (*self.detail_fields, *self.object_fields, self.scope_field,
                    self.fold_field, self.duration_field):
            if not isinstance(key, str) or (key and (
                len(key) > 64 or not key.isascii() or not key.isidentifier() or key.startswith("_")
            )):
                raise ValueError("Invalid source recall field")
        for label in (self.namespace, self.label_zh, self.label_en, self.fold_label):
            if not isinstance(label, str) or len(label) > 64:
                raise ValueError("Invalid source recall label")
        if type(self.include_title) is not bool or self.index not in ("hybrid", "lexical"):
            raise ValueError("Invalid source recall indexing hint")
        if self.object_kind not in ("object", "url", "track", "github"):
            raise ValueError("Invalid source recall object kind")
        if self.relation not in ("standard", "distinct", "page", "landing", "reading"):
            raise ValueError("Invalid source recall relation")
        if self.duration_field and not self.fold_field:
            raise ValueError("A duration requires a grouping field")
