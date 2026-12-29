"""Bind a single field in the owner's question or imperative, independently of its value."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

from magi.events.record_access import OWNER_RECORDS_EN


_ZH_QUESTION = re.compile(
    r"(?:(?:请问|还记得|之前|以前|原来|上次|上回|当时|我(?:之前|上次)?(?:说|提到|告诉你)(?:过)?的)\s*)*"
    r"(?P<key>[^，,。；;\n]+?)(?:到底|现在|原来)?是?(?:什么|哪[个位种]|多少|谁|几号)[呢吗]?"
)
_EN_QUESTION = re.compile(
    r"(?:what|which|who)(?: (?:is|was|were|are))?(?: my| the)? (?P<key>[^,;!?\n]+)", re.I,
)
_ZH_COMMAND = re.compile(
    r"(?:请|先|帮我)*(?:(?:从(?:我的)?(?:记录|记忆)中?|查(?:一下)?(?:我的)?(?:记录|记忆)[，,]\s*))?"
    r"(?:核实|核对|查证)(?:一下)?(?P<key>[^，,。；;\n]+?)(?:后|再|然后|，|,)"
)
_EN_COMMAND = re.compile(
    rf"(?:please )?(?:(?:read|check|search) {OWNER_RECORDS_EN} for (?:my |the )?|(?:check|verify|confirm) my )"
    r"(?P<key>[^.,;!?\n]+) (?:and|before|then)\b", re.I,
)


@dataclass(frozen=True, slots=True)
class RequestedProperty:
    """A phrase that must identify one subject and attribute among the released originals."""

    phrase: str
    language: Literal["zh", "en"]

    def matches(self, subject: str, attribute: str) -> bool:
        entity, field = re.escape(subject), re.escape(attribute)
        if self.language == "zh":
            if subject:
                prefix = rf"(?:我?(?:给|为|在|替))?{entity}(?:的|[选定留填写用报]的|(?:选择|选定|登记|填写)的)?"
            else:
                prefix = r"我的"
            return bool(re.fullmatch(rf"{prefix}(?:当前|有效|现在|最新)?的?{field}", self.phrase))
        suffix = ""
        if subject:
            suffix = rf"(?: (?:did I (?:choose|select|pick|use|register)|I (?:chose|selected)))? (?:for|at|of) {entity}"
        return bool(re.fullmatch(rf"(?:(?:current|valid|original) )?{field}{suffix}", self.phrase, re.I))


def requested_property(instruction: str) -> RequestedProperty | None:
    """Leave ambiguous or incomplete references for clarification."""
    parts = re.split(r"[?？]+", instruction)
    if len(parts) > 2:
        return None
    clause = parts[0].strip()
    if zh := _ZH_QUESTION.fullmatch(clause) or _ZH_COMMAND.match(clause):
        return RequestedProperty(zh["key"].strip(), "zh")
    if en := _EN_QUESTION.fullmatch(clause) or _EN_COMMAND.match(clause):
        return RequestedProperty(en["key"].strip(), "en")
    return None
