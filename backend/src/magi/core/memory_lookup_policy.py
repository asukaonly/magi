"""User restrictions on opening personal records at admission and control boundaries."""

from __future__ import annotations

import re

# The user may decline after a question and may name a particular source.
_DECLINE = re.compile(
    r"""(?<![「『‘“"'])(?<!要)(?:不要|别|不许|禁止|不用|无需|不能|勿|不)(?:再|去|主动|调用工具|帮我){0,3}\s*"""
    r"(?:查阅|查看|查询|查找|查|搜索|搜|翻阅|翻|读取|访问|使用|用|(?P<invoke>调用)|调取|检索|参考|看)\s*"
    r"(?:(?:任何|之前|以前|过去|过往|我|的|个人|保存|历史|本地|浏览|聊天|对话|私人|外部|相关|你){0,6}"
    r"(?:记忆|记录|历史|回忆|照片|相册|日历|日程|笔记|档案|日记|数据|工具|memory_query\b)|(?P<bare>(?=[,，。.!！?？]|$)))"
    r"|(?:仅|只)(?:看|根据|凭|使用|用)(?:本|这)(?:条|一条|个|次)?(?:消息|句话|问题|输入|段话)"
    r"""|(?<![「『‘“"'])\b(?:without|don['’]t|do not|never|no)\s+"""
    r"(?:search(?:ing)?(?: through)?|check(?:ing)?|look(?:ing)?(?: up| at| in| through)?|us(?:e|ing)|"
    r"read(?:ing)?|access(?:ing)?|consult(?:ing)?|open(?:ing)?|call(?:ing)?)\s+"
    r"(?:(?:any|my|our|the|your|old|past|personal|saved|stored|browsing|chat)\s+){0,5}"
    r"(?:memory_query|memor(?:y|ies)|records?|history|notes?|calendar|photos?|diary|data|tools?|(?:anything|it|this|that) up)\b"
    r"|\b(?:no|without) (?:a |any )?(?:memory|record|history) (?:search|lookup|access|retrieval)s?\b"
    r"|\bwithout (?:a |any )?lookup\b"
    r"|\b(?:(?:use|using|consider|rely on|relying on) only|based only on) "
    r"(?:this|the current) (?:message|sentence|prompt|question)\b",
    re.I,
)


_CONDITIONAL = re.compile(r"(?:无法|不能|未能|没能|不)(?:确定|确认|核实|查明)(?:则|就|时)\s*$")


def declines_record_lookup(text: str, *, selected: bool = False) -> bool:
    """Honor every refusal, distinguishing conditional execution from a selected read."""
    text = text.strip()
    for refusal in _DECLINE.finditer(text):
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
    return bool(_CHAT_ONLY.search(text))
