"""Resolve exact personal references in a chat turn against attributable introductions."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
import logging
from typing import Any, TypedDict

from ..events.events import EventTypes
from .archives.models import ArchivedL1Evidence
from .context_scope.identity import alias_is_mentioned, alias_occurrences, normalize_alias
from .evidence import EvidenceClass, L1RetrievalScope
from .hybrid_retrieval.models import RetrievalQuery
from .l2.pipeline.history_markdown import HistoryDocumentSpanKind, classify_history_document_spans
from .l2.pipeline.text_matching import find_canonical_occurrence
from .privacy_filter import (
    is_active_chat_llm_local,
    redact_cloud_egress_text,
    resolve_privacy_filter_settings,
)
from .recall_events import govern_recall_events, recall_event_filter
from .use_context import current_use

logger = logging.getLogger(__name__)
_SCOPE = L1RetrievalScope.FACT_AUTHORITATIVE.label
_MAX_SOURCE_ROWS = 400
_MAX_QUOTE = 160
_MAX_PROMPT_CANDIDATES = 8


class PersonReferenceEvidence(TypedDict):
    event_id: str
    content: str


class PersonCandidate(TypedDict):
    entity_id: str
    canonical_name: str
    evidence: list[PersonReferenceEvidence]


class PersonReference(TypedDict):
    surface: str
    candidates: list[PersonCandidate]


def unqualified_homonyms(text: str, groups: list[PersonReference]) -> Iterator[PersonReference]:
    """Every use of a shared name needs a unique, more specific published name."""
    folded = normalize_alias(text)
    for group in groups:
        candidates = group["candidates"]
        if len(candidates) < 2:
            continue
        surface = normalize_alias(group["surface"])
        specific = [
            (begin, end, item["entity_id"])
            for item in candidates
            if len(name := normalize_alias(item["canonical_name"])) > len(surface)
            for begin, end in alias_occurrences(folded, name)
        ]
        for left, right in alias_occurrences(folded, surface):
            matches = {key for start, stop, key in specific if start <= left and right <= stop}
            if len(matches) != 1:
                yield group
                break


@dataclass(frozen=True, slots=True)
class PersonCheck:
    """Only a complete check may establish that no clarification is needed."""

    complete: bool
    ambiguous_introductions: frozenset[str] = frozenset()


async def check_person_references(
    memory: Any, request: RetrievalQuery, mode: str | None,
) -> PersonCheck:
    """Find scoped introductions before a verifier can narrow a shared name to one hit."""
    if (not current_use() or not request.user_id or not request.for_finding_projection
            or request.include_conversation or request.read_event_id
            or mode not in {"exact_fact", "current_state"}):
        return PersonCheck(complete=True)
    text = request.exclude_user_text or request.query
    references = await _scoped_references(memory, replace(request, query=text))
    if references is None:
        return PersonCheck(complete=False)
    return PersonCheck(complete=True, ambiguous_introductions=frozenset(
        row["event_id"]
        for group in unqualified_homonyms(text, references)
        for candidate in group["candidates"]
        for row in candidate["evidence"]
    ))


def _introduction_excerpt(content: str, surface: str, name: str, *, cloud: bool) -> str:
    """Keep both names in the same short, attributable passage."""
    for span in classify_history_document_spans(content):
        if span.kind is not HistoryDocumentSpanKind.AUTHOR_PROSE:
            continue
        prose = content[span.start : span.end]
        for line in prose.splitlines():
            folded = line.casefold()
            if not alias_is_mentioned(folded, surface.casefold()) or not alias_is_mentioned(
                folded, name.casefold()
            ):
                continue
            if cloud:
                line = redact_cloud_egress_text(line)[0]
            if len(line) <= _MAX_QUOTE:
                return line.strip()
            name_span = find_canonical_occurrence(line, name)
            alias_span = find_canonical_occurrence(line, surface)
            if name_span is None or alias_span is None:
                continue
            first = min(name_span[0], alias_span[0])
            last = max(name_span[1], alias_span[1])
            if last - first <= _MAX_QUOTE:
                start = max(0, first - (_MAX_QUOTE - (last - first)) // 2)
                return line[start : start + _MAX_QUOTE].strip()
    return ""


async def _visible_introductions(
    memory: Any, event_ids: list[str], request: RetrievalQuery
) -> dict[str, str]:
    accept = recall_event_filter(request, (_SCOPE,))
    rows: list[dict[str, Any]] = []
    for offset in range(0, len(event_ids), 100):
        batch = event_ids[offset : offset + 100]
        active = await memory.l1.fetch_events(batch)
        rows.extend(row for row in active if accept(row))
        missing = set(batch).difference(row["event_id"] for row in active)
        archives = getattr(memory, "archives", None)
        if missing and archives is not None:
            result = await archives.search(
                event_ids=tuple(missing), layer="l1", limit=len(missing), accept_l1=accept
            )
            if result.partial:
                raise RuntimeError("Person reference archive lookup incomplete")
            rows.extend(item.event for item in result.items if isinstance(item, ArchivedL1Evidence))
    allowed = await govern_recall_events(
        memory, rows, request, time_range=request.time_range, historical=False, require_complete=True,
    )
    return {
        event["event_id"]: str(event.get("content") or "")
        for event in allowed
        if event.get("event_type") == EventTypes.USER_MESSAGE
        and event.get("evidence_class") == EvidenceClass.USER_SELF_REPORT.label
    }


async def resolve_person_references(memory: Any, request: RetrievalQuery) -> list[PersonReference]:
    """Fit whole name groups in the prompt. Never display a partial identity set."""
    remaining = _MAX_PROMPT_CANDIDATES
    prompt = []
    for group in await _scoped_references(memory, request) or ():
        count = len(group["candidates"])
        if count <= remaining:
            prompt.append(group)
            remaining -= count
    return prompt


async def _scoped_references(memory: Any, request: RetrievalQuery) -> list[PersonReference] | None:
    """Return the governed candidate sets. None means the decision is incomplete."""
    user_id, text = request.user_id, request.query
    if request.source_filters and "chat" not in request.source_filters:
        return []
    use = current_use()
    if use and (not use.permits_private(user_id) or (use.records and not use.records.selection.include_chat)):
        return []
    catalog = getattr(memory, "l2_entity_catalog", None)
    if not user_id or not text.strip() or catalog is None or getattr(memory, "l1", None) is None:
        return []
    try:
        async with memory.memory_operation_guard():
            sources = await catalog.person_reference_sources(text, limit=_MAX_SOURCE_ROWS + 1)
            if len(sources) > _MAX_SOURCE_ROWS or memory.memory_clear_in_progress():
                return None
            folded = text.casefold()
            sources = [
                row for row in sources if alias_is_mentioned(folded, row["surface"].casefold())
            ]
            if not sources:
                return []
            local = is_active_chat_llm_local() and request.is_local_llm is not False
            request = replace(request, source_filters=["chat"], is_local_llm=local)
            originals = await _visible_introductions(
                memory, list(dict.fromkeys(r["event_id"] for r in sources)), request
            )
            privacy = resolve_privacy_filter_settings()
            cloud = not local and privacy.enabled and privacy.redact_cloud_egress
            groups: dict[str, dict[str, PersonCandidate]] = {}
            labels: dict[str, str] = {}
            for row in sources:
                name, surface, entity_id = row["canonical_name"], row["surface"], row["entity_id"]
                key = surface.casefold()
                if entity_id in groups.get(key, {}):
                    continue
                content = originals.get(row["event_id"])
                if not content:
                    continue
                excerpt = _introduction_excerpt(content, surface, name, cloud=cloud)
                if not excerpt:
                    continue
                if cloud and (
                    redact_cloud_egress_text(surface)[1] or redact_cloud_egress_text(name)[1]
                ):
                    continue
                labels.setdefault(key, surface)
                groups.setdefault(key, {})[entity_id] = PersonCandidate(
                    entity_id=entity_id,
                    canonical_name=name,
                    evidence=[PersonReferenceEvidence(event_id=row["event_id"], content=excerpt)],
                )
            if memory.memory_clear_in_progress():
                return None
            return [
                PersonReference(surface=labels[key], candidates=list(people.values()))
                for key, people in groups.items()
            ]
    except Exception as exc:
        logger.warning("Person reference lookup unavailable (error_type=%s)", type(exc).__name__)
        return None
