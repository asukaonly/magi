"""Owner selections and registered identities for retained originals."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator


class RecordSource(BaseModel):
    """A user's selection of a specific source on one connection revision."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    connection_id: str = Field(min_length=1, max_length=256)
    source_name: str = Field(min_length=1, max_length=256)
    connection_revision: StrictInt = Field(ge=0)


@dataclass(frozen=True, slots=True)
class SavedSource:
    """A registered source resolved against its current connection settings."""

    identity: RecordSource
    local_id: str
    plugin_id: str
    query_allowed: bool


class RecordSelection(BaseModel):
    """A local archive selection with a half-open interval in Unix seconds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    include_chat: StrictBool
    sources: tuple[RecordSource, ...] = ()
    start: StrictInt | None = Field(default=None, ge=-62135596800, lt=253402300800)
    end: StrictInt | None = Field(default=None, gt=-62135596800, le=253402300800)

    @model_validator(mode="after")
    def validate_scope(self) -> RecordSelection:
        if not self.include_chat and not self.sources:
            raise ValueError("Choose at least one record source")
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("The record interval is empty")
        identities = {(item.connection_id, item.source_name) for item in self.sources}
        if len(identities) != len(self.sources) or any(
            not value.strip() or value.strip() != value for key in identities for value in key
        ):
            raise ValueError("Choose each source once using its exact identity")
        return self


SourceResolver = Callable[[RecordSource], str | None]


@dataclass(frozen=True, slots=True)
class RecordAccess:
    """Host-resolved source identities, distinct from the user's selection."""

    selection: RecordSelection
    targets: tuple[tuple[str, str], ...]

    @classmethod
    def resolve(cls, selection: RecordSelection, resolver: SourceResolver | None) -> RecordAccess:
        """A missing connection can only narrow a turn, never select a replacement."""
        targets = tuple(
            (item.connection_id, local_id) for item in selection.sources
            if resolver is not None and (local_id := resolver(item))
        )
        return cls(selection, targets)

    @property
    def partition(self) -> tuple[str, tuple[tuple[str, str], ...]]:
        return self.selection.model_dump_json(), self.targets

    def allows(self, *, chat: bool, metadata: Mapping[str, Any], timestamp: Any) -> bool:
        """Require the original's own source and time, independently of rank and query terms."""
        source = (metadata.get("source_connection_id"), metadata.get("source_id"))
        if not (self.selection.include_chat if chat else source in self.targets):
            return False
        start, end = self.selection.start, self.selection.end
        if start is None and end is None:
            return True
        return bool(
            type(timestamp) in (int, float) and math.isfinite(timestamp)
            and (start is None or timestamp >= start) and (end is None or timestamp < end)
        )
