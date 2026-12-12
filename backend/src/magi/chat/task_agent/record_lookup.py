"""Recognize a standalone owner request to search retained records."""

from __future__ import annotations

import re

from magi.agent.task_agents.common import UserMessagePayload

# Match the command at the start only. The rest of the user's question, including
# all dates, subject names and qualifiers, goes to retrieval without rewriting.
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
# Quotes as instructions, edits, mixed tasks and requests requiring a live
# check or a narrower account must stay outside this retained-only operation.
_OTHER_TASK = re.compile(
    r"[\r\n`]|记忆力|功能怎么|用法|怎么使用|怎么用|是什么意思|不要查|别查|不用查|不许查|别搜|不要搜|别翻|无需查|"
    r"这句|这段话|改写|翻译|起草|写一|帮我写|然后|顺便|并(?:且|帮我|生成|写|发送|删除)|"
    r"删除|撤回|清除|清空|改成|不要翻|不想查|别去查|先别|只看|只用|不要用|不要看|"
    r"联网|实时|官网|只查|仅查|只搜|仅搜|仅限|限定|账号|账户|"
    r"\b(?:don't|do not|never|translate|rewrite|draft|compose|then|online|web|live|"
    r"account|usage|ram|leak|delete|forget|clear|only (?:in|from)|and (?:write|send|create|summarize|generate))\b",
    re.I,
)
_TRIM = " \t,:：，。.!！?？"
_DECLINE = re.compile(
    r"(?:^|[,，。.!！?？]\s*)(?:"
    r"(?:请你?|这次|这回|先)*(?:不要|别|不许|禁止|不用|无需)(?:再|去)?"
    r"(?:查阅|查看|看|查询|查找|查|搜索|搜|翻阅|翻|读取|访问|使用|用|检索)"
    r"(?:(?:我(?:的)?)?(?:历史|以前|之前|过去|个人)?的?(?:记忆|记录|日记|笔记|档案)|(?=\s*[,，。.!！?？]|\s*$))"
    r"|(?:please\s+)?(?:don['’]t|do not|never)\s+"
    r"(?:search(?: through)?|check|look (?:up|in|through)|use|read|access)\s+"
    r"(?:my |our |the )?(?:old |past |saved |personal )?(?:memor(?:y|ies)|records?|history|notes?|diary)\b)",
    re.I,
)


def declines_record_lookup(text: str) -> bool:
    """Honor a direct instruction against opening saved records this turn."""
    return _DECLINE.search(text.strip()) is not None


def explicit_record_query(payload: UserMessagePayload) -> str | None:
    """Return the retained query, an empty clarification, or no host obligation."""
    if (
        payload.source not in {"api", "magi-chat", "chat_sse"}
        or payload.personal_task_id
        or payload.first_context
        or payload.reply_to_message_id
        or payload.delivery_targets
    ):
        return None
    text = payload.content.strip()
    match = _COMMAND.match(text) or _PRIOR.match(text)
    if match is None or _OTHER_TASK.search(text):
        return None
    if match.groupdict().get("past") and "我" not in match.group():
        return None
    query = text[match.end():].lstrip(_TRIM)
    return query if query.strip(_TRIM) else ""
