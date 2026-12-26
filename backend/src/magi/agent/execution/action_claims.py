"""Narrow receipt checks for direct requests, never a tool router or authorization."""

from __future__ import annotations

import re

from magi.core.memory_lookup_policy import declines_record_lookup
from magi.i18n import catalog_reply_locale, get_current_language, t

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
        r"(?:帮我|替我|请|麻烦你|给).{0,30}?(?:发给|发(?:一?[条个封])?(?:邮件|消息|微信|短信)|发送)"
        r"|\bsend\b.{0,48}\b(?:email|message|text|mail)\b", re.I,
    ),
    "file": re.compile(
        r"(?:读取|打开|查看|查一下|看一下|读一下).{0,60}(?:文件|桌面|本地|\.[a-z0-9]{1,8}\b)"
        r"|\b(?:read|open|inspect)\b.{0,60}(?:\bfile\b|\.[a-z0-9]{1,8}\b)", re.I,
    ),
}
# Scope verbs to their own domain. Looking something up is not a claim
# that the requested reminder was set or the message was delivered.
_ZH = (
    r"(?:^|[\n。！？!?，,‖；;])\s*(?:\*\*)?(?:✅\s*)?"
    r"(?![^，。！？\n]{0,40}(?:[？?]|，还是|几[点时]))(?:(?:好[的嘞]?|没问题|行)[，,。!！\s]*)?(?:我这边|我|这边)?"
)
_EN = r"(?:^|[.!?\n,‖])\s*(?:(?:ok(?:ay)?|sure)[,!\s]+)?"
_DONE = re.compile(
    _ZH + r"(?:已(?:经)?)?(?:帮你|为你|替你|给你)?(?:搞定|办好|完成)(?:了|啦|[。！!\s]|$)"
    + "|" + _EN + r"(?:done|all set)\b", re.I,
)


def _confirmation(subject: str, verb: str, english: str) -> re.Pattern[str]:
    helper = r"(?:帮你|替你|给你|为你)?(?:把[^，。\n]{1,32}?)?"
    return re.compile(
        _ZH + rf"(?:{subject})?(?:已(?:经)?{helper}(?:{subject})?{verb}(?!置|送|取|失败|中|不|错)"
        + rf"|(?:刚刚?)?{helper}(?:{subject})?(?:已(?:经)?)?{verb}(?:好|完|成功|过|了|啦))"
        + "|" + _EN + rf"(?:{english})\b", re.I,
    )


_CONFIRMATIONS = {
    "reminder": _confirmation(
        "提醒|闹钟|日程|日历", "(?:设置?|安排|添加|创建|订|定|加|建)",
        r"scheduled|i(?:['’]ve| have| just)? (?:set|scheduled|created|added)"
        r"|(?:your |the )?(?:reminder|alarm|event) (?:is |has been )?(?:set|scheduled)",
    ),
    "send": _confirmation(
        "邮件|消息|短信|微信", "(?:发送?|寄出)",
        r"sent|i(?:['’]ve| have| just)? sent|(?:your |the )?(?:message|email) (?:is |has been )?sent",
    ),
    "file": _confirmation(
        "文件", "(?:读(?:取)?|打开|查看|看)",
        r"i(?:['’]ve| have| just)? (?:opened|read|checked)",
    ),
}
_PROMISES = {
    # A terminal progress line cannot open a file. Restrict this to a
    # standalone promise so instructions, conditions and limitations survive.
    "file": re.compile(
        r"^\s*(?:好[的嘞]?[，,。!！\s]*)?我(?:先|这就|马上|会|稍后)(?:帮你)?"
        r"(?![^。\n]{0,80}(?:就能|就可以|如果|等你|你(?:贴|上传|发来)))"
        r"(?:看看|看一?下|查查|查一?下|打开|读一?下|读取)[^，,。！？!?\n]{0,80}[。！!…]*\s*$"
        r"|^\s*(?:let me|i['’]ll|i will) (?:first )?(?:check|open|read|take a look)\b"
        r"(?!.*\b(?:if|once|when|after)\b)(?:[^,.:;!?\n]|\.(?=\w)){0,80}[.!…]*\s*$", re.I,
    ),
    "reminder": re.compile(
        _ZH + r"(?:会|到时(?:候)?|这就|明天|后天|稍后|今晚)[^不没无，。？?\n]{0,24}?(?:提醒你|帮你设|帮你安排)"
        + "|" + _EN + r"i(?:['’]ll| will) (?:remind|set|schedule)\b", re.I,
    ),
    "send": re.compile(
        _ZH + r"(?:会|这就|稍后)[^不没无，。？?\n]{0,24}?(?:帮你发|发给|发送)"
        + "|" + _EN + r"i(?:['’]ll| will) send\b", re.I,
    ),
}
_RETRY = re.compile(
    _ZH + r"(?:等[^，。\n]{0,12}恢复[^，。\n]{0,5}|稍后|晚点|过会儿)(?:，?我)?(?:会)?(?:再|自动)(?:帮你|替你)?(?:重试|补上|补设|尝试|试一次)"
    + "|" + _EN + r"i(?:['’]ll| will) (?:retry|try again)\b", re.I,
)

