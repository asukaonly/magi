"""Recognize a standalone owner request to search retained records."""

from __future__ import annotations

import re

from magi.agent.execution.initial_read import InitialRead
from magi.agent.run_triggers import MAGI_NATIVE_SOURCES
from magi.agent.task_agents.common import UserMessagePayload
from magi.events.literals import mask_quoted, quoted_literal
from magi.events.record_access import OWNER_RECORDS_EN, declines_record_lookup, restricts_to_chat
from magi.memory.evidence.recall import requests_prior_reply

from .record_answer import render_record_answer

_ACTION_ZH = (
    r"^(?:请(?:你)?|麻烦你?|能否|能不能|可以)?(?:帮我|给我|替我)?"
    r"(?:查找|查查|查|搜搜|搜索|搜|翻翻|翻|找找|找|检索|回忆)(?:一下|下|一查)?\s*"
)
_COMMAND = re.compile(
    _ACTION_ZH
    + r"(?:我(?:的)?(?:个人)?(?:历史|以前|之前|过去|以往)?(?:的)?(?:记忆|记录|日记|笔记|档案)"
    r"|(?P<past>(?:以前|之前|过去|以往|历史)(?:的)?(?:个人)?(?:记录|记忆|日记|笔记)))"
    r"(?:中|里|上)?(?:有关|关于|的)?"
    r"|^(?:(?:can|could|would) you\s+)?(?:please\s+)?"
    r"(?:look (?:up|through|in)|check|search(?: through)?|find in|go through)\s+"
    rf"{OWNER_RECORDS_EN}(?:\s+(?:for|about))?",
    re.I,
)
# Keep prose about commands separate from commands, and do not infer account scope.
_COMPOUND = re.compile(
    r"[\r\n\x60]|起草|写一|帮我写|然后|顺便|并(?:且|帮我|生成|写|发送)|"
    r"\b(?:draft (?:a|an|the|me)|compose|then|and (?:write|send|create|summarize|generate))\b", re.I,
)
_TRIM = " \t,:：，。.!！?？"


def has_turn_record_scope(payload: UserMessagePayload) -> bool:
    """An owner-selected source set or chat-only instruction belongs to one root."""
    return payload.record_selection is not None or restricts_to_chat(payload.content) or requires_prior_statement(payload)


def refuses_read(payload: UserMessagePayload) -> bool:
    """Apply the same owner refusal before resolving a connection and selecting tools."""
    return declines_record_lookup(payload.content, selected=payload.record_selection is not None)


def narrows_active_read(payload: UserMessagePayload) -> bool:
    """An explicit restriction invalidates the current read even if it arrives with other data."""
    return refuses_read(payload) or restricts_to_chat(payload.content)


def accepts_plain_input(payload: UserMessagePayload, *, scoped_run: bool) -> bool:
    """Only unscoped plain text may join an unscoped run."""
    if any((
        payload.attachments, payload.reply_to_message_id, payload.reply_feedback_scope, payload.recall_feedback,
        payload.first_context, payload.skill_invocation, payload.reasoning_preference, has_turn_record_scope(payload),
    )):
        return False
    return not scoped_run and not refuses_read(payload)


def _standalone_owner(payload: UserMessagePayload) -> bool:
    return not (
        payload.source not in MAGI_NATIVE_SOURCES or payload.run_disposition != "message"
        or _PRIVATE_CREDENTIAL.search(payload.content)
        or payload.personal_task_id
        or payload.first_context
        or payload.reply_to_message_id
        or payload.delivery_targets
        or payload.reply_feedback_scope or payload.recall_feedback
        or payload.attachments or payload.skill_invocation or payload.interaction_kind
    )


# A search command can supply an evidence dependency without being the whole task.
# A terminal response is reserved for a complete standalone question or literal.
_BOUNDARY = re.compile(
    r"(?P<join>[，,]|\s+and\s+)|(?<=[?？])\s*(?=\S)|[；;。\n!！]|\.\s+|\s+then\s+"
    r"|然后|顺便|接着|并且|(?<!合)并(?!不|非)|(?<=\S)再(?!见)", re.I,
)
_ADJUNCT = re.compile(r"(?:用|以)(?=[一二三四五六七八九十两\d]+[行段列句页])")
_EN_MODIFIER = re.compile(r"\s(?:as|to|in|with|using|by)\s", re.I)
_INTERROGATIVE = re.compile(
    r"(?:[^，,。?!？\n]*(?:哪|谁|几|多少|多久|什么|何时|啥|怎么回|有没有|是不是)[^，,。?!？\n]*|"
    r"(?:who|what|when|where|which|how many|how much)\b[^,?!.\n]+)[?？]?", re.I,
)
_OUT_OF_SCOPE = re.compile(
    r"不想查|先别|别去查|记忆力|功能怎么|用法|怎么使用|怎么用|是什么意思|这句|这段话|翻译|改写|删除|撤回|清除|清空|"
    r"只看|只用|不要用|不要看|联网|实时|官网|只查|仅查|只搜|仅搜|仅限|限定|账号|账户|只从|仅从|只在|仅在|范围内|"
    r"\b(?:translate|rewrite|online|web|live|account|usage|ram|leak|delete|forget|clear|"
    r"only (?:in|from|my|search|check|use|look)|restricted to)\b", re.I,
)


