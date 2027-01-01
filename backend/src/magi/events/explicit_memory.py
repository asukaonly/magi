"""Bound explicit requests to retain, withhold or withdraw personal information."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .literals import instruction_text

RememberRoute = Literal["note", "conversation", "clarify"]

# A leading verb only supplies a search hint. The explicit note syntax
# separates a literal body from instructions for the agent.
_REMEMBER = re.compile(
    r"^(?:(?:请(?:你)?|麻烦你)?(?:帮我)?(?:记住|记一下|记下来)|"
    r"(?:please\s+)?remember\b(?:\s+that(?=\s+\S))?)\s*",
    re.IGNORECASE,
)
_POINTER = re.compile(r"(?:这件事|这一点|这个|这点|this(?: fact)?|that|it)[。.!！]?", re.I)
_LITERAL = re.compile(r"(?:这件事|这一点|这个|这点|this(?: fact)?)\s*[:：]", re.I)


_LEARNING_VETO = re.compile(
    r"(?:不要|别|不用|无需)(?:再)?(?:记住|记下|记录|保存|学习|把.+记)|"
    r"\b(?:never|do not|don't|don’t) (?:remember|save|record|store|learn)\b", re.I,
)


def declines_learning(text: str) -> bool:
    """Honor a direct no-learning instruction. Its absence never permits a write."""
    return bool(_LEARNING_VETO.search(instruction_text(text)))


@dataclass(frozen=True, slots=True)
class RememberInput:
    statement: str
    verbatim: bool


def remember_input(text: str) -> RememberInput | None:
    """Identify note syntax and unresolved pointers without classifying prose."""
    text = text.strip()
    match = _REMEMBER.match(text)
    if match is None:
        return None
    body = text[match.end():]
    marker = _LITERAL.match(body)
    if marker:
        return RememberInput(body[marker.end():].strip(), verbatim=True)
    body = body.lstrip("：:,， ").strip()
    return RememberInput("" if _POINTER.fullmatch(body) else body, verbatim=False)


FORGET_MEMORY_INTERACTION_KIND = "memory_withdrawal"
CLARIFY_MEMORY_INTERACTION_KIND = "memory_clarification"
MEMORY_CONTROL_INTERACTIONS = frozenset({FORGET_MEMORY_INTERACTION_KIND, CLARIFY_MEMORY_INTERACTION_KIND})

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
    r"吗|了么|然后|顺便|另外|并且|以及|但是|不过|如果|会怎样|会怎么样|"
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
