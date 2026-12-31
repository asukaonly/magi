"""Owner instructions that condition a proposed operation on a prior record."""

from __future__ import annotations

import re

from magi.events.literals import instruction_text
from magi.events.record_access import OWNER_RECORDS_EN, declines_record_lookup

from .property_request import requested_property
from .requirements import current_action_text, requested_actions

_RECORD = re.compile(
    r"(?:查|从|核对|验证|参考)(?:阅|看|我的)?(?:以往|保存的|聊天|历史)?记录|记忆|历史记录|之前(?:说|选|提|给|告诉)|上次|上回|原值|之前的|以前的|核对记录|"
    r"\b(?:my (?:records?|history)|memor(?:y|ies)|previously|last time|original value|on file)\b", re.I,
)
_VERIFY = re.compile(
    r"(?:核对|查证|确认|核实|验证)(?:清楚|无误|完)?(?:[^。？！\n]{0,20}?(?:后|再|才|然后|并))|"
    r"(?:仅在|只能在|只有|必须)[^。？！\n]{0,32}(?:证据|依据|明确|确认|唯一)|"
    # Looking in a source for a topic does not impose a verification condition.
    rf"\b(?:check(?!\s+{OWNER_RECORDS_EN}\s+(?:for|about)\b)|verify|confirm|validate)\b[^.!?\n]*\b(?:before|then|and)\b|"
    r"\b(?:after|once|only (?:if|when|with))\b[^.!?\n]*\b(?:verified|confirmed|evidence|certain|sure)\b",
    re.I,
)
_EXPLICIT_VALUE = re.compile(
    r"(?:我确认|直接用|改用|就用|换成|改成|更正为)\s*[：:]?\s*[“「]?([^”」\n，,。；;]+)[”」]?[。！]?$"
    r"|\b(?:use instead|use|change (?:it )?to|i confirm)\s+[\"“]?([^\"”\n,;]+?)[\"”]?(?: instead)?[.!]?$", re.I,
)


_LITERAL_COPY = re.compile(
    r"原值|原样|照抄|原封不动|不做修改|(?:将|把)(?:它|[这该那]个?值)(?:写|存|保|填)|"
    r"\b(?:verbatim|as is|original value|exact value|without changes)\b|"
    r"\b(?:save|write|store|append|copy|use) (?:it|that value|the value)\b",
    re.I,
)
_STORED_INPUT = re.compile(
    r"(?:用|把|将|按|照)(?:我的?)?(?:上次|上回|之前|以前|记录[中里]|记忆[中里])|"
    r"\b(?:use|using|with|copy|save|write|store) (?:my|the) (?:previous|last|saved|stored|original)\b",
    re.I,
)


def is_write_prerequisite(text: str, path: object) -> bool:
    """Reading the owner's named destination is not a proposal to set its contents."""
    return bool(path and any(g.kind == "save" and g.target == path for g in requested_actions(text)))


def supplies_delivery(text: str, target: object, body: str) -> bool:
    """A fully specified independent delivery need not borrow a separate fact."""
    return bool(target and any(
        g.kind == "send" and g.target == target and g.specifies_content(body)
        for g in requested_actions(text)
    ))


def supplies_title(text: str, title: object) -> bool:
    """Use the same explicit title as the proposal and receipt checks."""
    return bool(title and any(
        g.kind in {"task", "reminder"} and g.literal_title == title for g in requested_actions(text)
    ))


def requires_record_check(
    text: str, *, has_read: bool, disclosed: bool, consequential: bool, stores_content: bool,
) -> bool:
    """Distinguish a required verification from incidental access to history."""
    instruction = instruction_text(text)
    if stores_content:
        instruction = current_action_text(instruction)
    records = bool(_RECORD.search(instruction))
    dependent = bool(_VERIFY.search(instruction))
    literal_write = stores_content and bool(_LITERAL_COPY.search(instruction))
    if stores_content and _STORED_INPUT.search(instruction):
        return True
    if dependent and re.search(
        r"(?:核实|查证|核对)(?:一下)?我(?:的|给|为)|\b(?:check|verify|confirm) my\b", instruction, re.I,
    ):
        return True
    if dependent or literal_write:
        return has_read or records
    if not consequential:
        return False
    if disclosed or (has_read and requested_property(instruction)):
        return True
    return records and not stores_content and not declines_record_lookup(text)


def supplies_replacement(text: str, value: str) -> bool:
    """A later literal replacement can supply its own authority for this value."""
    match = _EXPLICIT_VALUE.fullmatch(text.strip())
    return bool(match and (match[1] or match[2]).strip() == value and not _VERIFY.search(text))
