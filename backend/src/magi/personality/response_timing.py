"""Resolve an explicit wait-for-advice preference for a single reply."""

from __future__ import annotations

import re

from ..memory.hybrid_retrieval.explicit_intent import visible_request

# Only an isolated sequencing instruction may drop out on a request. A
# compound agreement could also protect a name, topic, or disclosure.
_WAIT_FOR_REQUEST = re.compile(
    r"(?:(?:(?:以后|今后)?(?:当|每当|如果|在|我|聊|说|提|谈)[^。！？,，;；\n]{1,48},?\s*)?"
    r"(?:先(?:陪我|和我|听我|跟我|让我|听|一起|听听我)[^。！？,，;；\n]{0,20},?\s*)?"
    r"(?:等我(?:主动)?(?:问|开口|要|求助)(?:了|你|的时候|建议|意见)?再|我(?:主动)?问(?:了)?再)"
    r"(?:给(?:我)?(?:点)?(?:建议|意见|方案|办法)|支招|出主意|想办法))"
    r"|(?:(?:when|if|whenever) [^,;.!?\n]{1,70},\s*)?"
    r"(?:(?:listen|let me vent)[^,;.!?\n]{0,22},\s*)?"
    r"(?:wait (?:until|till|for) (?:i|me to) ask (?:before|to) (?:offer(?:ing)?|giv(?:e|ing)) (?:me )?advice"
    r"|(?:only )?(?:offer|give) (?:me )?advice (?:only )?(?:when|if|once|after) i ask)",
    re.I,
)
_OTHER_LIMIT = re.compile(
    r"别(?!人)|不想|不希望|不许|不要|不得|禁止|隐私|保密|不能|不准|不可|"
    r"\b(?:never|don['’]t|do not|private|confidential)\b", re.I,
)
# A reported difficulty ("I don't know how to ...") is not an invitation.
# Match an actual request clause, outside quoted and rejected text.
_REQUEST = re.compile(
    r"(?:^|[。？！?!.，,；;\n])\s*"
    r"(?:(?:那|好|现在|所以|这次|这回|你说|你觉得|要不|我|你|能否|能不能|可以|请|麻烦|直接|到底|应该|该|先|就|帮我){0,7}"
    r"(?:怎么(?:办|做|说|回(?!事)|选|处理|解决|写|拒绝|答|劝|提)|如何|有(?:什么|没有)(?:好)?(?:建议|办法|主意)|"
    r"(?:给我|来)(?:个|点|一[个些份点]|出)?(?:建议|意见|方案|办法|思路|话术|主意)|给我一[段条句封版]|"
    r"(?:帮我|给我|替我)(?:想|写|拟|出|分析|改|算|看|选|回|决定|起草|规划)|支个招|说说你的建议)"
    r"|(?:what (?:should|can|would) (?:i|we|you)|how (?:do|can|should|would) (?:i|we|you)|"
    r"(?:can you |could you |please )?(?:write|draft|suggest|recommend|advise|give me advice))\b)", re.I,
)


def waits_for_advice_request(text: str) -> bool:
    """Identify a reversible timing choice, independently of its storage category."""
    rule = text.strip().rstrip(".。!！").replace("，", ",")
    return bool(_WAIT_FOR_REQUEST.fullmatch(rule) and not _OTHER_LIMIT.search(rule))


def timing_for_turn(rule: str, query: str) -> str | None:
    """Project a qualified timing choice without editing its stored evidence."""
    if not query.strip() or not waits_for_advice_request(rule):
        return rule
    if _REQUEST.search(visible_request(query)):
        return None
    # Retain the entire condition even without literal topic overlap. The reply
    # model can resolve a paraphrase or implicit request from the conversation.
    if re.search(r"[\u4e00-\u9fff]", rule):
        return f"用户原话「{rule}」（仅限原情境。没明确求助时，陪着聊到这里就好，包括先不替对方拟回复。已开口要办法或成品就直接帮忙。）"
    return f'User said “{rule}” (Wait only in that situation. When asked for help or a draft, deliver it.)'
