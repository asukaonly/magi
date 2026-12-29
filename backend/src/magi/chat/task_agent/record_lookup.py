"""Recognize a standalone owner request to search retained records."""

from __future__ import annotations

import re

from magi.agent.execution.initial_read import InitialRead
from magi.agent.task_agents.common import UserMessagePayload
from magi.events.literals import mask_quoted, quoted_literal
from magi.events.record_access import declines_record_lookup, question_text, restricts_to_chat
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
    r"my\s+(?:(?:past|old|personal|previous|saved)\s+)?"
    r"(?:memor(?:y|ies)|records?|notes?|journal|diary|history)\b(?:\s+(?:for|about))?",
    re.I,
)
_PRIOR = re.compile(
    _ACTION_ZH + r"(?=我(?:上次|那次|以前|之前|当时|曾经|过去|记过|说过))"
    r"|^(?:please\s+)?(?:check|look up|find|recall)\s+(?=(?:what|where|when|which|who) I\s+"
    r"(?:last|previously|once|said|wrote|saved|recorded)\b)",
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
        payload.source not in {"api", "magi-chat", "chat_sse"}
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


def _command_text(payload: UserMessagePayload) -> str:
    text = payload.content.strip()
    if (not _standalone_owner(payload) or payload.run_disposition != "message" or refuses_read(payload)
            or _OUT_OF_SCOPE.search(mask_quoted(text)) or _PRIVATE_CREDENTIAL.search(text)):
        return ""
    return text


def _owner_search(text: str) -> re.Match[str] | None:
    """Only an owner command can request the query-only external scope."""
    match = _COMMAND.match(text)
    if match and match.groupdict().get("past") and "我" not in match.group():
        return None
    return match


def _operand(text: str, match: re.Match[str]) -> str | None:
    operand = text[match.end():].lstrip(_TRIM)
    if _BOUNDARY.match(operand) or re.match(r"(?:and|then)\b", operand, re.I):
        return None
    return operand


def requests_record_access(payload: UserMessagePayload) -> bool:
    """A factual question or a reference to prior dialogue never expands the source set."""
    text = _command_text(payload)
    match = _owner_search(text)
    return bool(match and _operand(text, match) and not restricts_to_chat(text))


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


def record_command(payload: UserMessagePayload) -> InitialRead | None:
    """Resolve an admitted search operand independently of follow-on work."""
    text = _command_text(payload)
    match = _owner_search(text) or _PRIOR.match(text)
    if not match:
        return None
    operand = _operand(text, match)
    if operand is None:
        return None
    if not operand:
        return InitialRead("", render_record_answer)
    literal = operand.rstrip(_TRIM)
    if quoted_literal(literal):
        return InitialRead(literal, render_record_answer)

    # Slice the original text, never the placeholder used to find boundaries.
    masked = mask_quoted(operand)
    boundary = _BOUNDARY.search(masked)
    end = boundary.start() if boundary else len(operand)
    if adjunct := _ADJUNCT.search(masked, 0, end):
        if _INTERROGATIVE.fullmatch(masked[:adjunct.start()]):
            return InitialRead(operand[:adjunct.start()].strip())
    nominal = match.group().lower().endswith((" for", " about"))
    if _standalone(masked, nominal=nominal):
        return InitialRead(operand, render_record_answer)
    return InitialRead(operand[:end].strip())


# Require both a question about a detail and a personal historical anchor.
# Topic words (e.g. "music") or a first-person pronoun alone are insufficient.
_DETAIL = re.compile(
    r"哪|谁|几|多少|多久|什么|何时|啥|要不要|有没有|是不是|吗[?？]?$"
    r"|\b(?:who|whose|what|which|where|when|how (?:many|much|long|far|often)|did (?:i|we))\b", re.I,
)
_PERSONAL = re.compile(
    r"(?:我(?:们)?|想起|记得|记不清|忘了)(?:在|是|还|刚刚?|当时)?"
    r"(?:上(?:次|回|周|月)|之前|以前|昨天|前天|去年|那(?:次|天|晚|时)|曾经|最近|小时候|童年)"
    r"|(?:上次|上周|那天|之前|昨天|以前|当时|最近|那回).{0,10}我"
    r"|(?:我(?:们)?|之前|上次|那天|当时).{0,14}(?:看|听|读|刷|拍|说|买|去|写|订|约|做|改|用|放|存|提交|收藏|分享|提到|安排)(?:过|了|的)"
    r"|我(?:们)?(?:的)?(?:日历|日程|相册|照片|日记|笔记|预约|记录|播放列表|提交记录)(?:上|中|里|的|有)"
    r"|我(?:给|把|在).{1,22}的那(?:个|条|首|张|篇|段|款)"
    r"|\b(?:did|had|was|were) (?:i|we)\b|\bcould (?:i|we) .{0,64}\b(?:before|after|last|yesterday)\b"
    r"|\b(?:i|we) (?:[a-z]{3,}ed|had|took|saw|heard|set|put|kept|left|went|told|read|bought|made|sent|wrote|got|said)\b"
    r"|\b(?:my|our) (?:last|previous|first|old|recent|saved|photos?|pictures?|notes?|calendar|"
    r"records?|schedule|booking|appointment|commit|change|playlist|history|journal)\b"
    r"|\b(?:was|were) (?:my|our)\b", re.I,
)
_PRIVATE_CREDENTIAL = re.compile(r"密码|验证码|密钥|口令|\b(?:password|passcode|secret)\b", re.I)
_EXCLUDE = re.compile(
    r"""如果|假设|假如|应该|合适|适合|建议|打算|如何|怎样|怎么(?:办|做|才能|能)|"""
    r"为什么|什么是|什么(?:作用|用处|区别|影响|含义)|一般|通常|原理|举例|教我|做个|注意什么|有何|"
    r"帮我(?:做|订|约|安排)|这句话|语法|词义|解释|推荐(?:几|一|个|些|一下|给我)|只(?:查|看|问|要|用)?待办|"
    r"帮我改|请改|救命|紧急|崩溃|自杀|去死|刚才你|你刚才|仅用|(?<!要)不要|别用|"
    r"\b(?:if|imagine|suppose|hypothetical|should|would|usually|generally|advice|recommend|"
    r"why|explain|example|grammar|meaning|crisis|emergency|"
    r"remind me|you just|who said|please (?:book|schedule|send)|how (?:do|can|could|should) i|only use|"
    r"only (?:my )?(?:to-dos?|tasks?)|(?:to-dos?|tasks?) only)\b", re.I,
)


# An existing schedule need not have a past-tense verb. Match the whole
# question so a request for ideas or a narrower source cannot share this path.
_DAY_ZH = r"(?:今天|明天|后天|(?:这|下|本)?(?:周|星期)[一二三四五六日天]|(?:\d{1,2}月)?\d{1,2}[号日])"
_EXISTING_PLAN = re.compile(
    rf"(?:我(?:们)?{_DAY_ZH}|{_DAY_ZH}我(?:们)?)"
    r"(?:有(?:什么|哪些|啥|没有)(?:安排|行程|日程|预约|计划)|有(?:安排|行程|预约)吗|"
    r"的(?:安排|行程|日程|预约|计划)(?:是什么|有哪些))"
    r"|(?:what (?:plans do (?:i|we) have|do (?:i|we) have (?:planned|scheduled)|are (?:my|our) plans)"
    r"|do (?:i|we) have (?:any )?(?:plans|appointments)) (?:for |on )?"
    r"(?:today|tomorrow|the day after tomorrow|(?:this |next )?(?:mon|tues|wednes|thurs|fri|satur|sun)day)",
    re.I,
)


def _standalone_question(payload: UserMessagePayload, text: str) -> bool:
    return bool(
        _standalone_owner(payload)
        and payload.run_disposition == "message"
        and not refuses_read(payload)
        and not _OUT_OF_SCOPE.search(text) and not _COMPOUND.search(text)
        and not _EXCLUDE.search(text) and not _PRIVATE_CREDENTIAL.search(payload.content)
    )


def asks_personal_fact(payload: UserMessagePayload) -> bool:
    """Require a first read only for a standalone owner question about a recorded detail."""
    text = question_text(payload.content)
    return _standalone_question(payload, text) and bool(
        (_DETAIL.search(text) and _PERSONAL.search(text))
        or _EXISTING_PLAN.fullmatch(text.rstrip(_TRIM))
    )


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
    """Read an explicit dependency on the speaker's prior words within native chat."""
    text = payload.content.strip()
    return bool(
        _standalone_owner(payload) and payload.run_disposition == "message"
        and _PRIOR_STATEMENT.match(text) and not _PRIVATE_CREDENTIAL.search(text)
    )


def asks_own_reply(payload: UserMessagePayload) -> bool:
    """An anchored reply question can start a native read without authorizing external sources."""
    text = question_text(payload.content)
    return _standalone_question(payload, text) and requests_prior_reply(text, personal_anchor=True)
