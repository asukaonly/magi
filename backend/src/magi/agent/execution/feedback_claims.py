"""Check acknowledgments before any post-turn feedback decision is available."""

from __future__ import annotations

import re
from typing import Any

from ...events.reply_feedback import REPLY_FEEDBACK_SCOPES
from ...i18n import catalog_reply_locale, get_current_language, t

# Only inspect opening acknowledgments. A quote, question, denial or the first
# substantive sentence ends the prefix, leaving all subsequent wording intact.
_ACK = r"(?:好[的嘞]?|行|嗯|懂了|明白了|收到|知道了|没问题|ok(?:ay)?|got it|sure)"
_UNCONFIRMED = re.compile(
    r"(?:" + _ACK + r"(?:[，,、 \t]+|[。!.]\s*)){0,3}(?:"
    r"(?:这(?:个|点|句|条|账)(?:偏好|约定)?[，, \t]*)?(?:我(?:会|已经|这就)?)?(?:已经)?"
    r"(?:记住|记下|记牢|保存|存好|存下|记在心里)(?:了|啦|来|来了|的)?(?:这(?:个|点|句|条)(?:偏好|约定)?)?"
    r"|(?:i(?:['’]ve| have)? )?(?:noted|saved|memorized)(?: (?:it|that|this|your preference))?"
    r"|i(?:['’]ll| will) (?:remember (?:this|that|it)|keep (?:that|this) in mind)"
    r"|(?:我)?(?:以后|今后|往后|下次|从现在起|从今以后)[，, \t]*(?:我)?"
    r"(?:先|再也不|不会|一定|都|就|会|改成|不再|不){0,3}"
    r"(?:(?:陪你|跟你|和你|跟着别人|跟着他们)(?:一起|一块儿?)?(?:吐槽|骂|聊|损|笑|起哄|说|调侃)"
    r"|听你(?:说|讲|聊|吐槽)|给你建议|叫你|称呼你|回复你|记住|记下|照你说的)"
    r"[^？?。！!‖\n]{0,100}"
    r"|(?:next time|from now on|in future),? i(?:['’]ll| will) "
    r"(?:remember|listen|respond|call you|keep that in mind|follow your)\b[^.?!‖\n]{0,90})"
    r"(?:[。！!.‖\n]+|[，,](?=\s*(?:我)?(?:以后|今后|往后|下次|从现在起|从今以后))|$)", re.I,
)


def requires_feedback_review(reply: Any) -> bool:
    """Trust the resolved assistant reply target, never words in the user message."""
    payload = getattr(reply, "structured_payload", None)
    return (
        isinstance(payload, dict) and payload.get("reply_feedback_scope") in REPLY_FEEDBACK_SCOPES
        and getattr(reply, "role", None) == "assistant" and getattr(reply, "is_explicit_reply", False) is True
    )


def without_feedback_promises(content: str) -> str:
    """Keep the substantive reply, withholding unsupported promises of persistence."""
    remaining = content.lstrip()
    original = remaining
    while match := _UNCONFIRMED.match(remaining):
        remaining = remaining[match.end():].lstrip(" \t\r\n‖")
    if remaining == original:
        return content
    if remaining:
        return remaining
    language = get_current_language(default="") or catalog_reply_locale(content)
    return t("chat.feedback_received", language=language)
