"""Bind a proposed literal to one current, attributed original.

This boundary is deliberately narrower than answer support. A record that
helps explain an answer need not prove the value of an action parameter.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
from typing import Any

from .answer_support import FactLimit, original_sentences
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

    def requested_by(self, question: str) -> bool:
        """Require the full requested subject and property, including qualifiers."""
        subject = re.escape(self.subject)
        field = re.escape(self.attribute)
        if re.search(r"[\u3400-\u9fff]", question):
            if self.subject:
                key = rf"(?:我?(?:给|为|在|替))?{subject}(?:的|[选定留填写用报]的|(?:选择|选定|登记|填写)的)?"
            else:
                key = r"我的"
            return bool(re.fullmatch(
                r"(?:(?:请问|还记得|之前|以前|原来|上次|上回|当时|我(?:之前|上次)?(?:说|提到|告诉你)(?:过)?的)\s*)*"
                + key + rf"(?:当前|有效|现在|最新)?的?{field}(?:到底|现在|原来)?是?(?:什么|哪[个位种]|多少|谁|几号)[呢吗]?",
                question,
            ))
        if self.subject:
            suffix = rf"(?: (?:did I (?:choose|select|pick|use|register)|I (?:chose|selected)))? (?:for|at|of) {subject}"
        else:
            suffix = ""
        return bool(re.fullmatch(
            rf"(?:what|which|who)(?: (?:is|was|were|are))?(?: my| the)?(?: current| valid| original)? {field}{suffix}",
            question, re.I,
        ))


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
_UNCERTAIN = re.compile(
    r"不确定|未确认|不肯定|可能|或者|或许|大概|好像|估计|猜|如果|暂定|作废|失效|取消|撤[回销]|过期|更正|不是|已改|改为|改成|"
    r"\b(?:maybe|possibly|probably|perhaps|might|may (?:be|have)|guess(?:ed)?|not|unsure|uncertain|if|"
    r"tentative|revoked|expired|invalid|withdrawn|cancelled|canceled|superseded|replaced|corrected|instead|no longer|or)\b",
    re.I,
)


def _claims(
    page: ReleasedPage, row: Mapping[str, Any], question: str,
) -> Iterable[VerifiedLiteral]:
    ref, statement = row["memory_ref"], row["statement"]
    for start, stop in original_sentences(statement):
        sentence = statement[start:stop].rstrip("。.")
        for pattern in _DECLARATIONS:
            match = pattern.fullmatch(sentence)
            if not match:
                continue
            subject = (match["subject"] or "").strip()
            key = _Property("" if subject == "我" else subject, match["field"].strip())
            value = match["value"].strip()
            if value and key.requested_by(question):
                offset = start + match.start("value") + len(match["value"]) - len(match["value"].lstrip())
                yield VerifiedLiteral(
                    page.evidence_id, ref, record_key(row), key.subject, key.attribute,
                    offset, offset + len(value), value,
                )


def _current_owner_record(row: Mapping[str, Any]) -> bool:
    return (
        row.get("source") == "chat" and row.get("source_layer") == "L1"
        and row.get("kind") == "event" and row.get("author_type") == "user"
        and row.get("status") == "active" and row.get("correction_status") in (None, "current", "uncorrected")
        and row.get("evidence_semantics") not in ("historical_record", "archive_lead")
        and intact_original(row)
    )


def verify_literal(request: str, pages: Iterable[ReleasedPage]) -> VerifiedLiteral | None:
    """Check one requested property across pages before comparing any proposed value."""
    questions = re.split(r"[?？]+", request)
    if len(questions) > 2:
        return None
    question = questions[0].strip()
    # A verification command may name the property without a separate question.
    if zh := re.match(
        r"(?:请|先|帮我|从(?:我的)?(?:记录|记忆)中?)*(?:核实|核对|查证)(?:一下)?"
        r"([^，,。；;\n]+?)(?:后|再|然后|，|,)", question,
    ):
        question = zh[1] + "是什么"
    elif en := re.match(
        r"(?:please )?(?:check|verify|confirm) (my [^.,;!?]+?) (?:and|before|then)\b", question, re.I,
    ):
        question = "what is " + en[1]
    claims: dict[str, VerifiedLiteral] = {}
    originals: dict[str, str] = {}
    versions: dict[str, str] = {}
    for page in pages:
        recall = page.recall
        if recall.get("status") != "found" or recall.get("fact_limit") == FactLimit.CONFLICT:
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
            originals[ref] = statement
            for claim in _claims(page, row, question):
                if (
                    not _current_owner_record(row) or claim.version not in page.versions
                    or _UNCERTAIN.search(statement)
                ):
                    return None
                if review and not any(
                    fact["memory_ref"] == ref and fact.get("support") == "direct" and not fact["limitation"]
                    and fact.get("value") == claim.value for fact in review.facts
                ):
                    return None
                claims[claim.value] = claim
    if len(claims) != 1:
        return None
    result = next(iter(claims.values()))
    if any(
        _UNCERTAIN.search(text) and (result.value in text or (
            result.subject in text and result.attribute in text
        )) for text in originals.values()
    ):
        return None
    return result
