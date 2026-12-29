"""Owner instructions that condition a proposed operation on a prior record."""

from __future__ import annotations

import re

from magi.events.literals import instruction_text
from magi.events.record_access import declines_record_lookup

_RECORD = re.compile(
    r"(?:查|从|核对|验证|参考)(?:阅|看|我的)?(?:以往|保存的|聊天|历史)?记录|记忆|历史记录|之前(?:说|选|提|给|告诉)|上次|上回|原值|之前的|以前的|核对记录|"
    r"\b(?:my (?:records?|history)|memor(?:y|ies)|previously|last time|original value|on file)\b", re.I,
)
_VERIFY = re.compile(
    r"(?:核对|查证|确认|核实|验证)(?:清楚|无误|完)?(?:[^。？！\n]{0,20}?(?:后|再|才|然后|并))|"
    r"(?:仅在|只能在|只有|必须)[^。？！\n]{0,32}(?:证据|依据|明确|确认|唯一)|"
    r"\b(?:check|verify|confirm|validate)\b[^.!?\n]*\b(?:before|then|and)\b|"
    r"\b(?:after|once|only (?:if|when|with))\b[^.!?\n]*\b(?:verified|confirmed|evidence|certain|sure)\b",
    re.I,
)
_EXPLICIT_VALUE = re.compile(
    r"(?:我确认|直接用|改用|就用|换成|改成|更正为)\s*[：:]?\s*[“「]?([^”」\n，,。；;]+)[”」]?[。！]?$"
    r"|\b(?:use instead|use|change (?:it )?to|i confirm)\s+[\"“]?([^\"”\n,;]+?)[\"”]?(?: instead)?[.!]?$", re.I,
)


def requires_record_check(text: str, *, has_read: bool, consequential: bool) -> bool:
    """Only an explicit condition extends an action check to read-only work."""
    instruction = instruction_text(text)
    records = bool(_RECORD.search(instruction))
    dependent = bool(_VERIFY.search(instruction))
    if not has_read and declines_record_lookup(text):
        return False
    if dependent and re.search(
        r"(?:核实|查证|核对)(?:一下)?我(?:的|给|为)|\b(?:check|verify|confirm) my\b", instruction, re.I,
    ):
        return True
    return (dependent or consequential) and (has_read or records)


def supplies_replacement(text: str, value: str) -> bool:
    """A later literal replacement can supply its own authority for this value."""
    _, sep, latest = text.rpartition("\n")
    if not sep:
        return False
    match = _EXPLICIT_VALUE.match(latest.strip())
    return bool(match and (match[1] or match[2]).strip() == value and not _VERIFY.search(latest))
