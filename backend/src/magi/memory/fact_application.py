"""Verify a reviewed literal at the point of use, without interpreting prose."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .evidence.released import intact_original, record_key
from .fact_delivery import delivered_fact_guidance
from .fact_literals import literal_span


@dataclass(frozen=True, slots=True)
class ReleasedPage:
    evidence_id: str
    recall: dict[str, Any]
    versions: tuple[str, ...]

    def contains_excerpt(self, text: str) -> bool:
        """A verbatim excerpt of a released original is not new composition."""
        return any(
            isinstance(row, dict) and isinstance(row.get("statement"), str)
            and record_key(row) in self.versions and text in row["statement"]
            for row in self.recall.get("findings") or ()
        )


@dataclass(frozen=True, slots=True)
class VerifiedLiteral:
    """Exact evidence for a proposed parameter. Permission is a separate decision."""

    evidence_id: str
    memory_ref: str
    version: str
    quote: str
    start: int
    end: int
    value: str


def _owner_record(row: Mapping[str, Any]) -> bool:
    attribution = row.get("attribution")
    return (
        (attribution is None or (
            isinstance(attribution, dict) and attribution.get("role") == "owner"
            and attribution.get("basis") == "utterance"
        ))
        and row.get("source") == "chat" and row.get("source_layer") == "L1"
        and row.get("kind") == "event" and row.get("author_type") == "user"
        and row.get("status") == "active" and row.get("correction_status") in (None, "current", "uncorrected")
        and row.get("evidence_semantics") in (None, "historical_record")
        and intact_original(row)
    )


def _reviewed_value(page: ReleasedPage) -> tuple[dict[str, Any], str, str] | None:
    recall = page.recall
    pagination = recall.get("pagination") or {}
    coverage = recall.get("coverage") or {}
    archive = coverage.get("archive_coverage") or {}
    if (
        recall.get("fact_limit") or pagination.get("offset") or pagination.get("next_offset") is not None
        or pagination.get("next_archive_cursor") or coverage.get("reason")
        or (archive and archive.get("status") != "complete")
    ):
        return None
    findings = [row for row in recall.get("findings") or () if isinstance(row, dict)]
    review = delivered_fact_guidance(recall, findings)
    if not review or review.strategy != "answer" or not review.usable:
        return None
    fact, = review.facts
    ref, value = fact["memory_ref"], fact["value"]
    row = next(row for row in findings if row.get("memory_ref") == ref)
    statement = row.get("statement")
    if not isinstance(statement, str) or record_key(row) not in page.versions or not _owner_record(row):
        return None
    span = literal_span(statement, value, "text")
    if span is None or statement[span[0]:span[1]] != fact["quote"]:
        return None
    return row, value, fact["quote"]


def verified_literal(pages: Iterable[ReleasedPage]) -> VerifiedLiteral | None:
    """Do not combine partial reviews or ignore a competing release in this revision."""
    selected = None
    binding = None
    for page in pages:
        if not page.recall.get("findings") and page.recall.get("status") == "not_found":
            continue
        reviewed = _reviewed_value(page)
        if not reviewed:
            return None
        row, value, quote = reviewed
        # Search mode changes the permitted use of the same underlying original.
        identity = (record_key({**row, "evidence_semantics": None}), value)
        if binding and binding != identity:
            return None
        binding = identity
        if row.get("evidence_semantics") == "historical_record":
            continue
        start = row["statement"].index(value)
        selected = VerifiedLiteral(
            page.evidence_id, row["memory_ref"], record_key(row), quote, start, start + len(value), value,
        )
    return selected
