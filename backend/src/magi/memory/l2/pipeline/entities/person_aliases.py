"""Event-local identity evidence for explicitly introduced personal nicknames."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .....events.events import EventTypes
from ....event_contracts import MemoryEvent
from ...claim_text import grounded_reference_surface
from ...entity_names import valid_entity_name
from ...models import L2BatchEvent, L2Phase1Result
from ...phase1_models import L2AssertionMode, L2EntityReferentKind, PersonAliasDeclaration
from ..history_markdown import find_history_document_author_occurrence
from ..text_matching import find_canonical_occurrence


# Recover split person candidates only at a direct naming clause. Its antecedent
# must already be grounded in the same event; relationship labels are irrelevant.
_NAMING = re.compile(
    r"[，,。]\s*(?:(?:平时|平常|通常)?我(?:平时|平常|通常)?(?:也|都)?(?:叫|喊|称呼)[他她]"
    r"|[他她]的(?:昵称|外号|绰号)(?:也)?(?:是|叫))"
    r"[“「\"]?(?P<alias>[\w·-]+)[”」\"]?(?=\s*[,，。.!！]|\s*$)"
)


def _recover_split_declaration(
    event: MemoryEvent | L2BatchEvent,
    result: L2Phase1Result,
) -> PersonAliasDeclaration | None:
    text = event.content.strip()
    clause = _NAMING.search(text)
    if not clause:
        return None
    antecedent = text[: clause.start()]
    if re.search(r"[,，。！？?!：:\"“”「」\n]", antecedent):
        return None
    people = [
        entity
        for entity in result.entities
        if entity.entity_type == "person"
        and entity.specificity == "concrete"
        and entity.referent_kind is L2EntityReferentKind.ENTITY
    ]
    # Exact surfaces, not model-proposed IDs or remembered normalized names.
    names = {person.surface for person in people if person.surface and person.surface in antecedent}
    if len(names) != 1:
        return None
    name = names.pop()
    alias = clause["alias"]
    if name == alias or not any(
        alias in (person.surface, *person.alias_signals) for person in people
    ):
        return None
    if not isinstance(event, L2BatchEvent):
        return None
    start = len(event.content) - len(event.content.lstrip())
    if not any(
        claim.assertion_mode is L2AssertionMode.ASSERTED
        and claim.polarity == "positive"
        and event.event_id in claim.supporting_event_ids
        and claim.object_type == "person"
        and grounded_reference_surface(claim, result, role="object") == name
        and claim.evidence_span is not None
        and claim.evidence_span.start == start
        and claim.evidence_span.end >= start + len(antecedent.rstrip())
        and claim.evidence_span.locate(event, claim.evidence_text) is not None
        for claim in result.fact_claims
    ):
        return None
    evidence = text[: clause.end()]
    return PersonAliasDeclaration(event.event_id, name, alias, evidence)


def personal_alias_declarations(
    events: Sequence[MemoryEvent | L2BatchEvent],
    result: L2Phase1Result,
) -> list[tuple[PersonAliasDeclaration, int]]:
    """Ground each naming statement and its canonical-name offset in user prose."""
    declarations: list[tuple[PersonAliasDeclaration, int]] = []
    for event in events:
        if (
            event.source != "chat"
            or event.author_type != "user"
            or event.event_type != EventTypes.USER_MESSAGE
        ):
            continue
        proposals = [
            item for item in result.person_alias_declarations if item.event_id == event.event_id
        ]
        if not proposals:
            recovered = _recover_split_declaration(event, result)
            if recovered is not None:
                proposals = [recovered]
        for item in proposals:
            if (
                item.name == item.alias
                or not valid_entity_name(item.name)
                or not valid_entity_name(item.alias)
                or item.name not in item.evidence_text
                or item.alias not in item.evidence_text
            ):
                continue
            quote = find_history_document_author_occurrence(event.content, item.evidence_text)
            if quote is None:
                continue
            name = find_canonical_occurrence(
                event.content[quote[0] : quote[1]], item.name, base_offset=quote[0]
            )
            if name is not None and (item, name[0]) not in declarations:
                declarations.append((item, name[0]))
    return declarations


def explicitly_selected_person(source: str, surface: str, owners: dict[str, str]) -> set[str]:
    """Recognize a direct current-turn clarification linking both exact labels."""
    selected = set()
    for identity, name in owners.items():
        alias_pattern, name_pattern = re.escape(surface), re.escape(name)
        pattern = (
            rf"^\s*(?:(?:我说的|我指的|这里的)?{alias_pattern}(?:指的是|说的是|就是){name_pattern}"
            rf"|(?:by\s+){alias_pattern}\s*,?\s*I mean\s+{name_pattern})"
            r"(?=\s*(?:[。.!！,，]|$))"
        )
        match = re.match(pattern, source, flags=re.IGNORECASE)
        if match and find_history_document_author_occurrence(source, match[0].strip()) is not None:
            selected.add(identity)
    return selected
