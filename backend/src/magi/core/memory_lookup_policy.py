"""User restrictions on opening personal records at admission and control boundaries."""

from __future__ import annotations

import re

# The user may decline after a question and may name a particular source.
_DECLINE = re.compile(
    r"""(?<![「『‘“"'])(?<!要)(?:不要|别|不许|禁止|不用|无需|不能|勿|不)(?:再|去|主动|调用工具|帮我){0,3}\s*"""
    r"(?:查阅|查看|查询|查找|查|搜索|搜|翻阅|翻|读取|访问|使用|用|调用|调取|检索|参考|看)"
    r"(?:(?:任何|之前|以前|过去|过往|我|的|个人|保存|历史|本地|浏览|聊天|对话|私人|外部|相关|你){0,6}"
    r"(?:记忆|记录|历史|回忆|照片|相册|日历|日程|笔记|档案|日记|数据|工具)|(?=\s*[,，。.!！?？]|\s*$))"
    r"|(?:仅|只)(?:看|根据|凭|使用|用)(?:本|这)(?:条|一条|个|次)?(?:消息|句话|问题|输入|段话)"
    r"""|(?<![「『‘“"'])\b(?:without|don['’]t|do not|never|no)\s+"""
    r"(?:search(?:ing)?(?: through)?|check(?:ing)?|look(?:ing)?(?: up| at| in| through)?|us(?:e|ing)|"
    r"read(?:ing)?|access(?:ing)?|consult(?:ing)?|open(?:ing)?)\s+"
    r"(?:(?:any|my|our|the|your|old|past|personal|saved|stored|browsing|chat)\s+){0,5}"
    r"(?:memor(?:y|ies)|records?|history|notes?|calendar|photos?|diary|data|tools?|(?:anything|it|this|that) up)\b"
    r"|\b(?:no|without) (?:a |any )?(?:memory|record|history) (?:search|lookup|access|retrieval)s?\b"
    r"|\bwithout (?:a |any )?lookup\b"
    r"|\b(?:(?:use|using|consider|rely on|relying on) only|based only on) "
    r"(?:this|the current) (?:message|sentence|prompt|question)\b",
    re.I,
)


def declines_record_lookup(text: str) -> bool:
    """Honor a direct instruction against opening saved records this turn."""
    return bool(_DECLINE.search(text.strip()))
