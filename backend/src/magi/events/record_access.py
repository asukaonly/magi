"""User restrictions on opening personal records at admission and control boundaries."""

from __future__ import annotations

import re

_QUOTED = re.compile(
    r"""“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"|(?<!\w)'[^']*'(?!\w)|\x60[^\x60]*\x60"""
)


def mask_quoted(text: str) -> str:
    """Keep source offsets while hiding punctuation and commands inside labels."""
    return _QUOTED.sub(lambda match: "\ufffc" * len(match[0]), text)


def quoted_literal(text: str) -> bool:
    return _QUOTED.fullmatch(text) is not None


def instruction_text(text: str) -> str:
    """Exclude quoted utterances from intent matching while retaining a label's position."""
    return _QUOTED.sub("…", text).strip()


# A refusal may identify a private record or end a pending search without
# naming the source again. An unrelated object must not close the read.
_OUTSIDE_QUOTE = r"""(?<![「『‘“"'])"""
_ZH_RECORD = (
    r"(?:任何|之前|以前|过去|过往|旧|我|的|个人|保存|历史|本地|浏览|聊天|对话|私人|外部|相关|你){0,6}"
    r"(?:记忆|记录|历史|回忆|照片|相册|日历|日程|笔记|档案|日记|数据|资料|邮件|邮箱|收件箱|消息|工具|memory_query\b)"
)
_ZH_REFUSAL = re.compile(
    rf"{_OUTSIDE_QUOTE}(?<!要)(?:不要|别|不许|禁止|不用|无需|不能|勿|不|停止)(?:再|去|主动|调用工具|帮我){{0,3}}\s*"
    r"(?:查阅|查看|查询|查找|查|搜索|搜|翻阅|翻|读取|访问|使用|用|(?P<invoke>调用)|调取|检索|参考|看)\s*"
    rf"(?:{_ZH_RECORD}|(?P<bare>了?[吧啊]?(?=\s*[,，。.!！?？;；]|\s*$)))"
    r"|(?:仅|只)(?:看|根据|凭|使用|用)(?:本|这)(?:条|一条|个|次)?(?:消息|句话|问题|输入|段话)",
    re.I,
)
_CONDITIONAL = re.compile(r"(?:无法|不能|未能|没能|不)(?:确定|确认|核实|查明)(?:则|就|时)\s*$")

_EN_RECORD = (
    r"(?:(?:any|my|our|the|your|old|past|personal|private|saved|stored|browsing|chat)\s+){0,5}"
    r"(?:memory_query|memor(?:y|ies)|records?|history|notes?|calendar|photos?|diary|data|tools?|"
    r"e-?mails?|inbox|messages?|mail(?=\s*[,.:;!?]|\s*$)|(?:anything|it|this|that) up)\b"
)
_EN_REFUSAL = re.compile(
    rf"{_OUTSIDE_QUOTE}\b(?:without|don['’]t|do not|never|no|stop)\s+(?:"
    r"(?:search(?:ing)?(?: through)?|check(?:ing)?|look(?:ing)?(?: up| at| in| through)?|us(?:e|ing)|"
    rf"read(?:ing)?|access(?:ing)?|consult(?:ing)?|open(?:ing)?|call(?:ing)?)\s+{_EN_RECORD}"
    r"|(?:search(?:ing)?|checking|looking it up|the (?:search|lookup))(?: now| please)?(?=\s*[,.:;!?]|\s*$))"
    r"|\b(?:no|without) (?:a |any )?(?:memory|record|history) (?:search|lookup|access|retrieval)s?\b"
    r"|\bwithout (?:a |any )?lookup\b"
    r"|\b(?:(?:use|using|consider|rely on|relying on) only|based only on) "
    r"(?:this|the current) (?:message|sentence|prompt|question)\b",
    re.I,
)


def declines_record_lookup(text: str, *, selected: bool = False) -> bool:
    """Recognize a withdrawal at admission and again on an active turn."""
    text = instruction_text(text)
    if _EN_REFUSAL.search(text):
        return True
    for refusal in _ZH_REFUSAL.finditer(text):
        # Only the user's structured selection can supply the read authority.
        # A named object (including tools or memory itself) always wins.
        if (selected and refusal["invoke"] and refusal["bare"] is not None
                and _CONDITIONAL.search(text[:refusal.start()])):
            continue
        return True
    return False


# Language may narrow a grant. It can never authorize an additional source.
_CHAT = r"(?:(?:我(?:们)?|咱们|你我|之前|以前|历史|过往|的|之间|本次|本地){0,6})(?:聊天|对话)(?:记录|历史|内容)?"
_EN_CHAT = r"(?:(?:the|our|my|previous|past|prior|old|local)\s+){0,4}(?:chats?|conversations?)(?:\s+history)?"
_CHAT_ONLY = re.compile(
    rf"(?:仅限|只|仅)(?:能|允许)?(?:查找|查询|查|查看|搜|翻|搜索|用|看|使用|参考|根据|从|在|限于)?(?:一下)?\s*{_CHAT}"
    rf"|\b(?:(?:only\s+(?:check|read|search|use|look in)|(?:use|check|read|search|consult)\s+only|"
    rf"based only on|only (?:from|in)|restricted to)\s+{_EN_CHAT}|{_EN_CHAT}\s+only)\b", re.I,
)


def restricts_to_chat(text: str) -> bool:
    """Identify an owner instruction to use native conversation records only."""
    return bool(_CHAT_ONLY.search(instruction_text(text)))


def question_text(text: str) -> str:
    """Keep read restrictions separate from the question within their scope."""
    return _CHAT_ONLY.sub("", instruction_text(text)).strip(" \t,:：，。.!！")
