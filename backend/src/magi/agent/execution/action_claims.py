"""Narrow receipt checks for direct requests, never a tool router or authorization."""

from __future__ import annotations

import re

from magi.i18n import t

# Limit matching to explicit requests. Quoted examples, drafts and explanations
# must remain speakable, including a verbatim confirmation the user supplied.
_DRAFT = re.compile(
    r"^(?:请|帮我|给我|麻烦你|能不能|你能|可以|你|我想){0,4}(?:写|润色|翻译|改写|草拟|解释|教我|如何|怎么|假设|模拟|复述|举例)"
    r"|^(?:please |can you |could you )*(?:write|draft|translate|explain|rewrite|how |quote|pretend)\b",
    re.I,
)
_REQUESTS = {
    "reminder": re.compile(
        r"(?:提醒我|(?:设(?:置)?|加|创建|安排|订|建|定).{0,28}?(?:提醒|闹钟|日程|日历))"
        r"|\b(?:remind me|(?:set|add|create|schedule)\b.{0,42}?\b(?:alarm|reminder|calendar|event)\b)", re.I,
    ),
    "send": re.compile(
        r"(?:帮我|替我|请|麻烦你|给).{0,30}?(?:发给|发(?:一条|个|封)?(?:邮件|消息|微信|短信)|发送)"
        r"|\bsend\b.{0,48}\b(?:email|message|text|mail)\b", re.I,
    ),
    "file": re.compile(
        r"(?:读取|打开|查看|查一下|看一下|读一下).{0,60}(?:文件|桌面|本地|\.[a-z0-9]{1,8}\b)"
        r"|\b(?:read|open|inspect)\b.{0,60}(?:\bfile\b|\.[a-z0-9]{1,8}\b)", re.I,
    ),
}
# Check standalone assertions, not every occurrence of a verb inside prose.
_CLAIM = re.compile(
    r"(?:^|[\n。！？!?，,‖；;])\s*(?:\*\*)?(?:✅\s*)?"
    r"(?:(?:好[的嘞]?|没问题|行)[，,。!！\s]*)?(?:我|这边|我这边)?(?:已(?:经)?|刚刚?|这就|现在就|会|到时(?:候)?)?"
    r"(?:帮你|替你|给你|为你)?(?:把.{1,32}?)?(?:提醒|闹钟|日程|邮件|消息|文件)?(?:已(?:经)?)?"
    r"(?:(?:设置?|安排|添加|创建|订|定|加|建|发(?:送)?|读(?:取)?|打开|查(?:看)?|看|搞定|完成|办)(?:好|完|成功|过)?了"
    r"|(?:设置?|安排|添加|创建|发送|读取|打开|提交|搞定|完成)(?:好|成功)|(?:搞定|完成)(?:[。！!\s]|$)"
    r"|(?:我会|我到时|我这就|已经|我明天|我稍后)[^不没无，。]{0,24}?(?:提醒你|帮你设|帮你发|帮你安排))"
    r"|(?:^|[.!?\n,‖])\s*(?:(?:ok(?:ay)?|sure)[,!\s]+)?(?:done|all set|scheduled|sent|"
    r"i(?:['’]ve| have| just)? (?:set|scheduled|created|added|sent|opened|read|checked)\b|"
    r"i(?:['’]ll| will) (?:remind|send|set|schedule)\b|(?:your |the )?(?:reminder|alarm|event|message|email) (?:is |has been )?(?:set|sent|scheduled))\b",
    re.I,
)


def requested_action(text: str) -> str | None:
    """Identify human-facing receipt domains without changing tool exposure."""
    start = text.strip()[:160]
    if _DRAFT.search(start) or start.startswith(('“', '「', '"', '`')):
        return None
    return next((key for key, pattern in _REQUESTS.items() if pattern.search(start)), None)


def claimed_action(user_input: str, reply: str) -> str | None:
    """Limit receipt enforcement to an affirmative answer to a direct request."""
    action = requested_action(user_input)
    return action if action and _CLAIM.search(reply) else None


def unconfirmed_message(user_input: str, *, preview: bool = False) -> str:
    """Keep unsupported assertions out of user-facing fallback text."""
    key = "preview" if preview else "unconfirmed"
    return t(f"chat.action.{key}", language="zh-CN" if re.search("[一-鿿]", user_input) else "en")
