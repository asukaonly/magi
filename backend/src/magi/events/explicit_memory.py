"""Recognize standalone requests to remember the user's own words."""

from __future__ import annotations

import re
from dataclasses import dataclass

# A direct imperative at the start prevents examples, quotes and recall
# questions from authorizing a save. A bare pointer asks for clarification.
_COMMAND = re.compile(
    r"^(?:(?:请(?:你)?|麻烦你)?(?:帮我)?(?:记住|记一下|记下来)|"
    r"(?:please\s+)?remember\b(?:\s+that\b)?)\s*",
    re.IGNORECASE,
)
_POINTER = re.compile(r"^(?:这件事|这一点|这个|这点|this(?: fact)?|that|it)[。.!！]?$", re.I)
# Keep implicit, quoted, compound and reminder turns on the normal model path.
# Free-form wording is accepted after a colon; otherwise require a self-statement.
_SELF = re.compile(r"^(?:我|本人|my\b|I\b)", re.I)
_NON_DECLARATIVE = re.compile(
    r"^(?:如果|假设|要是|例如|据说|[他她]说|提醒|别忘|"
    r"(?:if|suppose|imagine|when|how|what|to|remind)\b)|"
    r"[?？\n“”‘’\"`>]|[吗么呢][。！!]?$|"
    r"[,，。；;！!]\s*\S|[.]\s+\S|然后|顺便|另外|并帮我|请帮我|提醒我|\b(?:and|then|also)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class ExplicitMemoryRequest:
    statement: str


def explicit_memory_request(text: str) -> ExplicitMemoryRequest | None:
    """Parse a direct command, with an empty statement for an unresolved pointer."""
    match = _COMMAND.match(text.strip())
    if match is None:
        return None
    remainder = text.strip()[match.end() :].strip()
    remainder = re.sub(r"^(?:这件事|这一点|这个|this)\s*(?=[:：])", "", remainder, flags=re.I)
    statement = remainder.lstrip("：:,， ").strip()
    if not statement or _POINTER.fullmatch(statement):
        return ExplicitMemoryRequest("")
    if _NON_DECLARATIVE.search(statement) or not (
        remainder.startswith((":", "：")) or _SELF.match(statement)
    ):
        return None
    return ExplicitMemoryRequest(statement)


FORGET_MEMORY_INTERACTION_KIND = "memory_withdrawal"

# Only a standalone command about a named personal topic can authorize withdrawal.
# The optional Chinese tail repeats the same command without introducing a topic.
_FORGET_ZH = re.compile(
    r"^(?:请(?:你)?|麻烦你)?(?:帮我)?忘记我的"
    r"(?P<topic>[\u3400-\u9fffA-Za-z0-9 ]{1,80}?)"
    r"(?:信息)?(?:[，,]\s*把这条记忆撤回)?[。！!]?$"
)
_FORGET_EN = re.compile(
    r"^(?:please\s+)?forget\s+(?:about\s+)?my\s+"
    r"(?P<topic>[a-z0-9]+(?:[ -][a-z0-9]+){0,9})[.!]?$",
    re.I,
)
_NON_TOPIC = re.compile(
    r"吗|了么|了吗|然后|顺便|另外|并且|以及|但是|不过|如果|会怎样|会怎么样|"
    r"提醒|并帮|不要|除了|所有|全部|[和与]|"
    r"\b(?:and|or|but|except|unless|if|then|all|everything)\b",
    re.I,
)


def explicit_forget_topic(text: str) -> str | None:
    """Return the literal topic of a direct, unqualified withdrawal request."""
    command = text.strip()
    match = _FORGET_ZH.fullmatch(command) or _FORGET_EN.fullmatch(command)
    if match is None:
        return None
    topic = match["topic"].strip()
    if not topic or _NON_TOPIC.search(topic):
        return None
    return topic
