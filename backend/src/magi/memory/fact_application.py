"""Bind a proposed literal to one current, attributed original.

This boundary is deliberately narrower than answer support. A record that
helps explain an answer need not prove the value of an action parameter.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
from typing import Any

from .answer_support import FactLimit, expresses_uncertainty, original_sentences
from .evidence.released import intact_original, record_key
from .fact_delivery import delivered_fact_guidance


@dataclass(frozen=True, slots=True)
class ReleasedPage:
    evidence_id: str
    recall: dict[str, Any]
    versions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class VerifiedLiteral:
    """A reference into a particular statement, never a replacement for authorization."""

    evidence_id: str
    memory_ref: str
    version: str
    subject: str
    attribute: str
    start: int
    end: int
    value: str


@dataclass(frozen=True, slots=True)
class _Property:
    subject: str
    attribute: str


# Match whole self-reports, never a quotation within a report. Keep the
# subject and attribute separate so a neighbor cannot donate either one.
_ZH_KEY = (
    r"(?:(?:我(?:为|给|替|在))?(?P<subject>[\w· -]+?)(?:的|[选定留填写用报]的|(?:选择|选定|登记|填写)的)|我的)"
    r"(?P<field>[\w· -]+?)"
)
_EN_KEY = r"(?P<field>[\w -]+?)(?: (?:for|of|at) (?P<subject>[\w .'-]+?))?"
_DECLARATIONS = (
    re.compile(rf"{_ZH_KEY}\s*(?:是|为|[:：=])\s*(?P<value>[^，,；;。！？\n]+)"),
    re.compile(rf"my {_EN_KEY}(?: (?:is|was|are|were)|\s*[:=])\s*(?P<value>[^,;!?\n]+)", re.I),
    re.compile(
        r"(?:for|at) (?P<subject>[\w .'-]+?)[, ]+my (?P<field>[\w -]+?)"
        r"(?: (?:is|was|are|were)|\s*[:=])\s*(?P<value>[^,;!?\n]+)", re.I,
    ),
)
_QUALIFIED = re.compile(
    r"未确认|不肯定|或者|或许|大概|好像|估计|猜|如果|暂定|作废|失效|撤[回销]|过期|更正|已改|改为|改成|"
    r"\b(?:possibly|probably|might|may (?:be|have)|guess(?:ed)?|uncertain|if|"
    r"tentative|revoked|expired|invalid|withdrawn|superseded|replaced|corrected|instead|no longer|or)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class _Assignment:
    key: _Property
    value: str
    offset: int


def _assignment(statement: str) -> _Assignment | None:
    """Only an entire standalone declaration can establish an actionable value."""
    sentences = original_sentences(statement)
    bounds = next(sentences, None)
    if not bounds or next(sentences, None) or expresses_uncertainty(statement) or _QUALIFIED.search(statement):
        return None
    start, stop = bounds
    sentence = statement[start:stop].rstrip("。.")
    for pattern in _DECLARATIONS:
        match = pattern.fullmatch(sentence)
        if not match:
            continue
        subject = (match["subject"] or "").strip()
        key = _Property("" if subject == "我" else subject, match["field"].strip())
        value = match["value"].strip()
        if value and key.attribute:
            offset = start + match.start("value") + len(match["value"]) - len(match["value"].lstrip())
            return _Assignment(key, value, offset)
    return None


def _mentions(text: str, literal: str) -> bool:
    if literal.isascii():
        return bool(re.search(r"(?<![a-zA-Z0-9_])" + re.escape(literal) + r"(?![a-zA-Z0-9_])", text, re.I))
    return literal.casefold() in text.casefold()


def _unresolved_reference(text: str, claim: VerifiedLiteral) -> bool:
    """Unparsed owner context about this value or property requires clarification."""
    return _mentions(text, claim.value) or (
        (not claim.subject or _mentions(text, claim.subject)) and _mentions(text, claim.attribute)
    )


def _current_owner_record(row: Mapping[str, Any]) -> bool:
    return (
        row.get("source") == "chat" and row.get("source_layer") == "L1"
        and row.get("kind") == "event" and row.get("author_type") == "user"
        and row.get("status") == "active" and row.get("correction_status") in (None, "current", "uncorrected")
        and row.get("evidence_semantics") not in ("historical_record", "archive_lead")
        and intact_original(row)
    )


def verify_literal(pages: Iterable[ReleasedPage], *, memory_ref: str) -> VerifiedLiteral | None:
    """Resolve the cited release and check its property for conflicts across pages."""
    selected: VerifiedLiteral | None = None
    claims: dict[_Property, set[str]] = {}
    unresolved: set[str] = set()
    versions: dict[str, str] = {}
    for page in pages:
        recall = page.recall
        if recall.get("status") != "found" or recall.get("fact_limit") not in (None, FactLimit.UNREVIEWED):
            return None
        if (recall.get("pagination") or {}).get("next_offset") is not None:
            return None
        findings = [row for row in recall.get("findings") or () if isinstance(row, dict)]
        delivered = [row for row in findings if record_key(row) in page.versions]
        review = delivered_fact_guidance(recall, delivered)
        if review and review.strategy != "answer":
            return None
        for row in findings:
            if row.get("author_type") != "user" or not isinstance(row.get("statement"), str):
                continue
            ref = row.get("memory_ref")
            if not isinstance(ref, str) or not ref:
                continue
            statement = row["statement"]
            version = record_key(row)
            if versions.setdefault(ref, version) != version:
                return None
            assignment = _assignment(statement)
            if assignment is None:
                unresolved.add(statement)
                continue
            key = assignment.key
            claims.setdefault(key, set()).add(assignment.value)
            if ref != memory_ref:
                continue
            if not _current_owner_record(row) or version not in page.versions:
                return None
            value = assignment.value
            if review and not any(
                fact["memory_ref"] == ref and fact.get("support") == "direct" and not fact["limitation"]
                and fact.get("value") == value for fact in review.facts
            ):
                return None
            selected = VerifiedLiteral(
                page.evidence_id, ref, version, key.subject, key.attribute,
                assignment.offset, assignment.offset + len(value), value,
            )
    if selected is None or len(claims[_Property(selected.subject, selected.attribute)]) != 1:
        return None
    if any(_unresolved_reference(text, selected) for text in unresolved):
        return None
    return selected