def _owner_search(text: str) -> re.Match[str] | None:
    """Only an owner command can request the query-only external scope."""
    match = _COMMAND.match(text)
    if match and match["past"] and "我" not in match.group():
        return None
    return match


def requests_record_access(payload: UserMessagePayload) -> bool:
    """Only an explicit command with an actual search operand can open query-only sources."""
    if not _standalone_owner(payload) or refuses_read(payload) or restricts_to_chat(payload.content):
        return False
    text = payload.content.strip()
    read = _command_read(text, _owner_search(text))
    return bool(read and read.query)


def _standalone(operand: str, *, nominal: bool) -> bool:
    """Only a single complete question can combine several requested record fields."""
    if _COMPOUND.search(operand) or _EN_MODIFIER.search(operand):
        return False
    if nominal and re.fullmatch(r"(?:the|a|my|our) [\w -]+[.?]?", operand, re.I):
        return not _BOUNDARY.search(operand)
    if not operand.endswith(("?", "？")):
        return False
    parts = []
    start = 0
    for boundary in _BOUNDARY.finditer(operand):
        if not boundary["join"]:
            return False
        parts.append(operand[start:boundary.start()].strip())
        start = boundary.end()
    parts.append(operand[start:].strip())
    if len(parts) == 2 and requests_prior_reply(operand):
        return bool(_INTERROGATIVE.fullmatch(parts[-1]))
    return all(_INTERROGATIVE.fullmatch(part) for part in parts)


def _command_read(text: str, match: re.Match[str] | None) -> InitialRead | None:
    """Derive one operand for both retrieval and the owner scope decision."""
    if not match or _OUT_OF_SCOPE.search(mask_quoted(text)):
        return None
    operand = text[match.end():].lstrip(_TRIM)
    masked = mask_quoted(operand)
    boundary = _BOUNDARY.search(masked)
    end = boundary.start() if boundary else len(operand)
    first = operand[:end].rstrip(_TRIM)
    if not first or (quoted_literal(first) and not first[1:-1].strip()):
        return None if operand[end:].strip(_TRIM) else InitialRead("", render_record_answer)
    if _COMPOUND.match(masked) or re.match(r"(?:and|then)\b", masked, re.I):
        return None
    literal = operand.rstrip(_TRIM)
    if quoted_literal(literal):
        return InitialRead(literal, render_record_answer)
    if adjunct := _ADJUNCT.search(masked, 0, end):
        if _INTERROGATIVE.fullmatch(masked[:adjunct.start()]):
            return InitialRead(operand[:adjunct.start()].strip())
    nominal = match.group().lower().endswith((" for", " about"))
    if _standalone(masked, nominal=nominal):
        return InitialRead(operand, render_record_answer)
    return InitialRead(operand[:end].strip())


_PRIVATE_CREDENTIAL = re.compile(r"密码|验证码|密钥|口令|\b(?:password|passcode|secret)\b", re.I)

# A requested input from an earlier exchange can be needed for a task even
# when the message contains no question. This never grants external access.
_PRIOR_STATEMENT = re.compile(
    r"^(?:请你?|麻烦你?)?(?:按(?:照)?|根据|基于|用|参考)我(?:上次|之前|以前|先前|那次)"
    r"(?:跟你|向你|给你)?(?:说|写|发|提供|提到|告诉你)(?:过)?的"
    r"|^(?:please )?(?:use|using|based on|with|according to) (?:what|the [^.!?\n]{1,60}) "
    r"I (?:told you|gave you|sent you|wrote|said|shared) (?:earlier|last time|before|previously)\b",
    re.I,
)


def requires_prior_statement(payload: UserMessagePayload) -> bool:
    """Constrain use of the speaker's prior words to native chat."""
    return _standalone_owner(payload) and bool(_PRIOR_STATEMENT.match(payload.content.strip()))


def initial_record_read(payload: UserMessagePayload) -> InitialRead | None:
    """Resolve the first read after admission has checked identity and refusals."""
    if not _standalone_owner(payload):
        return None
    text = payload.content.strip()
    return _command_read(text, _owner_search(text))
