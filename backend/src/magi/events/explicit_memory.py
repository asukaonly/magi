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
