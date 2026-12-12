"""Parse whole-reply chat controls without interpreting ordinary prose."""

from __future__ import annotations

from dataclasses import dataclass
import re

import regex


# Hold only tool-shaped whole replies. Match a bounded prefix so a normal
# JSON example, code block or prose can resume streaming promptly.
_MEMORY_CALL_PREFIX = regex.compile(
    r'''(?is)(?:`{1,3}(?:json|xml)?\s*)?(?:'''
    r'''memory_query\b|<tool_call>\s*(?:memory_query\b|\{)|(?:\[\s*)?\{\s*["'])'''
)


def is_memory_call_text(text: str) -> bool:
    """Detect a printed call, never interpreting its arguments as executable."""
    value = text.strip()
    if not _MEMORY_CALL_PREFIX.match(value) or "memory_query" not in value[:320].lower():
        return False
    value = re.sub(r"^`{1,3}(?:json|xml)?\s*", "", value, flags=re.I).rstrip("`").strip()
    if value.startswith(("{", "[")):
        return bool(re.search(
            r'''(?i)["'](?:name|tool|tool_name|function)["']\s*:\s*["']memory_query["']|["']memory_query["']\s*:''',
            value,
        ))
    return value.lower().startswith("<tool_call>") or bool(re.fullmatch(
        r"memory_query(?:\s*[:({].*)?", value, re.I | re.S,
    ))


@dataclass(frozen=True, slots=True)
class ChatExpression:
    mode: str
    emoji: str | None = None
    sticker_id: str | None = None


def is_single_emoji(value: str) -> bool:
    """Accept one emoji grapheme, including flags, modifiers and ZWJ sequences."""
    if not value or len(value) > 32 or regex.fullmatch(r"\X", value) is None:
        return False
    return regex.fullmatch(
        r"(?:\p{Regional_Indicator}{2}|[#*0-9]\uFE0F?\u20E3|"
        r"\p{Extended_Pictographic}(?:\uFE0F|\p{Emoji_Modifier})*"
        r"(?:\u200D\p{Extended_Pictographic}(?:\uFE0F|\p{Emoji_Modifier})*)*"
        r"(?:[\U000E0020-\U000E007E]+\U000E007F)?)",
        value,
    ) is not None


def parse_chat_expression(text: str) -> ChatExpression | None:
    """Consume only a standalone control; quoted or mixed text remains text."""
    value = text.strip()
    if value == "[[SILENT]]":
        return ChatExpression("none")
    match = re.fullmatch(r"\[\[REACT:([^\[\]\r\n]*)\]\]", value)
    if match is not None:
        emoji = match.group(1).strip()
        if not is_single_emoji(emoji):
            raise ValueError("A chat reaction must contain exactly one emoji.")
        return ChatExpression("reaction_only", emoji)
    match = re.fullmatch(r"\[\[STICKER:([^\[\]\r\n]*)\]\]", value)
    if match is not None:
        sticker_id = match.group(1).strip()
        if re.fullmatch(r"st_[a-f0-9]{24}", sticker_id) is None:
            raise ValueError("A chat sticker must reference a valid library ID.")
        return ChatExpression("sticker", sticker_id=sticker_id)
    return None


class ChatExpressionStreamBuffer:
    """Hold a possible control until its text block ends; stream prose normally."""

    def __init__(self) -> None:
        self.pending = ""
        self.passthrough = False

    def feed(self, text: str) -> str:
        if self.passthrough:
            return text
        self.pending += text
        stripped = self.pending.lstrip()
        if _MEMORY_CALL_PREFIX.match(stripped, partial=True) and (
            len(stripped) <= 320 or "memory_query" in stripped[:320].lower()
        ):
            return ""
        prefixes = ("[[SILENT]]", "[[REACT:", "[[STICKER:")
        if not stripped or any(prefix.startswith(stripped) for prefix in prefixes):
            return ""
        if stripped.startswith(("[[REACT:", "[[STICKER:")) and "]]" not in stripped:
            if len(stripped) <= 64:
                return ""
        try:
            control = parse_chat_expression(stripped)
        except ValueError:
            return ""
        if control is not None:
            return ""
        self.passthrough = True
        result, self.pending = self.pending, ""
        return result

    def flush(self) -> str:
        try:
            control = parse_chat_expression(self.pending)
        except ValueError:
            control = ChatExpression("none")
        result = "" if control is not None or is_memory_call_text(self.pending) else self.pending
        self.pending = ""
        self.passthrough = False
        return result