# Scope this to a declined lookup. An unknown answer is fine; an absolute
# statement about all prior conversations cannot follow from an opt-out.
_HISTORY_DENIAL = re.compile(
    r"(?:^|[\n。！？!?，,‖；;])\s*(?:你|我们|咱们)(?:之前|以前|从来|从|还|也|一直){0,3}"
    r"(?:没(?:有)?|未(?:曾)?)(?:跟我|和我|对我|给我)?(?:说|提|聊|讲|告诉|谈)过"
    r"(?![^。！\n，,]{0,48}(?:吗|[?？]))"
    r"|(?:^|[.!,\n‖])\s*(?:you|we)(?:['’]ve| have)? never (?:told me|mentioned|said|discussed|talked)\b"
    r"(?![^.!?\n]{0,60}(?:\?|\b(?:here|in this (?:chat|conversation|message))\b))", re.I,
)
_PLAN_SCOPE = re.compile(
    r"(?:安排|行程|日程|计划).{0,24}(?:什么|哪些|吗|啥|[?？])|(?:有没|什么|哪些|核对).{0,20}(?:安排|行程|日程|计划)"
    r"|\b(?:my|our) (?:plans?|schedule|appointments?|calendar)\b|\b(?:have|did) (?:i|we) (?:plan|schedule)",
    re.I,
)
_PLAN_DENIAL = re.compile(
    r"(?:^|[\n。！？!?，,‖；;—])\s*(?:(?:你|你?(?:今天|明天|后天|这周|下周|周[一二三四五六日天]))"
    r"(?:是空的|没(?:有)?(?:任何|别的|什么)?(?:安排|行程|日程|计划)(?:什么事)?)|(?:我也?)?没找到(?:别的|其他)记录)"
    r"(?=$|[\s。，！—])"
    r"|(?:^|[.!\n‖])\s*(?:you (?:have no|don['’]t have any) (?:plans|appointments)"
    r"|your (?:schedule|calendar) is (?:empty|clear))\b(?![^.!?\n]{0,48}(?:\?|\b(?:tasks?|to-dos?)\b))",
    re.I,
)


def requires_claim_review(text: str) -> bool:
    """Hold replies that need an evidence check before displaying any tokens."""
    return not _draft(text) and bool(requested_action(text) or declines_record_lookup(text) or _PLAN_SCOPE.search(text))


def unsupported_read_claim(text: str, reply: str, *, tasks_only: bool) -> str | None:
    """Return the missing scope without initiating any additional lookup."""
    if _draft(text):
        return None
    if declines_record_lookup(text) and _HISTORY_DENIAL.search(reply):
        return "history"
    if tasks_only and _PLAN_SCOPE.search(text) and (_HISTORY_DENIAL.search(reply) or _PLAN_DENIAL.search(reply)):
        return "tasks_only"
    return None


def _draft(text: str) -> bool:
    start = text.strip()[:160]
    return bool(_DRAFT.search(start) or start.startswith(('“', '「', '"', '`')))


def requested_action(text: str) -> str | None:
    """Identify human-facing receipt domains without changing tool exposure."""
    start = text.strip()[:160]
    if _draft(start):
        return None
    return next((key for key, pattern in _REQUESTS.items() if pattern.search(start)), None)


def claimed_action(user_input: str, reply: str) -> str | None:
    """Limit receipt enforcement to an affirmative answer to a direct request."""
    action = requested_action(user_input)
    if not action:
        return None
    promise = _PROMISES.get(action)
    if _DONE.search(reply) or _CONFIRMATIONS[action].search(reply) or _RETRY.search(reply):
        return action
    return action if promise and promise.search(reply) else None


def unconfirmed_message(user_input: str, *, key: str = "unconfirmed", locale: str | None = None) -> str:
    """Keep unsupported assertions out of user-facing fallback text."""
    language = locale or get_current_language(default="") or catalog_reply_locale(user_input)
    return str(t(f"chat.action.{key}", language=language))
