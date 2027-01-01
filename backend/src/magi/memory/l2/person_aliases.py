"""Bind both labels of a proposed nickname to the same authored chat event."""

from __future__ import annotations

from dataclasses import dataclass

from .batch_models import L2BatchEvent
from .claim_spans import ClaimSpan, ClaimSpanIndex
from .entities.identity import normalized_entity_name
from .entity_names import valid_entity_name


@dataclass(frozen=True, slots=True)
class PersonAliasDeclaration:
    name: str
    alias: str
    name_span: ClaimSpan
    name_offset: int
    alias_span: ClaimSpan

    @property
    def event_id(self) -> str:
        return self.name_span.event_id

    @property
    def labels(self) -> tuple[tuple[ClaimSpan, str], tuple[ClaimSpan, str]]:
        return (self.name_span, self.name), (self.alias_span, self.alias)

    def locate(self, event: L2BatchEvent) -> int | None:
        """Recheck the bound snapshot before allocating a source-local identity."""
        if (self.name_span.locate(event, self.name_span.text) is None
                or self.alias_span.locate(event, self.alias_span.text) is None):
            return None
        return self.name_offset


def bind_person_aliases(rows: object, spans: ClaimSpanIndex) -> list[PersonAliasDeclaration]:
    """Resolve current sentence references without inferring an association from prose."""
    if not isinstance(rows, list):
        return []
    result = []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"name", "alias", "name_ref", "alias_ref"}:
            continue
        if not all(isinstance(value, str) for value in row.values()):
            continue
        name, alias = row["name"].strip(), row["alias"].strip()
        left, right = spans.by_ref.get(row["name_ref"]), spans.by_ref.get(row["alias_ref"])
        if (
            left is None or right is None or left.event_id != right.event_id
            or not left.provenance.authored_chat or left.provenance != right.provenance
            or not valid_entity_name(name) or not valid_entity_name(alias)
            or normalized_entity_name(name) == normalized_entity_name(alias)
            or name not in left.text or alias not in right.text
        ):
            continue
        offset = left.text.index(name)
        if left is right and offset + len(name) > left.text.rindex(alias):
            # A short form inside the full spelling is not a second mention.
            offset = left.text.find(name, left.text.index(alias) + len(alias))
            if offset < 0:
                continue
        declaration = PersonAliasDeclaration(name, alias, left, left.start + offset, right)
        if declaration not in result:
            result.append(declaration)
    return result
